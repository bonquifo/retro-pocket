"""Online play inside the built-in player (handheld_player.py).

The host's Retro Pocket runs a hub (lobby.py). Each player's game process,
the host's included, connects to it and says which session and seat (slot)
it is; the hub passes messages between the players of a session. Three kinds
of session use that link:

- lockstep (NES, SNES, Nintendo 64): every player runs the same core on the
  same ROM. Each frame's input is sent a few frames ahead (the input delay,
  set from the measured round trip), and a frame only runs once every
  player's input for it has arrived, so every copy computes the same game.
  The host's machine state is sent once at the start (guests play the host's
  save, and keep their own untouched); every few seconds the players compare
  a checksum of their state; when one drifted, all continue from the host's.
- link (Game Boy, Game Boy Color, via Gambatte): each core connects to a
  relay in its own process, as a "network client" of a link cable; the
  relays pass the cable's bytes through the hub.
- netpacket (Game Boy Advance, via gpSP): the core hands its link packets to
  the player, which passes them through the hub.

A player that leaves (or a lost connection) never freezes the others: from
then on their seat's input is neutral, or the link cable is unplugged.

A guest whose connection drops gets back in by itself, for a few minutes
(REJOIN_FOR): its game connects again with its seat's own key, once its
library is back in the room (lobby.Guest). In lockstep its game waits
meanwhile; back, the host hands it the game as it is then (K_REJOIN) and
tells everyone from which frame its controller counts again (K_BACK). A link
cable is plugged back in. The hub pings every connection, and one that hears
nothing for GAME_TIMEOUT counts as lost, so a dead line doesn't leave
everyone waiting for as long as the system's own timeouts take.

When lockstep runs slower than the game (it waits for someone's input, or
this computer can't keep up), the status line says so and why (_judge).

Messages are frames: a 4-byte big-endian length (type byte and payload), a
type byte and the payload. lobby.py uses the same framing. Connections are
encrypted with the room's key (room_crypto.py); the game process gets it
from the environment (ROOM_KEY_VARIABLE), not its command line, which other
programs on the computer can read.
"""
from collections import deque
import json
import os
import socket
import struct
import sys
import threading
import time
import zlib

PROTOCOL = 2
ROOM_KEY_VARIABLE = 'RETRO_POCKET_ROOM_KEY'  # The room's key, in hexadecimal
VERBOSE = bool(os.environ.get('RETRO_POCKET_NETPLAY_LOG'))  # Checksums to stderr, for tests
DEFAULT_PORT = 47630
MAX_FRAME = 64 * 1024 * 1024

# Message types (lobby.py defines the lobby's own).
HELLO, WELCOME, PING, PONG, ERROR, BYE = 1, 2, 8, 9, 10, 11
G_DATA, G_LEFT, G_JOINED = 20, 21, 22
BROADCAST = 0xFF

# G_DATA kinds
K_READY, K_STATE, K_INPUT, K_CRC, K_LINK, K_PACKET, K_RESYNC_REQUEST, K_REJOIN, K_BACK, K_SLOW = range(1, 11)

CHECK_EVERY = 300           # Frames between state checksums (5 seconds)
LOAD_TIMEOUT = 90           # Seconds the host waits for a guest's game to load
GAME_TIMEOUT = 10.0         # A game's connection that hears nothing for this long is lost (the hub pings)
REJOIN_FOR = 180.0          # A guest that lost the connection tries to get back in for this long
REJOIN_EVERY = 2.0
REJOIN_ANSWER = 10.0        # How long one try waits for the hub to take it
SLOW_WINDOW = 3.0           # Seconds of play judged at a time for the slow-connection line
SLOW_BELOW, SLOW_CLEARS = 0.85, 0.95  # Share of the game's speed under which it says so, and above which it stops
SLOW_BLAME = 0.7            # Share of the waits one seat's input takes for it to be the one holding the game up
SLOW_NOBODY, SLOW_SEVERAL = 0xFF, 0xFE   # K_SLOW: who (or a seat), then why:
SLOW_CONNECTION, SLOW_COMPUTER = 0, 1
SLOW_TAIL = ': the game runs slower to stay in step'
NOTE_FOR = 5.0              # Seconds a passing note (someone is back) stays on the status line

REJOINING = 'Connection lost: trying to get back in… Esc closes the game.'
OFFLINE = 'Offline: the connection to the host was lost. Esc closes the game.'
_PAD = struct.Struct('<Hhhhh')  # RetroPad buttons, then left X/Y and right X/Y
NEUTRAL_PAD = _PAD.pack(0, 0, 0, 0, 0)


# ----- Framing -----------------------------------------------------------------

def frame(kind: int, payload: bytes = b'') -> bytes:
    return struct.pack('!IB', len(payload) + 1, kind) + payload


def json_frame(kind: int, value) -> bytes:
    return frame(kind, json.dumps(value, separators=(',', ':')).encode())


class Frames:
    """Splits a byte stream into (type, payload) messages."""

    def __init__(self, limit=MAX_FRAME):
        self.buffer = bytearray()
        self.limit = limit

    def feed(self, data: bytes):
        self.buffer += data
        messages = []
        while len(self.buffer) >= 5:
            length, kind = struct.unpack_from('!IB', self.buffer)
            if length < 1 or length > self.limit:
                raise ValueError(f'bad message length {length}')
            if len(self.buffer) < 4 + length:
                break
            messages.append((kind, bytes(self.buffer[5:4 + length])))
            del self.buffer[:4 + length]
        return messages


def data_frame(dst: int, kind: int, payload: bytes, src: int = 0) -> bytes:
    """A game message; the hub fills in ``src`` from the sender's seat."""
    return frame(G_DATA, bytes((src, dst, kind)) + payload)


# ----- Pads --------------------------------------------------------------------

def encode_pad(pressed, analog) -> bytes:
    from core import BUTTON_IDS
    mask = 0
    for name in pressed:
        if name in BUTTON_IDS:
            mask |= 1 << BUTTON_IDS[name]
    clamp = lambda v: max(-0x7fff, min(0x7fff, int(v)))  # noqa: E731
    return _PAD.pack(mask, *(clamp(analog.get(key, 0)) for key in ((0, 0), (0, 1), (1, 0), (1, 1))))


def decode_pad(data: bytes):
    from core import BUTTON_IDS
    mask, lx, ly, rx, ry = _PAD.unpack(data)
    names = frozenset(name for name, number in BUTTON_IDS.items() if mask >> number & 1)
    analog = {key: value for key, value in zip(((0, 0), (0, 1), (1, 0), (1, 1)), (lx, ly, rx, ry)) if value}
    return names, analog


# ----- Connection --------------------------------------------------------------

class Connection:
    """A game process's link to the hub: a reader thread and a queue of messages.

    ``seat`` is the seat's own key (from the room's START), which lets this game take its seat back
    after a lost connection. ``direct`` and ``on_close``: see below; given here, they hold from the
    first message on."""

    def __init__(self, address, token, slot, name='Player', timeout=15, key=None, seat=None, direct=None,
                 on_close=None):
        import room_crypto
        self.sock = room_crypto.connect(address, key, timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock.settimeout(None)
        self.messages = deque()
        self.direct = direct      # A handler that takes some messages at once, on the reader thread
        self.on_close = on_close  # Called on the reader thread when the connection ends
        self.closed = False
        self.error = ''
        self.welcomed = threading.Event()  # The hub took this connection
        self.refusal = None       # What the hub said when it didn't
        self.pinged = False       # The hub pings: silence then means the line is gone
        self.heard = time.monotonic()
        self._send_lock = threading.Lock()
        hello = {'app': 'retro-pocket', 'protocol': PROTOCOL, 'role': 'game', 'token': token, 'slot': slot,
                 'name': name}
        if seat:
            hello['seat'] = seat
        self.send(json_frame(HELLO, hello))
        self._thread = threading.Thread(target=self._read, name='netplay-reader', daemon=True)
        self._thread.start()

    def _read(self):
        frames = Frames()
        try:
            while True:
                data = self.sock.recv(1 << 16)
                if not data:
                    break
                self.heard = time.monotonic()
                for message in frames.feed(data):
                    kind, payload = message
                    if kind == PING:  # Answered here: the game's own thread may be busy
                        self.pinged = True
                        self.send(frame(PONG, payload))
                        continue
                    if kind == WELCOME:
                        self.welcomed.set()
                        continue
                    if kind == ERROR and not self.welcomed.is_set():
                        try:
                            self.refusal = json.loads(payload)
                        except ValueError:
                            self.refusal = {}
                    if self.direct is None or not self.direct(*message):
                        self.messages.append(message)
        except (OSError, ValueError) as exc:
            self.error = self.error or str(exc)  # Closed here for a reason: that reason stays
        self.closed = True
        if self.on_close is not None:
            try:
                self.on_close()
            except Exception as exc:  # A hook must not kill the reader quietly
                print(f'Online play: {exc}', file=sys.stderr)

    def send(self, data: bytes):
        if self.closed:
            return
        try:
            with self._send_lock:
                self.sock.sendall(data)
        except OSError as exc:
            self.error = str(exc)
            self.closed = True

    def send_data(self, dst, kind, payload=b''):
        self.send(data_frame(dst, kind, payload))

    def wait_welcome(self, timeout):
        """True once the hub takes this connection, False if it turned it down for good, None if it's worth
        another try later (no answer, the line dropped again, or the seat's player isn't back yet)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.closed:
            if self.welcomed.wait(0.05):
                return True
        if self.welcomed.is_set():
            return True
        if self.refusal is not None and not self.refusal.get('retry'):
            return False
        return None

    def close(self):
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


def _open(online, timeout=15, **hooks):
    """A connection to the hub for the ``online`` settings."""
    host, _, port = str(online['address']).rpartition(':')
    key = online.get('key') or os.environ.get(ROOM_KEY_VARIABLE)
    if not key:
        raise ValueError("Online play needs the room's key")
    return Connection((host.strip('[]'), int(port)), online['token'], int(online['slot']),
                      online.get('name', 'Player'), timeout=timeout, key=bytes.fromhex(key),
                      seat=online.get('seat'), **hooks)


def connect(online):
    """The session for the lobby's ``online`` settings (from the --online argument)."""
    mode = online.get('mode')
    if mode not in SESSIONS:
        raise ValueError(f'Unknown online play mode {mode!r}')
    connection = _open(online)
    try:
        return SESSIONS[mode](connection, online)
    except BaseException:
        connection.close()
        raise


class Session:
    """What every kind of session does for the player (see handheld_player.Player.step)."""
    finished = False

    def __init__(self, connection, online):
        self.connection = connection
        self.online = dict(online)
        self.slot = int(online['slot'])
        self.players = max(1, int(online.get('players', 2)))
        self.names = online.get('names') or {}
        self.status = 'Connecting…'
        self.core = None
        self.left = {}       # slot -> the first frame it no longer plays
        self.offline = False
        self.goodbye = ''    # What the host said when it closed this game's connection on purpose
        self.closing = False
        self.rejoining = None   # The thread trying to get back into the room
        self._rejoined = None   # Its new connection, for this (the game's) thread to take
        self._gave_up = False

    def name(self, slot):
        return self.names.get(str(slot)) or f'Player {slot + 1}'

    def line(self):
        """What the game's status line shows."""
        return self.status

    def start(self, core):
        self.core = core

    def frames_due(self):
        self.poll()
        return 1

    def exchange(self, local):
        return {0: local}

    def after_frame(self, core):
        pass

    def poll(self):
        replacement, self._rejoined = self._rejoined, None
        if replacement is not None:
            self.connection, self.offline, self.rejoining = replacement, False, None
            self.rejoined()
        while self.connection.messages:
            kind, payload = self.connection.messages.popleft()
            try:
                self.handle(kind, payload)
            except (ValueError, KeyError, struct.error, zlib.error, RuntimeError) as exc:
                print(f'Online play: ignored a message ({exc})', file=sys.stderr)
        connection = self.connection
        if not connection.closed and connection.pinged and time.monotonic() - connection.heard > GAME_TIMEOUT:
            connection.error = connection.error or f'nothing heard from the room for {GAME_TIMEOUT:.0f} s'
            connection.close()
        if connection.closed and not self.offline:
            self.offline = True
            self.lost()
        if self._gave_up:
            self._gave_up, self.rejoining = False, None
            self.gave_up()

    def handle(self, kind, payload):
        if kind == G_DATA and len(payload) >= 3:
            self.on_data(payload[0], payload[2], payload[3:])
        elif kind == G_LEFT and payload:
            self.on_left(payload[0], lost=payload[1:2] == b'\x01')
        elif kind == G_JOINED and payload and payload[0] != self.slot:
            self.on_joined(payload[0])
        elif kind == BYE:
            message = str(json.loads(payload or b'{}').get('message') or 'The host closed the room')
            self.goodbye = f'{message.rstrip(".")}. Esc closes the game.'
        elif kind == ERROR:
            self.status = json.loads(payload).get('message', 'The host refused this game')

    def on_data(self, src, kind, payload):
        pass

    def on_left(self, slot, lost=False):
        self.left.setdefault(slot, 0)
        self.status = f'{self.name(slot)} {"lost the connection" if lost else "left the game"}'

    def on_joined(self, slot):
        """A seat that had left is connected again."""

    def lost(self):
        if self.connection.error:  # For the log: the players read plain words
            print(f'Online play: the connection to the host ended: {self.connection.error}', file=sys.stderr)
        if self.goodbye:
            self.status = self.goodbye
        elif self.slot != 0 and not self.closing:  # The host's own game is on its computer: nothing to rejoin
            self.status = REJOINING
            self.rejoining = threading.Thread(target=self._rejoin, name='netplay-rejoin', daemon=True)
            self.rejoining.start()
        else:
            self.status = OFFLINE

    def _rejoin(self):
        """Connect again until the hub takes this seat back; the game's thread takes the connection (poll)."""
        deadline = time.monotonic() + REJOIN_FOR
        while not self.closing and time.monotonic() < deadline:
            time.sleep(REJOIN_EVERY)
            if self.closing:
                return
            try:
                connection = _open(self.online, timeout=8, **self._hooks())
            except (OSError, ValueError):
                continue
            answer = connection.wait_welcome(REJOIN_ANSWER)
            if answer and not self.closing:
                self._rejoined = connection
                return
            connection.close()
            if answer is False:
                print(f'Online play: the room turned this seat down: {connection.refusal}', file=sys.stderr)
                break
        self._gave_up = not self.closing

    def _hooks(self):
        """What a new connection needs from its first message (LinkSession)."""
        return {}

    def rejoined(self):
        """Back in the room, on the new ``self.connection``."""
        self.status = ''

    def gave_up(self):
        """The room didn't take this seat back in time."""
        self.status = OFFLINE

    def close(self):
        self.closing = True
        self.connection.send(frame(BYE))  # Left on purpose: the others read "left", not "lost the connection"
        self.connection.close()
        replacement, self._rejoined = self._rejoined, None
        if replacement is not None:
            replacement.close()


class LockstepSession(Session):
    def __init__(self, connection, online):
        super().__init__(connection, online)
        self.delay = max(1, min(12, int(online.get('delay', 2))))
        self.frame = 0                 # The next frame to run
        self.inputs = {slot: {f: NEUTRAL_PAD for f in range(self.delay)} for slot in range(self.players)}
        self.newest = {slot: self.delay - 1 for slot in range(self.players)}  # Last frame known per seat
        self.synced = False
        self.ready = set()             # Host: guests that have loaded the game
        self.checks = {}               # Host: frame -> its own checksum
        self.reported = {}             # Host: (slot, frame) -> a guest's checksum waiting for ours
        self.stalled_since = None
        self.resynced = -1             # Host: the frame of the last resynchronisation
        self.fps = 60.0
        self._slow = None              # While slower: ('computer', this seat), or ('wait', the seat or None)
        self._window = (time.monotonic(), 0, 0)  # Since when, frames run, ticks
        self._waits = {}               # slot -> ticks this window waited for its input
        self.blame = (SLOW_NOBODY, SLOW_CONNECTION)  # Guest: what the host found (K_SLOW)
        self.behind = set()            # Host: guests whose computers can't keep up
        self._told = None              # What this seat last said about it
        self._note = None              # (text, until): a status that clears itself

    # Start: guests load, say so, and receive the host's machine state.
    def start(self, core):
        super().start(core)
        self.fps = float(getattr(core, 'fps', 0) or 60.0)
        # Some cores (ParaLLEl N64) can only save their state once a frame has run.
        for port in range(self.players):
            core.set_input(port)
        core.advance()
        if self.slot == 0:
            self.status = 'Waiting for the other players to load the game…'
            self._maybe_begin()
        else:
            self.connection.send_data(0, K_READY, json.dumps({'core': core.library_version}).encode())
            self.status = 'Waiting for the host…'

    def _guests(self):
        return {slot for slot in range(1, self.players) if slot not in self.left}

    def _maybe_begin(self):
        if self.slot != 0 or self.synced or self.core is None or not self._guests() <= self.ready:
            return
        self._send_state(BROADCAST)
        self.synced = True
        self.status = ''

    def _send_state(self, dst):
        state = self.core.serialize()
        # The host loads what it sends: a core that just loaded a state can run differently
        # from one that ran into it (ParaLLEl N64's recompiler starts afresh), so every copy
        # continues from a loaded state.
        self.core.unserialize(state)
        self.connection.send_data(dst, K_STATE, struct.pack('<I', self.frame) + zlib.compress(state, 1))

    def _welcome_back(self, src):
        """Host: a seat that lost its connection is back. It plays again from the first frame nobody has run
        yet: one past the host's newest input, which every other seat needs before it runs that frame.
        Everyone hears which frame that is (K_BACK); the seat gets the game as it is, with every input it
        missed while away and who else has left (K_REJOIN)."""
        back = self.newest[self.slot] + 1
        state = self.core.serialize()
        self.core.unserialize(state)  # Every copy continues from a loaded state (see _send_state)
        info = {'frame': self.frame, 'back': back,
                'left': {str(slot): number for slot, number in self.left.items() if slot != src},
                'inputs': [[slot, number, pad.hex()] for slot in range(self.players)
                           for number, pad in sorted(self.inputs[slot].items()) if number >= self.frame]}
        data = json.dumps(info, separators=(',', ':')).encode()
        self.connection.send_data(BROADCAST, K_BACK, struct.pack('<BI', src, back))
        self.connection.send_data(src, K_REJOIN, struct.pack('<I', len(data)) + data + zlib.compress(state, 1))
        self._back(src, back)

    def _back(self, slot, back):
        """``slot`` plays again from frame ``back``: until then its side stands still, as it did while away."""
        gone = self.left.pop(slot, None)
        for number in range(max(self.frame, self.frame if gone is None else gone), back):
            self.inputs[slot].setdefault(number, NEUTRAL_PAD)
        self.newest[slot] = max(self.newest[slot], back - 1)
        self.status = f'{self.name(slot)} is back in the game'
        self._note = (self.status, time.monotonic() + NOTE_FOR)
        self._calm()

    def on_data(self, src, kind, payload):
        if kind == K_READY and self.slot == 0:
            self.ready.add(src)
            info = json.loads(payload or b'{}')
            mine = self.core.library_version if self.core else ''
            if info.get('core') and mine and info['core'] != mine:
                print(f'Online play: {self.name(src)} runs core {info["core"]}, the host {mine}', file=sys.stderr)
            if src in self.left and self.synced:  # Back after losing the connection
                self._welcome_back(src)
            elif src in self.left:  # Back before the game began: it starts with everyone
                self.left.pop(src)
                self.connection.send_data(BROADCAST, K_BACK, struct.pack('<BI', src, 0))
            elif self.synced:  # A guest that reloaded: give it the game as it is now
                self._send_state(src)
            self._maybe_begin()
        elif kind == K_SLOW and len(payload) >= 2:
            if self.slot == 0 and src != 0:  # A guest's computer behind, or not
                (self.behind.add if payload[1] == SLOW_COMPUTER else self.behind.discard)(src)
            elif self.slot != 0 and src == 0:
                self.blame = (payload[0], payload[1])
        elif kind == K_BACK and self.slot != 0 and src == 0:
            slot, back = struct.unpack_from('<BI', payload)
            if slot != self.slot and slot < self.players:
                self._back(slot, back)
        elif kind == K_REJOIN and self.slot != 0 and src == 0:
            size, = struct.unpack_from('<I', payload)
            info = json.loads(payload[4:4 + size])
            state = zlib.decompress(payload[4 + size:])
            start, back = int(info['frame']), int(info['back'])
            self.core.unserialize(state)
            self.frame = start
            for slot in range(self.players):  # Inputs heard since this connection opened stay, older ones go
                self.inputs[slot] = {number: pad for number, pad in self.inputs[slot].items() if number >= start}
            for slot, number, pad in info['inputs']:
                if 0 <= int(slot) < self.players:
                    self.inputs[int(slot)][int(number)] = bytes.fromhex(pad)
            for number in range(start, back):  # This seat stood still until now
                self.inputs[self.slot].setdefault(number, NEUTRAL_PAD)
            self.left = {int(slot): int(number) for slot, number in info['left'].items()}
            self.newest = {slot: max(self.inputs[slot], default=start - 1) for slot in range(self.players)}
            self.synced, self.stalled_since, self.status = True, None, ''
            self._restart_window()
        elif kind == K_STATE and self.slot != 0 and src == 0:
            frame_number, = struct.unpack_from('<I', payload)
            self.core.unserialize(zlib.decompress(payload[4:]))
            if self.synced and frame_number < self.frame:
                print(f'Online play: resynchronised with the host at frame {frame_number}', file=sys.stderr)
            self.frame = frame_number
            for slot in range(self.players):  # Inputs before the state's frame are history
                for old in [f for f in self.inputs[slot] if f < frame_number]:
                    del self.inputs[slot][old]
                if frame_number < self.delay:
                    for f in range(frame_number, self.delay):
                        self.inputs[slot].setdefault(f, NEUTRAL_PAD)
            self.synced = True
            self.status = ''
        elif kind == K_INPUT and src < self.players:
            frame_number, = struct.unpack_from('<I', payload)
            self.inputs[src][frame_number] = payload[4:4 + _PAD.size]
            self.newest[src] = max(self.newest[src], frame_number)
        elif kind == K_CRC and self.slot == 0:
            frame_number, crc = struct.unpack_from('<II', payload)
            self.reported[(src, frame_number)] = crc
            self._compare()
        elif kind == K_RESYNC_REQUEST and self.slot == 0 and self.synced:
            self._send_state(src)

    def on_left(self, slot, lost=False):
        if slot >= self.players:
            return
        self.left.setdefault(slot, self.newest.get(slot, 0) + 1)
        self.status = f'{self.name(slot)} {"lost the connection" if lost else "left"}; their side stands still'
        self.ready.discard(slot)
        self.behind.discard(slot)
        self._calm()
        self._maybe_begin()

    def lost(self):
        for slot in range(self.players):
            if slot != self.slot:
                self.left.setdefault(slot, self.newest.get(slot, 0) + 1)
        self._slow, self._told, self.blame = None, None, (SLOW_NOBODY, SLOW_CONNECTION)
        super().lost()
        # Trying to get back in: wait for the host's game, which comes then. Otherwise play on alone.
        self.synced = self.rejoining is None

    def rejoined(self):
        """Ask the host for the game as it is now (K_READY); what this seat had is history."""
        self.synced = False
        self.status = 'Back in the room: catching up with the game…'
        self.left = {}
        for slot in range(self.players):
            self.inputs[slot] = {}
            self.newest[slot] = -1
        self.connection.send_data(0, K_READY, json.dumps({'core': self.core.library_version}).encode())

    def gave_up(self):
        super().gave_up()
        self.synced = True  # Play on alone

    def line(self):
        if self._note and time.monotonic() >= self._note[1]:
            if self.status == self._note[0]:
                self.status = ''
            self._note = None
        slow = self.slow
        if slow and not self.status.startswith('Waiting for'):
            return slow
        return self.status

    # How fast the game runs, and why not at full speed.
    #
    # Every seat measures its own speed, and which seats' input it waited for. Only the host can tell
    # whose line holds the game up: every input reaches it straight from its player, while a guest gets
    # everyone's through the host, so a guest whose own line is slow waits for all of them. The host
    # says what it found (K_SLOW: a seat, several, or nobody; their connection or their computer), and
    # a guest whose computer can't keep up tells the host so.
    @property
    def slow(self):
        """Why the game runs slower, while it does; else ''."""
        return self._words() if self._slow is not None else ''

    def _restart_window(self):
        self._window = (time.monotonic(), 0, 0)
        self._waits = {}

    def _calm(self):
        """Someone left or came back: what slowed the game before may not any more."""
        self._slow = None
        self._restart_window()
        self._tell()

    def _judge(self):
        """Every SLOW_WINDOW: under SLOW_BELOW of the game's speed it's slow, until it's back over SLOW_CLEARS.
        Running behind without waiting for anyone is this computer; waiting is a connection, and the seat
        waited for most (with SLOW_BLAME of the waits) is the one, else there are several."""
        started, frames, ticks = self._window
        elapsed = time.monotonic() - started
        if elapsed < SLOW_WINDOW:
            return
        speed = frames / (elapsed * self.fps)
        waits = {slot: count for slot, count in self._waits.items() if slot != self.slot}
        if speed < SLOW_BELOW:
            if sum(waits.values()) < 0.1 * max(1, ticks):
                self._slow = ('computer', self.slot)
            else:
                late = max(waits, key=waits.get)
                self._slow = ('wait', late if waits[late] >= SLOW_BLAME * sum(waits.values()) else None)
        elif speed >= SLOW_CLEARS:
            self._slow = None
        self._restart_window()
        self._tell()

    def _tell(self):
        """Host: what it found, to everyone, when that changes. Guest: whether its computer is behind."""
        if self.slot == 0:
            if self._slow is None:
                word = (SLOW_NOBODY, SLOW_CONNECTION)
            elif self._slow[0] == 'computer':
                word = (0, SLOW_COMPUTER)
            elif self._slow[1] is None:
                word = (SLOW_SEVERAL, SLOW_CONNECTION)
            else:
                late = self._slow[1]
                word = (late, SLOW_COMPUTER if late in self.behind else SLOW_CONNECTION)
        else:
            behind = self._slow is not None and self._slow[0] == 'computer'
            word = (self.slot, SLOW_COMPUTER if behind else SLOW_CONNECTION)
        if word != self._told and not self.offline:
            self._told = word
            self.connection.send_data(BROADCAST if self.slot == 0 else 0, K_SLOW, bytes(word))

    def _words(self):
        kind, late = self._slow
        if kind == 'computer':
            return "This computer can't keep up" + SLOW_TAIL
        others = [slot for slot in range(self.players) if slot != self.slot and slot not in self.left]
        if self.slot == 0:
            who, cause = (late, SLOW_COMPUTER if late in self.behind else SLOW_CONNECTION) if late is not None \
                else (SLOW_SEVERAL, SLOW_CONNECTION)
        else:
            who, cause = self.blame
        if who in others and cause == SLOW_COMPUTER:
            return f"{self.name(who)}'s computer can't keep up" + SLOW_TAIL
        if len(others) == 1:  # Either end's line may be the slow one: no blame
            return f'Slow connection with {self.name(others[0])}' + SLOW_TAIL
        if who == self.slot:
            return 'Your connection to the room is slow' + SLOW_TAIL
        if who in others:
            return f"{self.name(who)}'s connection is slow" + SLOW_TAIL
        if self.slot == 0:
            return 'Slow connection to the other players' + SLOW_TAIL
        return 'Slow connection to the room' + SLOW_TAIL

    def _compare(self):
        for (slot, frame_number), crc in list(self.reported.items()):
            mine = self.checks.get(frame_number)
            if mine is None:
                if frame_number < self.frame - 4 * CHECK_EVERY:
                    del self.reported[(slot, frame_number)]
                continue
            del self.reported[(slot, frame_number)]
            if crc != mine and slot not in self.left and frame_number >= self.resynced:
                print(f'Online play: {self.name(slot)} drifted at frame {frame_number}; '
                      'everyone continues from the host\'s game', file=sys.stderr)
                self.resynced = self.frame
                self._send_state(BROADCAST)

    def frames_due(self):
        self.poll()
        if not self.synced:
            self._restart_window()  # Loading or getting back in isn't the game running slowly
            if self.slot == 0 and self.core is not None:
                self.waiting_since = getattr(self, 'waiting_since', None) or time.monotonic()
                if time.monotonic() - self.waiting_since > LOAD_TIMEOUT:
                    for slot in self._guests() - self.ready:  # Never loaded: play without them
                        self.on_left(slot)
            return 0
        started, frames, ticks = self._window
        self._window = (started, frames, ticks + 1)
        if self.offline:
            self._slow = None
        else:
            self._judge()
        remote = [self.newest[s] for s in range(self.players) if s != self.slot and s not in self.left]
        lead = (min(remote) if remote else self.frame + self.delay) - self.frame
        return 1 + max(0, min(3, lead - self.delay))  # Behind the others: catch up, a few frames a tick

    def exchange(self, local):
        if not self.synced:
            return None
        target = self.frame + self.delay
        mine = self.inputs[self.slot]
        if target not in mine:
            pad = encode_pad(*local)
            # Normally just the target frame; after a jump forward (the host's state) the frames skipped too.
            for number in range(max(self.newest[self.slot] + 1, self.frame), target + 1):
                if number not in mine:
                    mine[number] = pad
                    self.connection.send_data(BROADCAST, K_INPUT, struct.pack('<I', number) + pad)
            self.newest[self.slot] = max(self.newest[self.slot], target)
        pads = {}
        for slot in range(self.players):
            gone = self.left.get(slot)
            data = NEUTRAL_PAD if gone is not None and self.frame >= gone else self.inputs[slot].get(self.frame)
            if data is None:
                self.poll()
                data = self.inputs[slot].get(self.frame)
                if data is None:
                    self._waits[slot] = self._waits.get(slot, 0) + 1
                    if self.stalled_since is None:
                        self.stalled_since = time.monotonic()
                    elif time.monotonic() - self.stalled_since > 1:
                        self.status = f'Waiting for {self.name(slot)}…'
                    return None
            pads[slot] = decode_pad(data)
        if self.stalled_since is not None:
            self.stalled_since = None
            if self.status.startswith('Waiting for'):
                self.status = ''
        for slot in range(self.players):
            self.inputs[slot].pop(self.frame - 600, None)
        self.frame += 1
        started, frames, ticks = self._window
        self._window = (started, frames + 1, ticks)
        return pads

    def after_frame(self, core):
        done = self.frame - 1
        if done % CHECK_EVERY or done == 0 or self.offline:
            return
        crc = zlib.crc32(core.serialize())
        if VERBOSE:
            print(f'netplay: seat {self.slot} frame {done} state {crc:08x}', file=sys.stderr, flush=True)
        if self.slot == 0:
            self.checks[done] = crc
            for old in [f for f in self.checks if f < done - 4 * CHECK_EVERY]:
                del self.checks[old]
            self._compare()
        else:
            self.connection.send_data(0, K_CRC, struct.pack('<II', done, crc))


class LinkSession(Session):
    """Gambatte's link cable: the core connects to a relay here, which passes the bytes on."""
    PORTS = range(56400, 56421)  # The ports Gambatte offers

    def __init__(self, connection, online):
        super().__init__(connection, online)
        self.peer = 1 - self.slot if self.slot in (0, 1) else 0
        self.server = None
        for port in self.PORTS:
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                listener.bind(('127.0.0.1', port))
                listener.listen(1)
                self.server, self.port = listener, port
                break
            except OSError:
                listener.close()
        if self.server is None:
            raise OSError('No free link cable port (56400-56420) on this computer')
        self.cable = None
        self.pending = bytearray()   # The other side's bytes from before our core connected
        self.partner = True          # False once the other player has left
        self.awaiting = False        # Our core sent a byte as the clock's master and waits for the answer
        self._cable_lock = threading.Lock()
        self.status = 'Link cable ready: start a trade or battle in the game'
        # The core waits inside a frame for the other side's byte, so the bytes go
        # straight from the network thread to the cable, not through the frame loop.
        connection.direct = self._direct
        connection.on_close = self._partner_gone
        threading.Thread(target=self._serve, name='link-cable', daemon=True).start()

    def core_options(self):
        """Gambatte's options for a network link cable to this relay."""
        options = {'gambatte_gb_link_mode': 'Network Client', 'gambatte_gb_link_network_port': str(self.port)}
        digits = '127000000001'
        options.update({f'gambatte_gb_link_network_server_ip_{i + 1}': d for i, d in enumerate(digits)})
        return options

    # Gambatte's messages are two bytes: the data, then 0 or 1 when it sends as
    # the clock's master (and then waits for the answer), or 0x80 when it answers.
    NO_PARTNER = bytes((0xFF, 0x80))  # What a cable with nobody at the other end reads

    def _serve(self):
        """Gambatte connects when the game loads, and again after a broken connection."""
        while True:
            try:
                cable, _ = self.server.accept()
            except OSError:
                return
            cable.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self._cable_lock:
                old, self.cable = self.cable, cable
                try:
                    if self.pending:
                        cable.sendall(bytes(self.pending))
                except OSError:
                    pass
                self.pending.clear()
            if old is not None:
                old.close()
            self._pump(cable)

    def _pump(self, cable):
        unread = b''
        try:
            while True:
                data = cable.recv(4096)
                if not data:
                    break
                data = unread + data
                whole = len(data) - len(data) % 2
                messages, unread = data[:whole], data[whole:]
                if not messages:
                    continue
                with self._cable_lock:
                    partner = self.partner
                    if partner:
                        self.awaiting = messages[-1] != 0x80
                    else:  # Answer for the absent partner, as an empty cable does
                        answers = b''.join(self.NO_PARTNER for i in range(1, whole, 2) if messages[i] != 0x80)
                        if answers:
                            cable.sendall(answers)
                if partner:
                    self.connection.send_data(self.peer, K_LINK, messages)
        except OSError:
            pass
        with self._cable_lock:
            if self.cable is cable:
                self.cable = None
        cable.close()

    def _direct(self, kind, payload):
        if kind == G_DATA and len(payload) >= 3 and payload[2] == K_LINK:
            with self._cable_lock:
                self.awaiting = False
                if self.cable is None:
                    self.pending += payload[3:]
                else:
                    try:
                        self.cable.sendall(payload[3:])
                    except OSError:
                        pass
            return True
        if kind == G_LEFT and payload and payload[0] == self.peer:
            self._partner_gone()
        return False  # Also queued, for the status line

    def _partner_gone(self):
        """No answer will come: a core waiting for one reads an empty cable."""
        with self._cable_lock:
            self.partner = False
            self.pending.clear()
            if self.awaiting and self.cable is not None:
                self.awaiting = False
                try:
                    self.cable.sendall(self.NO_PARTNER)
                except OSError:
                    pass

    def on_left(self, slot, lost=False):
        super().on_left(slot, lost)
        self.status = f'{self.name(slot)} {"lost the connection" if lost else "left"}: the link cable is unplugged'

    def on_joined(self, slot):
        if slot == self.peer and self.left.pop(slot, None) is not None:
            with self._cable_lock:
                self.partner = True
            self.status = f'{self.name(slot)} is back: the link cable is plugged in again'

    def lost(self):
        super().lost()
        self._partner_gone()

    def _hooks(self):
        return {'direct': self._direct, 'on_close': self._partner_gone}

    def rejoined(self):
        with self._cable_lock:
            self.partner = True
        self.status = 'Back in the room: the link cable is plugged in again'

    def close(self):
        for sock in (self.cable, self.server):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        super().close()


class NetpacketSession(Session):
    """gpSP's link packets, passed between the players through the hub."""

    def __init__(self, connection, online):
        super().__init__(connection, online)
        self.serial = online.get('serial', 'mul_poke')  # Pokémon's link cable protocol

    def core_options(self):
        return {'gpsp_serial': self.serial}

    def start(self, core):
        super().start(core)
        if core.netpacket is None:
            self.status = 'This core has no link play; playing alone'
            return
        core.on_netpacket = self._send
        core.on_netpacket_poll = self.poll
        core.netpacket_start(self.slot)
        self.status = 'Link ready: go to the Cable Club in the game'
        self.connection.send_data(BROADCAST, K_READY, b'{}')

    def _send(self, flags, data, client_id):
        dst = BROADCAST if client_id == 0xFFFF else client_id
        self.connection.send_data(dst, K_PACKET, bytes(data))

    def on_data(self, src, kind, payload):
        if self.core is None or self.core.netpacket is None:
            return
        if kind == K_READY and self.slot == 0:
            self.core.netpacket_connected(src)
        elif kind == K_PACKET:
            self.core.netpacket_receive(payload, src)

    def on_left(self, slot, lost=False):
        super().on_left(slot, lost)
        if self.slot == 0 and self.core is not None and self.core.netpacket is not None:
            self.core.netpacket_disconnected(slot)

    def on_joined(self, slot):
        if self.left.pop(slot, None) is not None:
            self.status = f'{self.name(slot)} is back'

    def rejoined(self):
        super().rejoined()
        if self.core is not None and self.core.netpacket is not None:
            self.connection.send_data(BROADCAST, K_READY, b'{}')  # The host's core connects this seat again
            self.status = 'Back in the room: link ready'

    def frames_due(self):
        self.poll()
        if self.core is not None and self.core.netpacket is not None:
            self.core.netpacket_poll()
        return 1


SESSIONS = {'lockstep': LockstepSession, 'link': LinkSession, 'netpacket': NetpacketSession}
