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
HELLO, WELCOME, ERROR = 1, 2, 10
G_DATA, G_LEFT, G_JOINED = 20, 21, 22
BROADCAST = 0xFF

# G_DATA kinds
K_READY, K_STATE, K_INPUT, K_CRC, K_LINK, K_PACKET, K_RESYNC_REQUEST = 1, 2, 3, 4, 5, 6, 7

CHECK_EVERY = 300           # Frames between state checksums (5 seconds)
LOAD_TIMEOUT = 90           # Seconds the host waits for a guest's game to load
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
    """A game process's link to the hub: a reader thread and a queue of messages."""

    def __init__(self, address, token, slot, name='Player', timeout=15, key=None):
        import room_crypto
        self.sock = room_crypto.connect(address, key, timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock.settimeout(None)
        self.messages = deque()
        self.direct = None   # A handler that takes some messages at once, on the reader thread
        self.on_close = None  # Called on the reader thread when the connection ends
        self.closed = False
        self.error = ''
        self._send_lock = threading.Lock()
        self.send(json_frame(HELLO, {'app': 'retro-pocket', 'protocol': PROTOCOL, 'role': 'game',
                                     'token': token, 'slot': slot, 'name': name}))
        self._thread = threading.Thread(target=self._read, name='netplay-reader', daemon=True)
        self._thread.start()

    def _read(self):
        frames = Frames()
        try:
            while True:
                data = self.sock.recv(1 << 16)
                if not data:
                    break
                for message in frames.feed(data):
                    if self.direct is None or not self.direct(*message):
                        self.messages.append(message)
        except (OSError, ValueError) as exc:
            self.error = str(exc)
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

    def close(self):
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


def connect(online):
    """The session for the lobby's ``online`` settings (from the --online argument)."""
    mode = online.get('mode')
    if mode not in SESSIONS:
        raise ValueError(f'Unknown online play mode {mode!r}')
    host, _, port = str(online['address']).rpartition(':')
    key = online.get('key') or os.environ.get(ROOM_KEY_VARIABLE)
    if not key:
        raise ValueError("Online play needs the room's key")
    connection = Connection((host.strip('[]'), int(port)), online['token'], int(online['slot']),
                            online.get('name', 'Player'), key=bytes.fromhex(key))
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
        self.slot = int(online['slot'])
        self.players = max(1, int(online.get('players', 2)))
        self.names = online.get('names') or {}
        self.status = 'Connecting…'
        self.core = None
        self.left = {}       # slot -> the first frame it no longer plays
        self.offline = False

    def name(self, slot):
        return self.names.get(str(slot)) or f'Player {slot + 1}'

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
        while self.connection.messages:
            kind, payload = self.connection.messages.popleft()
            try:
                self.handle(kind, payload)
            except (ValueError, KeyError, struct.error, zlib.error, RuntimeError) as exc:
                print(f'Online play: ignored a message ({exc})', file=sys.stderr)
        if self.connection.closed and not self.offline:
            self.offline = True
            self.lost()

    def handle(self, kind, payload):
        if kind == G_DATA and len(payload) >= 3:
            self.on_data(payload[0], payload[2], payload[3:])
        elif kind == G_LEFT and payload:
            self.on_left(payload[0])
        elif kind == ERROR:
            self.status = json.loads(payload).get('message', 'The host refused this game')

    def on_data(self, src, kind, payload):
        pass

    def on_left(self, slot):
        self.left.setdefault(slot, 0)
        self.status = f'{self.name(slot)} left the game'

    def lost(self):
        if self.connection.error:  # For the log: the players read plain words
            print(f'Online play: the connection to the host ended: {self.connection.error}', file=sys.stderr)
        self.status = 'Offline: the connection to the host was lost. Esc closes the game.'

    def close(self):
        self.connection.close()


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

    # Start: guests load, say so, and receive the host's machine state.
    def start(self, core):
        super().start(core)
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

    def on_data(self, src, kind, payload):
        if kind == K_READY and self.slot == 0:
            self.ready.add(src)
            info = json.loads(payload or b'{}')
            mine = self.core.library_version if self.core else ''
            if info.get('core') and mine and info['core'] != mine:
                print(f'Online play: {self.name(src)} runs core {info["core"]}, the host {mine}', file=sys.stderr)
            if self.synced:  # A guest that reloaded: give it the game as it is now
                self._send_state(src)
            self._maybe_begin()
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

    def on_left(self, slot):
        if slot >= self.players:
            return
        self.left.setdefault(slot, self.newest.get(slot, 0) + 1)
        self.status = f'{self.name(slot)} left; their side stands still'
        self.ready.discard(slot)
        self._maybe_begin()

    def lost(self):
        super().lost()
        for slot in range(self.players):
            if slot != self.slot:
                self.left.setdefault(slot, self.newest.get(slot, 0) + 1)
        self.synced = True  # Play on alone rather than wait forever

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
            if self.slot == 0 and self.core is not None:
                self.waiting_since = getattr(self, 'waiting_since', None) or time.monotonic()
                if time.monotonic() - self.waiting_since > LOAD_TIMEOUT:
                    for slot in self._guests() - self.ready:  # Never loaded: play without them
                        self.on_left(slot)
            return 0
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

    def on_left(self, slot):
        super().on_left(slot)
        self.status = f'{self.name(slot)} left: the link cable is unplugged'

    def lost(self):
        super().lost()
        self._partner_gone()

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

    def on_left(self, slot):
        super().on_left(slot)
        if self.slot == 0 and self.core is not None and self.core.netpacket is not None:
            self.core.netpacket_disconnected(slot)

    def frames_due(self):
        self.poll()
        if self.core is not None and self.core.netpacket is not None:
            self.core.netpacket_poll()
        return 1


SESSIONS = {'lockstep': LockstepSession, 'link': LinkSession, 'netpacket': NetpacketSession}
