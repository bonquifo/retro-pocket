"""Nintendo Wi-Fi Connection, served inside a room: the online modes of Mario Kart DS and Super Smash Bros. Brawl.

Nintendo closed these games' internet service in 2014. In a room (lobby.py)
Retro Pocket stands in for its servers: the host runs them (Server), and every
player's Retro Pocket answers its own game on this computer (Front) and passes
everything through the room's encrypted connection. No one outside the room
is involved, and the room's players see each other alone.

The game is pointed at this computer by patching its memory while it runs (a
melonDS cheat for the DS, Dolphin patches for the Wii): the ROM or disc stays
as it is.

- Front (every player): listens on 127.0.0.1 only, on the ports the game uses
  (HTTP for the login, GameSpy's TCP 29900, 29901, 28910 and 29920, UDP 27900
  and 27901) and on "player ports" (47700 and up), one for each player of the
  room's games. It passes what the game sends to the server, and only ever
  sends to the game's own sockets on this computer.
- Server (the host): the login (NAS), presence and friends (GPCM, GPSP),
  the open matches (QR2 and the server browser), NAT negotiation, and the
  relay between the players' games.

Every game sees every player at one address on its own computer (the DS's
host, 10.64.0.1 in melonDS's network, or 127.0.0.1 for Dolphin) and that
player's port, the same on every computer: the relay carries what a game
sends to a player port to that player's game, from the sender's player port.
"""
import base64
import hashlib
import os
import queue
import re
import secrets
import selectors
import socket
import string
import struct
import sys
import threading
import time

HTTP_PORT = 47680
TCP_SERVICES = {'http': HTTP_PORT, 'gpcm': 29900, 'gpsp': 29901, 'sb': 28910, 'stats': 29920}
UDP_SERVICES = {'qr2': 27900, 'natneg': 27901}
SERVICE_NUMBERS = {name: number for number, name in enumerate((*TCP_SERVICES, *UDP_SERVICES), 1)}
SERVICE_NAMES = {number: name for name, number in SERVICE_NUMBERS.items()}
PLAYER_PORT = 47700
MAX_ENDPOINTS = 32
VERBOSE = bool(os.environ.get('RETRO_POCKET_WFC_LOG'))

# Front <-> server messages
OPEN, DATA, CLOSE, DATAGRAM, RELAY, DELIVER, PORTS = range(1, 8)
_ADDR = struct.Struct('!4sH')
MAX_DATAGRAM = 4096
MAX_STREAMS = 64
STREAM_LIMIT = 64 * 1024     # What one connection may have waiting


class Game:
    def __init__(self, name, key, platform):
        self.name, self.key, self.platform = name, key.encode(), platform

    @property
    def host(self):
        """The address its players appear at, as the game sees it."""
        return '10.64.0.1' if self.platform == 'NDS' else '127.0.0.1'


# GameSpy's name for each game, and the key its server list is encrypted with.
GAMES = {game.name: game for game in (Game('mariokartds', 'yeJ3x8', 'NDS'),
                                      Game('smashbrosxwii', '3AxIg4', 'Wii'))}


def log(*parts):
    if VERBOSE:
        print('wfc:', *parts, file=sys.stderr, flush=True)


# ----- Encodings -------------------------------------------------------------------

_DWC_ALPHABET = bytes.maketrans(b'+/=', b'.-*')
_DWC_BACK = bytes.maketrans(b'.-*', b'+/=')


def dwc_b64encode(data: bytes) -> str:
    """The login server's base64: '.', '-' and '*' for '+', '/' and '='."""
    return base64.b64encode(data).translate(_DWC_ALPHABET).decode('ascii')


def dwc_b64decode(text: str) -> bytes:
    return base64.b64decode(text.encode('ascii').translate(_DWC_BACK), validate=True)


def parse_gamespy(text: str):
    """'\\cmd\\value\\key\\value...' (without \\final\\) -> (cmd, value, {key: value}); ValueError if malformed."""
    if not text.startswith('\\'):
        raise ValueError('not a GameSpy message')
    parts = text[1:].split('\\')
    if len(parts) % 2:
        parts.append('')
    pairs = list(zip(parts[::2], parts[1::2]))
    if not pairs or not pairs[0][0]:
        raise ValueError('no command')
    return pairs[0][0], pairs[0][1], dict(pairs[1:])


def gamespy(command, value='', **fields) -> bytes:
    text = f'\\{command}\\{value}' + ''.join(f'\\{key}\\{fields[key]}' for key in fields) + '\\final\\'
    return text.encode('latin-1', 'replace')


def _md5(text) -> str:
    return hashlib.md5(text.encode('latin-1') if isinstance(text, str) else text).hexdigest()


def gpcm_proof(nas_challenge, token, first, second):
    """GPCM's login hash: the client's response (client then server challenge), or the server's proof (reversed)."""
    password = _md5(nas_challenge)
    return _md5(password + ' ' * 48 + token + first + second + password)


def friend_code(pid: int, gamecode: str) -> str:
    """The friend code a game shows for a profile: 1234-5678-9012."""
    data = struct.pack('<I', pid) + gamecode[:4][::-1].encode('ascii')
    if gamecode.startswith(('RSB', 'RPB')) or gamecode[:1] not in 'RSHWXY':
        crc = 0
        for byte in data:  # CRC-8, polynomial 7
            crc ^= byte
            for _ in range(8):
                crc = (crc << 1 ^ 7 if crc & 0x80 else crc << 1) & 0xFF
        number = pid | (crc & 0x7F) << 32
    else:
        number = pid | (hashlib.md5(data).digest()[0] & 0xFE) << 31
    text = f'{number:012d}'
    return f'{text[:4]}-{text[4:8]}-{text[8:]}'


# ----- The server browser's cipher (GameSpy "enctypeX") ----------------------------

def _x_key(key: bytes, challenge: bytearray, seed: bytes):
    for i, byte in enumerate(seed):
        challenge[key[i % len(key)] * i & 7] ^= challenge[i & 7] ^ byte
    table = bytearray(range(256)) + bytearray(5)
    n1 = n2 = 0
    for count in range(255, -1, -1):
        pick = 0
        if count:
            mask = 1
            while mask < count:
                mask = mask << 1 | 1
            tries = 0
            while True:
                n1 = table[n1 & 0xFF] + challenge[n2]
                n2 += 1
                if n2 >= len(challenge):
                    n2 = 0
                    n1 += len(challenge)
                pick = n1 & mask
                tries += 1
                if tries > 11:
                    pick %= count
                if pick <= count:
                    break
        table[count], table[pick] = table[pick], table[count]
    table[256], table[257], table[258], table[259] = table[1], table[3], table[5], table[7]
    table[260] = table[n1 & 0xFF]
    return table


def _x_byte(k, d, decrypt=False):
    a, b = k[256], k[257]
    c = k[a]
    k[256] = (a + 1) & 0xFF
    k[257] = (b + c) & 0xFF
    a = k[260]
    b = k[k[257]]
    c = k[a]
    k[a] = b
    b = k[257]
    k[b] = k[k[259]]
    b = k[259]
    k[b] = k[k[256]]
    k[k[256]] = c
    b = (k[c] + k[258]) & 0xFF
    k[258] = b
    c = k[k[259]]
    a = k[b]
    c = (k[k[257]] + c) & 0xFF
    c = (k[k[260]] + c) & 0xFF
    b = k[c]
    a = (a + k[k[256]]) & 0xFF
    out = k[b] ^ k[a] ^ d
    if decrypt:
        k[260], k[259] = d, out
    else:
        k[260], k[259] = out, d
    return out


def encrypt_x(key: bytes, challenge: bytes, data: bytes) -> bytes:
    """A server list as the game's server browser expects it: a 20-byte header, then the data, enciphered."""
    header = bytearray(secrets.token_bytes(20))
    header[0] = 5 ^ 0xEC            # The header's own length, 7, less 2
    header[1] = header[2] = 0
    header[6] = 13 ^ 0xEA           # 13 random bytes follow, which seed the cipher
    table = _x_key(key, bytearray(challenge[:8]), header[7:20])
    return bytes(header) + bytes(_x_byte(table, d) for d in data)


def decrypt_x(key: bytes, challenge: bytes, data: bytes) -> bytes:
    """encrypt_x's reverse (what the game does), for tests."""
    start = (data[0] ^ 0xEC) + 2
    size = data[start - 1] ^ 0xEA
    table = _x_key(key, bytearray(challenge[:8]), data[start:start + size])
    return bytes(_x_byte(table, d, decrypt=True) for d in data[start + size:])


# ----- Server browser filters ------------------------------------------------------

_TOKEN = re.compile(r"\s*(?:(\d+)|'([^']*)'|\"([^\"]*)\"|([A-Za-z_][A-Za-z0-9_+]*)|(<=|>=|!=|<>|==|=|<|>|&|\||\+|-|\*|/|\(|\)))")
_COMPARE = {'=', '==', '!=', '<>', '<', '>', '<=', '>=', 'like'}


class Filter:
    """A server browser filter, such as "dwc_mver = 3 and dwc_pid != 1 and (rk = 'vs')", as a test of a match."""

    def __init__(self, text):
        self.tokens = []
        position = 0
        text = text.strip()
        while position < len(text):
            match = _TOKEN.match(text, position)
            if not match or match.end() == position:
                raise ValueError(f'bad filter at {text[position:position + 20]!r}')
            number, quoted, dquoted, name, op = match.groups()
            if number is not None:
                self.tokens.append(('value', int(number)))
            elif quoted is not None or dquoted is not None:
                self.tokens.append(('value', quoted if quoted is not None else dquoted))
            elif name is not None and name.lower() in ('and', 'or', 'not', 'like'):
                self.tokens.append(('op', name.lower()))
            elif name is not None:
                self.tokens.append(('name', name))
            else:
                self.tokens.append(('op', op))
            position = match.end()
        self.index = 0
        self.tree = self._or() if self.tokens else ('value', 1)
        if self.index != len(self.tokens):
            raise ValueError('bad filter')

    def _peek(self, *ops):
        if self.index < len(self.tokens) and self.tokens[self.index][0] == 'op' and self.tokens[self.index][1] in ops:
            self.index += 1
            return self.tokens[self.index - 1][1]
        return None

    def _or(self):
        node = self._and()
        while self._peek('or', '|'):
            node = ('or', node, self._and())
        return node

    def _and(self):
        node = self._not()
        while self._peek('and', '&'):
            node = ('and', node, self._not())
        return node

    def _not(self):
        if self._peek('not'):
            return ('not', self._not())
        return self._compare()

    def _compare(self):
        node = self._sum()
        op = self._peek(*_COMPARE)
        if op:
            node = (op, node, self._sum())
        return node

    def _sum(self):
        node = self._product()
        while True:
            op = self._peek('+', '-')
            if not op:
                return node
            node = (op, node, self._product())

    def _product(self):
        node = self._operand()
        while True:
            op = self._peek('*', '/')
            if not op:
                return node
            node = (op, node, self._operand())

    def _operand(self):
        if self.index >= len(self.tokens):
            raise ValueError('filter ends early')
        kind, value = self.tokens[self.index]
        self.index += 1
        if kind == 'op' and value == '(':
            node = self._or()
            if not self._peek(')'):
                raise ValueError('unbalanced filter')
            return node
        if kind == 'op' and value == '-':
            return ('-', ('value', 0), self._operand())
        if kind == 'op':
            raise ValueError(f'unexpected {value!r} in filter')
        return (kind, value)

    def matches(self, data):
        try:
            return bool(self._eval(self.tree, data))
        except (ValueError, TypeError, ZeroDivisionError):
            return False

    @staticmethod
    def _number(value):
        if isinstance(value, int):
            return value
        try:
            return int(str(value).strip())
        except ValueError:
            return None

    def _eval(self, node, data):
        kind = node[0]
        if kind == 'value':
            return node[1]
        if kind == 'name':
            return data.get(node[1], '')
        if kind == 'not':
            return not self._eval(node[1], data)
        if kind == 'and':
            return self._eval(node[1], data) and self._eval(node[2], data)
        if kind == 'or':
            return self._eval(node[1], data) or self._eval(node[2], data)
        left, right = self._eval(node[1], data), self._eval(node[2], data)
        if kind == 'like':
            pattern = '^' + '.*'.join(re.escape(part) for part in str(right).split('%')) + '$'
            return re.match(pattern, str(left), re.IGNORECASE) is not None
        a, b = self._number(left), self._number(right)
        if kind in ('+', '-', '*', '/'):
            if a is None or b is None:
                return 0
            return {'+': a + b, '-': a - b, '*': a * b, '/': a // b if b else 0}[kind]
        if a is None or b is None:
            a, b = str(left), str(right)
        return {'=': a == b, '==': a == b, '!=': a != b, '<>': a != b, '<': a < b, '>': a > b,
                '<=': a <= b, '>=': a >= b}[kind]


# ----- Match commands (what games send each other through the server) -----------------

_MATCH_MAGIC = (b'SBCM', b'\xbb\x49\xcc\x4d')
RESERVATION, RESV_OK, TELL_ADDR = 1, 2, 6


def is_match_command(data: bytes) -> bool:
    return data[:4] in _MATCH_MAGIC


def rewrite_match_command(data: bytes, ip: bytes, port: int):
    """The command with its sender's addresses set to ``ip``:``port``, or None if it is malformed.

    Every player of a room is at one address with a port of its own, so a game
    would take the others for players behind its own router and try their
    addresses on its own network instead: those are set to the player port too.
    """
    if not 0x14 <= len(data) <= 0x94 or not is_match_command(data):
        return None
    version, command, size = struct.unpack_from('<IBB', data, 4)
    if version not in (3, 11, 90) or size + 0x14 != len(data) or size & 3:
        return None
    out = bytearray(data)
    struct.pack_into('<H4s', out, 0x0A, port, ip)  # The sender's address, as the server knows it
    body = 0x14

    def address(at):
        if body + at + 8 <= len(out):
            out[body + at:body + at + 4] = ip
            struct.pack_into('<I', out, body + at + 4, port)

    if command == RESERVATION:
        if version in (3, 11) and size >= 0x0C:
            address(0x04)
        elif version == 90 and size >= 0x24:
            address(0x04)
            address(0x0C)
    elif command == RESV_OK:
        if version in (3, 11) and size >= 0x0C:
            count, = struct.unpack_from('<I', out, body)
            if count > 29 or 4 + count * 4 + 8 > size:
                return None
            address(4 + count * 4)
        elif version == 90 and size >= 0x34:
            address(0x0C)
            address(0x14)
    elif command == TELL_ADDR:
        if size != 8:
            return None
        address(0)
    return bytes(out)


# ----- The server ------------------------------------------------------------------

def _random_text(n, alphabet=string.ascii_letters + string.digits):
    return ''.join(secrets.choice(alphabet) for _ in range(n))


class Endpoint:
    """A game's socket on one computer, known to every game by its player port."""

    def __init__(self, port, machine, address):
        self.port, self.machine, self.address = port, machine, address
        self.seen = time.monotonic()


class Server:
    """The host's Nintendo Wi-Fi Connection, for the players of one room.

    ``send(machine, message)`` delivers a message to a computer's Front; it
    must not block. Messages come in through feed(); everything runs on the
    server's own thread.
    """

    def __init__(self, game_name, send):
        self.game = GAMES[game_name]
        self.ip = socket.inet_aton(self.game.host)
        self.send = send
        self.inbox = queue.Queue()
        self.machines = set()
        self.streams = {}        # (machine, stream id) -> handler
        self.endpoints = {}      # (machine, address) -> Endpoint
        self.ports = {}          # player port -> Endpoint
        self.qr2 = {}            # (machine, address) -> Qr2Session
        self.tokens = {}         # login token -> what the login server learnt
        self.logins = {}         # profile id -> Gpcm
        self.natneg = {}         # cookie -> {index: client}
        self.closed = False
        self.thread = None

    # Running
    def start(self):
        self.thread = threading.Thread(target=self._run, name='wfc-server', daemon=True)
        self.thread.start()
        return self

    def join(self, machine):
        self.inbox.put(('join', machine, None))

    def leave(self, machine):
        self.inbox.put(('leave', machine, None))

    def feed(self, machine, message):
        self.inbox.put(('message', machine, message))

    def close(self):
        self.closed = True
        self.inbox.put(('close', None, None))

    def _run(self):
        while not self.closed:
            try:
                kind, machine, message = self.inbox.get(timeout=0.25)
            except queue.Empty:
                kind = None
            try:
                if kind == 'join':
                    self.machines.add(machine)
                    self._send_ports(machine)
                elif kind == 'leave':
                    self._machine_left(machine)
                elif kind == 'message':
                    self._message(machine, message)
                self._tick()
            except Exception as exc:  # A bad message never stops the server
                log('error', type(exc).__name__, exc)

    def _message(self, machine, message):
        if machine not in self.machines or not message:
            return
        kind = message[0]
        if kind == OPEN and len(message) == 6:
            sid, service = struct.unpack_from('!IB', message, 1)
            name = SERVICE_NAMES.get(service)
            if name in TCP_SERVICES and (machine, sid) not in self.streams and sum(
                    1 for m, _ in self.streams if m == machine) < MAX_STREAMS:
                handler = {'http': Http, 'gpcm': Gpcm, 'gpsp': Gpsp, 'sb': Browser, 'stats': Stats}[name]
                self.streams[machine, sid] = handler(self, machine, sid)
                self.streams[machine, sid].opened()
            else:
                self.send(machine, struct.pack('!BI', CLOSE, sid))
        elif kind == DATA and len(message) > 5:
            sid, = struct.unpack_from('!I', message, 1)
            handler = self.streams.get((machine, sid))
            if handler is not None:
                handler.received(message[5:])
        elif kind == CLOSE and len(message) == 5:
            sid, = struct.unpack_from('!I', message, 1)
            handler = self.streams.pop((machine, sid), None)
            if handler is not None:
                handler.closed()
        elif kind == DATAGRAM and len(message) >= 8:
            service = message[1]
            ip, port = _ADDR.unpack_from(message, 2)
            data = message[8:]
            if SERVICE_NAMES.get(service) == 'qr2':
                self._qr2(machine, (socket.inet_ntoa(ip), port), data)
            elif SERVICE_NAMES.get(service) == 'natneg':
                self._natneg(machine, (socket.inet_ntoa(ip), port), data)
        elif kind == RELAY and len(message) >= 9:
            port, = struct.unpack_from('!H', message, 1)
            ip, source_port = _ADDR.unpack_from(message, 3)
            self._relay(machine, (socket.inet_ntoa(ip), source_port), port, message[9:])

    def _machine_left(self, machine):
        self.machines.discard(machine)
        for key in [key for key in self.streams if key[0] == machine]:
            self.streams.pop(key).closed()
        for key in [key for key in self.qr2 if key[0] == machine]:
            self.qr2.pop(key)
        for key in [key for key in self.endpoints if key[0] == machine]:
            endpoint = self.endpoints.pop(key)
            self.ports.pop(endpoint.port, None)
        self._broadcast_ports()

    # Sending to games
    def stream_send(self, machine, sid, data):
        for i in range(0, len(data), 16384):
            self.send(machine, struct.pack('!BI', DATA, sid) + data[i:i + 16384])

    def stream_close(self, machine, sid):
        if self.streams.pop((machine, sid), None) is not None:
            self.send(machine, struct.pack('!BI', CLOSE, sid))

    def datagram(self, service, machine, address, data):
        self.send(machine, bytes((DATAGRAM, SERVICE_NUMBERS[service])) + _ADDR.pack(
            socket.inet_aton(address[0]), address[1]) + data)

    # Player ports
    def endpoint(self, machine, address, create=True):
        endpoint = self.endpoints.get((machine, address))
        if endpoint is None and create:
            free = [p for p in range(PLAYER_PORT, PLAYER_PORT + MAX_ENDPOINTS) if p not in self.ports]
            if not free:  # Reuse the port of the game socket quiet the longest
                oldest = min(self.ports.values(), key=lambda e: e.seen)
                if time.monotonic() - oldest.seen < 300:
                    return None
                del self.endpoints[oldest.machine, oldest.address]
                free = [oldest.port]
            endpoint = Endpoint(free[0], machine, address)
            self.endpoints[machine, address] = endpoint
            self.ports[endpoint.port] = endpoint
            log('player port', endpoint.port, 'for', machine, address)
            self._broadcast_ports()
        if endpoint is not None:
            endpoint.seen = time.monotonic()
        return endpoint

    def _ports_message(self):
        return bytes((PORTS,)) + b''.join(struct.pack('!H', p) for p in sorted(self.ports))

    def _send_ports(self, machine):
        self.send(machine, self._ports_message())

    def _broadcast_ports(self):
        message = self._ports_message()
        for machine in self.machines:
            self.send(machine, message)

    def _relay(self, machine, source, port, data):
        sender = self.endpoint(machine, source)
        target = self.ports.get(port)
        if sender is None or target is None or target is sender:
            return
        if is_match_command(data):
            data = rewrite_match_command(data, self.ip, sender.port)
            if data is None:
                return
        self.send(target.machine, struct.pack('!BH', DELIVER, sender.port) + _ADDR.pack(
            socket.inet_aton(target.address[0]), target.address[1]) + data)

    # QR2: games announcing the matches they host, and the server's messages to them
    def _qr2(self, machine, address, data):
        if len(data) < 5:
            return
        kind, key = data[0], data[1:5]
        if kind == 0x09:  # Is the service up?
            if data[5:].rstrip(b'\0').decode('latin-1') in GAMES:
                self.datagram('qr2', machine, address, b'\xfe\xfd\x09\x00\x00\x00\x00')
            return
        session = self.qr2.get((machine, address))
        if kind == 0x03:
            self._heartbeat(machine, address, key, data[5:], session)
        elif session is None:
            return
        elif kind == 0x01:  # The answer to the challenge (not checked: everyone here is in the room)
            session.registered = True
            session.seen = time.monotonic()
            self.datagram('qr2', machine, address, b'\xfe\xfd\x0a' + session.key)
        elif kind == 0x08:  # Keep alive
            session.seen = time.monotonic()
            self.datagram('qr2', machine, address, b'\xfe\xfd\x08\x00\x00\x00\x00')
        elif kind == 0x07:  # A message arrived: send the next one
            if session.outbox:
                session.outbox.pop(0)
                session.tries, session.next = 0, 0.0
                self._tick()

    def _heartbeat(self, machine, address, key, body, session):
        fields = body.split(b'\0')
        data = {}
        for name, value in zip(fields[::2], fields[1::2]):
            if not name:
                break
            name = name.decode('latin-1')
            if not name.startswith('+'):
                data[name] = value.decode('latin-1')
        if data.get('statechanged') == '2':  # It stopped hosting
            self.qr2.pop((machine, address), None)
            return
        endpoint = self.endpoint(machine, address)
        if endpoint is None:
            return
        if session is None:
            if len(self.qr2) >= 4 * MAX_ENDPOINTS:
                return
            session = self.qr2[machine, address] = Qr2Session(endpoint)
        session.key = key
        session.seen = time.monotonic()
        knows_address = data.get('publicip', '0') not in ('', '0')
        for name in ('publicip', 'publicport', 'localport') + tuple(n for n in data if n.startswith('localip')):
            data.pop(name, None)
        session.data = data
        if not session.registered or not knows_address:
            # The challenge tells the game its address, as the others see it.
            text = _random_text(6) + '00' + self.ip.hex().upper() + f'{endpoint.port:04X}'
            self.datagram('qr2', machine, address, b'\xfe\xfd\x01' + key + text.encode() + b'\0')

    def message_game(self, endpoint_port, message):
        """Send a match command (or NAT negotiation packet) from another player to the game at a player port."""
        target = self.ports.get(endpoint_port)
        session = target and self.qr2.get((target.machine, target.address))
        if session is None:
            log('message for unknown player port', endpoint_port)
            return
        if len(session.outbox) >= 32:
            return
        session.outbox.append(message)
        self._tick()

    def _tick(self):
        now = time.monotonic()
        for session in self.qr2.values():
            # One message at a time, each until the game acknowledges it (or gives no sign for 10 seconds).
            if session.outbox and session.next <= now:
                if session.tries >= 10:
                    session.outbox.pop(0)
                    session.tries = 0
                    continue
                if session.tries == 0:
                    session.count = (session.count + 1) & 0xFFFFFFFF
                session.tries += 1
                session.next = now + 1.0
                packet = b'\xfe\xfd\x06' + session.key + struct.pack('!I', session.count) + session.outbox[0]
                self.datagram('qr2', session.endpoint.machine, session.endpoint.address, packet)
        for cookie, clients in list(self.natneg.items()):
            for client in clients.values():
                if client.get('connect') and not client.get('acked') and client['next'] <= now:
                    if client['tries'] >= 20:
                        client['connect'] = None
                        continue
                    client['tries'] += 1
                    client['next'] = now + 0.5
                    self.datagram('natneg', client['machine'], client['negotiate'], client['connect'])
            if all(now - c['created'] > 60 for c in clients.values()):
                del self.natneg[cookie]
        for key, session in list(self.qr2.items()):
            if now - session.seen > 180:
                del self.qr2[key]

    def matches(self):
        """The announced matches: (player port, data)."""
        now = time.monotonic()
        return [(s.endpoint.port, s.data) for s in self.qr2.values() if s.registered and now - s.seen < 90]

    # NAT negotiation: telling two games each other's address
    def _natneg(self, machine, address, data):
        if len(data) < 12 or data[:6] != b'\xfd\xfc\x1e\x66\x6a\xb2':
            return
        version, kind = data[6], data[7]
        cookie = data[8:12]
        body = data[12:]
        header = data[:6] + bytes((version,))
        if kind == 0x00 and len(body) >= 10:  # Init
            port_type, index, use_game_port = body[0], body[1], body[2]
            self.datagram('natneg', machine, address, header + b'\x01' + cookie + bytes((port_type, index))
                          + b'\xff\xff\x6d\x16\xb5\x7d\xea')
            clients = self.natneg.setdefault(cookie, {})
            if index not in clients and len(clients) >= 8 or len(self.natneg) > 256:
                return
            client = clients.setdefault(index, {'machine': machine, 'negotiate': None, 'game': None,
                                                'created': time.monotonic(), 'version': version})
            if client['machine'] != machine:
                return
            if port_type != 0:
                client['negotiate'] = address
            if port_type == 0 or not use_game_port:
                client['game'] = address
            self._natneg_pair(cookie, header)
        elif kind == 0x06 and len(body) >= 2:  # Connect acknowledged
            client = self.natneg.get(cookie, {}).get(body[1])
            if client is not None and client['machine'] == machine:
                client['acked'] = True
        elif kind == 0x0D and len(body) >= 9:  # Report
            reply = bytearray(header + b'\x0e' + cookie + body[:9])
            reply[14] = 0
            self.datagram('natneg', machine, address, bytes(reply))
        elif kind == 0x0F and len(body) >= 6:  # Pre-init
            reply = bytearray(body[:6])
            reply[1] = 2  # Ready
            self.datagram('natneg', machine, address, header + b'\x10' + cookie + bytes(reply))
        elif kind == 0x0A:  # Address check: its address as the others see it
            endpoint = self.endpoint(machine, address)
            if endpoint is not None:
                self.datagram('natneg', machine, address, header + b'\x0b' + cookie + body[:3] + self.ip
                              + struct.pack('!H', endpoint.port) + body[9:])

    def _natneg_pair(self, cookie, header):
        clients = self.natneg[cookie]
        ready = [(i, c) for i, c in clients.items() if c['negotiate'] and c['game'] and not c.get('connect')]
        if len(ready) < 2:
            return
        for (i, client), (j, other) in ((ready[0], ready[1]), (ready[1], ready[0])):
            target = self.endpoint(other['machine'], other['game'])
            if target is None:
                return
            client['connect'] = header + b'\x05' + cookie + self.ip + struct.pack('!H', target.port) + b'\x42\x00'
            client['tries'], client['next'], client['acked'] = 0, 0.0, False
        self._tick()


class Qr2Session:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.key = b'\0\0\0\0'
        self.data = {}
        self.registered = False
        self.seen = time.monotonic()
        self.count = 0
        self.outbox = []       # Messages from other players, in order
        self.tries = 0
        self.next = 0.0


# ----- TCP services -----------------------------------------------------------------

class Stream:
    """One TCP connection from a game, on the server."""

    limit = STREAM_LIMIT

    def __init__(self, server, machine, sid):
        self.server, self.machine, self.sid = server, machine, sid
        self.buffer = b''

    def opened(self):
        pass

    def received(self, data):
        self.buffer += data
        if len(self.buffer) > self.limit:
            self.close()
            return
        self.process()

    def process(self):
        pass

    def write(self, data):
        self.server.stream_send(self.machine, self.sid, data)

    def close(self):
        self.server.stream_close(self.machine, self.sid)
        self.closed()

    def closed(self):
        pass


class Http(Stream):
    """The login server (nas.nintendowifi.net) and the connection test (conntest.nintendowifi.net)."""

    def process(self):
        head, found, rest = self.buffer.partition(b'\r\n\r\n')
        if not found:
            return
        lines = head.decode('latin-1').split('\r\n')
        method, path = (lines[0].split(' ') + ['', ''])[:2]
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(':')
            headers[name.strip().lower()] = value.strip()
        try:
            length = int(headers.get('content-length', '0'))
        except ValueError:
            length = -1
        if not 0 <= length <= 16384:
            self.close()
            return
        if len(rest) < length:
            return
        body = rest[:length]
        log('http', method, path, headers.get('host', ''), body[:300])
        if method == 'GET':
            page = (b'<!DOCTYPE html><html><head><title>HTML Page</title></head>'
                    b'<body bgcolor="#FFFFFF">This is test.html page</body></html>')
            self.reply(page, 'text/html', ('X-Organization', 'Nintendo'))
        elif method == 'POST' and path.split('?')[0] in ('/ac', '/pr'):
            try:
                fields = {}
                for pair in body.decode('ascii').split('&'):
                    if pair:
                        name, _, value = pair.partition('=')
                        fields[name] = dwc_b64decode(value.replace('%2A', '*').replace('%2a', '*'))
            except (ValueError, UnicodeDecodeError):
                self.reply(b'Bad Request', 'text/plain', status='400 Bad Request')
                return
            answer = self.account(fields) if path.startswith('/ac') else self.profanity(fields)
            text = '&'.join(f'{k}={dwc_b64encode(str(v).encode("latin-1", "replace"))}' for k, v in answer.items())
            self.reply(text.encode() + b'\0', 'text/plain')
        elif method == 'POST' and path.split('?')[0] == '/download':
            # The download server (dls1): Retro Pocket has nothing to hand out, so every list is empty.
            action = b''
            for pair in body.split(b'&'):
                name, _, value = pair.partition(b'=')
                if name == b'action':
                    try:
                        action = dwc_b64decode(value.decode('ascii').replace('%2A', '*').replace('%2a', '*'))
                    except (ValueError, UnicodeDecodeError):
                        pass
            if action == b'count':
                self.reply(b'0', 'text/plain', ('X-DLS-Host', 'http://127.0.0.1/'))
            elif action == b'list':
                self.reply(b'', 'text/plain', ('X-DLS-Host', 'http://127.0.0.1/'))
            else:
                self.reply(b'Not Found', 'text/plain', status='404 Not Found')
        else:
            self.reply(b'Not Found', 'text/plain', status='404 Not Found')

    def reply(self, body, kind, *extra, status='200 OK'):
        head = [f'HTTP/1.1 {status}', 'Server: Nintendo Wii (http)', f'Content-Type: {kind}',
                f'Content-Length: {len(body)}', 'Connection: close', *(f'{k}: {v}' for k, v in extra)]
        self.write('\r\n'.join(head).encode() + b'\r\n\r\n' + body)
        self.close()

    def account(self, fields):
        action = fields.get('action', b'').decode('latin-1').lower()
        now = time.gmtime()
        answer = {'retry': '0', 'datetime': time.strftime('%Y%m%d%H%M%S', now)}
        if action == 'acctcreate':
            answer.update(returncd='002', userid=str(secrets.randbelow(1 << 42)))
        elif action == 'login':
            try:
                userid = int(fields['userid'])
                gamecd = fields['gamecd'].decode('ascii')
            except (KeyError, ValueError, UnicodeDecodeError):
                return dict(answer, returncd='103')
            challenge = _random_text(8)
            token = 'RP' + _random_text(62)
            wii = fields.get('unitcd', b'0') != b'0'
            name = fields.get('ingamesn') or fields.get('devname') or b''
            name = name.decode('utf-16-be' if wii else 'utf-16-le', 'replace').split('\0')[0]
            server = self.server
            if len(server.tokens) > 256:  # Forget the oldest
                for old in sorted(server.tokens, key=lambda t: server.tokens[t]['time'])[:64]:
                    del server.tokens[old]
            server.tokens[token] = {'challenge': challenge, 'userid': userid, 'gamecd': gamecd, 'name': name,
                                    'gsbrcd': fields.get('gsbrcd', b'').decode('latin-1', 'replace'),
                                    'wii': wii, 'machine': self.machine, 'time': time.monotonic()}
            answer.update(returncd='001', locator='gamespy.com', challenge=challenge, token=token)
        elif action == 'svcloc':
            answer.update(returncd='007', statusdata='Y', svchost='n/a', servicetoken='NDS/SVCLOC/TOKEN')
            if fields.get('svc') in (b'9000', b'9001'):  # The download server: this one, on its own port
                answer['svchost'] = f'{self.server.game.host}:{HTTP_PORT}'
                if fields['svc'] == b'9000':
                    answer['token'] = answer.pop('servicetoken')
        else:
            answer['returncd'] = '109'
        return answer

    @staticmethod
    def profanity(fields):
        words = fields.get('words', b'')
        count = max(1, words.count(b'\t\0') + words.count(b'\0\t') + 1) if words else 1
        return {'returncd': '000', 'prwords': '0' * count}


class GameSpyStream(Stream):
    def process(self):
        while b'\\final\\' in self.buffer:
            text, _, self.buffer = self.buffer.partition(b'\\final\\')
            try:
                command, value, fields = parse_gamespy(text.decode('latin-1'))
            except ValueError:
                self.error(0, 'Parse error', fatal=True)
                return
            log(type(self).__name__.lower(), self.machine, command, value, fields)
            self.command(command, value, fields)
            if (self.machine, self.sid) not in self.server.streams:
                return

    def command(self, command, value, fields):
        pass

    def error(self, code, message, fatal=False):
        extra = {'fatal': ''} if fatal else {}
        self.write(gamespy('error', '', err=code, **extra, errmsg=message, id=1))
        if fatal:
            self.close()


class Gpcm(GameSpyStream):
    """Presence: the login, the player's status, and friends (gpcm.gs.nintendowifi.net)."""

    def opened(self):
        self.challenge = _random_text(10, string.ascii_uppercase)
        self.pid = None
        self.info = None
        self.status = '|s|0|ss|Offline|ls||ip|0|p|0|qm|0'
        self.friends = []       # Profiles this player added
        self.authorized = set()  # Friends who added this player back
        self.details = {}
        self.write(gamespy('lc', '1', challenge=self.challenge, id=1))

    def command(self, command, value, fields):
        if command == 'ka':
            self.write(gamespy('ka'))
        elif command == 'login':
            self.login(fields)
        elif self.pid is None:
            if command != 'logout':
                self.error(256, 'Not logged in', fatal=True)
        elif command == 'status':
            self.status = (f"|s|{value}|ss|{fields.get('statstring', '')}|ls|{fields.get('locstring', '')}"
                           '|ip|0|p|0|qm|0')
            for pid in self.authorized:
                self.tell(pid, '100', self.status)
        elif command == 'getprofile':
            self.profile(fields)
        elif command == 'updatepro':  # The game keeps its user ID in the profile's last name
            for name in ('firstname', 'lastname'):
                if name in fields:
                    self.details[name] = fields[name][:64]
        elif command == 'addbuddy':
            self.add_friend(fields)
        elif command == 'delbuddy':
            pid = _int(fields.get('delprofileid'))
            if pid in self.friends:
                self.friends.remove(pid)
            if pid in self.authorized:
                self.authorized.discard(pid)
                self.tell(pid, '100', '|s|0|ss|Offline|ls||ip|0|p|0|qm|0')
        elif command == 'authadd':
            pid = _int(fields.get('fromprofileid'))
            other = self.server.logins.get(pid)
            if pid in self.authorized and other is not None:
                self.exchange_status(other)
        elif command == 'bm':
            other = self.server.logins.get(_int(fields.get('t')))
            if other is not None and other.pid in self.authorized and value.isdigit():
                other.write(gamespy('bm', value, f=self.pid, msg=fields.get('msg', '')[:512]))

    def login(self, fields):
        if self.pid is not None:
            self.error(256, 'Already logged in', fatal=True)
            return
        token = fields.get('authtoken', '')
        info = self.server.tokens.get(token)
        if info is None:
            self.error(256, 'Unknown login token', fatal=True)
            return
        client = fields.get('challenge', '')
        if fields.get('response') != gpcm_proof(info['challenge'], token, client, self.challenge):
            self.error(260, 'The password provided is incorrect', fatal=True)
            return
        pid = _int(fields.get('profileid')) or _profile_for(info)
        other = self.server.logins.get(pid)
        if other is not None and other is not self:
            if other.machine != self.machine:
                self.error(256, 'This profile is already online', fatal=True)
                return
            other.close()  # The same player again: its old connection is gone
        self.pid, self.info = pid, info
        self.server.logins[pid] = self
        self.sesskey = secrets.randbelow(290000000) + 10000000
        proof = gpcm_proof(info['challenge'], token, self.challenge, client)
        self.write(gamespy('lc', '2', sesskey=self.sesskey, proof=proof, userid=0 if not info['wii'] else info['userid'],
                           profileid=pid, uniquenick=self.nick(), lt=_random_text(22) + '__', id=fields.get('id', 1)))
        log('login', pid, info['name'])

    def nick(self):
        return f"rp{self.pid}"

    def profile(self, fields):
        pid = _int(fields.get('profileid'))
        other = self.server.logins.get(pid)
        if pid == self.pid:
            self.write(gamespy('pi', '', profileid=pid, nick=self.nick(), userid=self.info['userid'],
                               email=f'{self.nick()}@nds', sig=secrets.token_hex(16), uniquenick=self.nick(),
                               pid=11, firstname=self.details.get('firstname', ''),
                               lastname=self.details.get('lastname', ''), lon='0.000000', lat='0.000000', loc='',
                               id=fields.get('id', 1)))
        elif other is not None:
            code = '000000000' + other.info['gsbrcd'][:4] + '0000000'
            self.write(gamespy('pi', '', profileid=pid, nick=code, userid=0, email=code + '@nds',
                               sig=secrets.token_hex(16), uniquenick=code, pid=11, firstname='', lastname=code,
                               lon='0.000000', lat='0.000000', loc='', id=fields.get('id', 1)))
        else:
            self.error(2564, 'The profile requested is invalid')

    def add_friend(self, fields):
        pid = _int(fields.get('newprofileid'))
        if not pid or pid == self.pid:
            return
        if pid not in self.friends:
            if len(self.friends) >= 100:
                return
            self.friends.append(pid)
        other = self.server.logins.get(pid)
        if other is None or self.pid not in other.friends or pid in self.authorized:
            return
        # Both added each other: friends.
        self.authorized.add(pid)
        other.authorized.add(self.pid)
        for a, b in ((self, other), (other, self)):
            a.write(gamespy('bm', '4', f=b.pid, msg=''))
            if not a.info['wii']:
                a.write(gamespy('bm', '1', f=b.pid, msg='I have authorized your request to add me to your list'))
        self.exchange_status(other)

    def exchange_status(self, other):
        other.write(gamespy('bm', '100', f=self.pid, msg=self.status))
        self.write(gamespy('bm', '100', f=other.pid, msg=other.status))

    def tell(self, pid, kind, message):
        other = self.server.logins.get(pid)
        if other is not None and self.pid in other.authorized:
            other.write(gamespy('bm', kind, f=self.pid, msg=message))

    def closed(self):
        if self.pid is not None and self.server.logins.get(self.pid) is self:
            del self.server.logins[self.pid]
            for pid in self.authorized:
                other = self.server.logins.get(pid)
                if other is not None:
                    other.authorized.discard(self.pid)
                    other.write(gamespy('bm', '100', f=self.pid, msg='|s|0|ss|Offline|ls||ip|0|p|0|qm|0'))


def _int(text):
    try:
        value = int(str(text))
    except (TypeError, ValueError):
        return 0
    return value if 0 < value < 1 << 32 else 0


def _profile_for(info):
    """A player's profile number, the same every time they log in (the game keeps it in its save)."""
    digest = hashlib.sha256(f"{info['userid']}/{info['gsbrcd']}".encode()).digest()
    return 100000000 + int.from_bytes(digest[:8], 'big') % 900000000


class Gpsp(GameSpyStream):
    """Profile searches (gpsp.gs.nintendowifi.net)."""

    def command(self, command, value, fields):
        if command == 'ka':
            self.write(gamespy('ka'))
        elif command == 'otherslist':
            others = [o for o in fields.get('opids', '').split('|') if o.isdigit()]
            text = '\\otherslist\\' + ''.join(f'\\o\\{o}\\uniquenick\\rp{o}' for o in others[:100])
            self.write(text.encode() + b'\\oldone\\\\final\\')
        elif command in ('search', 'searchunique', 'nicks'):
            self.write(gamespy('bsrdone'))
        elif command == 'valid':
            self.write(gamespy('vr', '0'))
        else:
            self.error(0, 'Unknown command')


class Stats(Stream):
    """gamestats.gs.nintendowifi.net: answered, kept nowhere."""

    def opened(self):
        self.write(gamespy('lc', '1', challenge=_random_text(10, string.ascii_uppercase), id=1))

    def process(self):
        while b'\\final\\' in self.buffer:
            text, _, self.buffer = self.buffer.partition(b'\\final\\')
            log('stats', text[:200])


class Browser(Stream):
    """The server browser (<game>.ms<n>.gs.nintendowifi.net): lists of open matches, messages to their hosts."""

    def process(self):
        while len(self.buffer) >= 3:
            size, = struct.unpack_from('!H', self.buffer)
            if not 3 <= size <= 4096:
                self.close()
                return
            if len(self.buffer) < size:
                return
            packet, self.buffer = self.buffer[:size], self.buffer[size:]
            log('sb packet', packet[2], len(packet))
            if packet[2] == 0x00:
                self.server_list(packet)
            elif packet[2] == 0x02 and len(packet) > 9:
                self.forward(packet)

    def server_list(self, packet):
        try:
            _, rest = packet[9:].split(b'\0', 1)            # The game asked about
            game_name, rest = rest.split(b'\0', 1)          # The game asking
            challenge, rest = rest[:8], rest[8:]            # Binary: may hold zeros
            filter_text, keys, rest = rest.split(b'\0', 2)
            options, = struct.unpack_from('!I', rest)
        except (ValueError, struct.error):
            self.close()
            return
        game = GAMES.get(game_name.decode('latin-1'))
        if game is None or len(challenge) != 8:
            self.close()
            return
        server = self.server
        keys = [k for k in keys.decode('latin-1').split('\\')
                if k.strip() and k not in ('publicip', 'publicport', 'localport') and not k.startswith('localip')]
        out = bytearray(server.ip + struct.pack('!H', PLAYER_PORT))
        if options & 0x02:  # No list, only the client's address
            out += b'\0\0'
            self.write(encrypt_x(game.key, challenge, bytes(out)))
            return
        out.append(len(keys))
        for key in keys:
            out += b'\0' + key.encode('latin-1') + b'\0'
        out.append(0)  # No popular values
        filter_text = filter_text.decode('latin-1')
        try:
            test = Filter(filter_text)
        except ValueError:
            log('bad filter', filter_text)
            test = None
        found = 0
        for port, data in server.matches():
            if test is None or not test.matches(data) or found >= 64:
                continue
            found += 1
            flags = 0x40 | 0x10 | 0x02 | 0x20 | 0x08 | (0x04 if data.get('natneg', '0') != '0' else 0)
            out += bytes((flags,)) + server.ip + struct.pack('!H', port) + server.ip + struct.pack('!H', port)
            out += b'\0\0\0\0'
            for key in keys:
                out += b'\xff' + data.get(key, '').encode('latin-1', 'replace')[:255] + b'\0'
        out += b'\0\xff\xff\xff\xff'
        log('server list', filter_text, keys, found)
        self.write(encrypt_x(game.key, challenge, bytes(out)))

    def forward(self, packet):
        ip, port = packet[3:7], struct.unpack_from('!H', packet, 7)[0]
        message = packet[9:]
        log('sb message to', socket.inet_ntoa(ip), port, message[:48].hex())
        server = self.server
        if ip != server.ip or port not in server.ports:
            return
        if is_match_command(message):
            sender_ip, sender_port = message[0x0C:0x10], struct.unpack_from('<H', message, 0x0A)[0]
            sender = server.ports.get(sender_port)
            if sender_ip != server.ip or sender is None or sender.machine != self.machine:
                log('match command from an unknown player', sender_port)
                return
            message = rewrite_match_command(message, server.ip, sender_port)
            if message is None:
                return
        elif not (message[:2] == b'\xfd\xfc' and len(message) == 10):
            return
        server.message_game(port, message)


# ----- The front: this computer's end ----------------------------------------------

class Front:
    """Answers the game on this computer, for the room's server; listens on 127.0.0.1 only.

    ``send(message)`` passes a message to the server; deliver() takes the
    server's. Raises OSError from start() when a port is taken.
    """

    def __init__(self, send, host='127.0.0.1'):
        self.send = send
        self.host = host
        self.selector = selectors.DefaultSelector()
        self.listeners = {}
        self.udp = {}           # service -> socket
        self.relays = {}        # player port -> socket
        self.conns = {}         # stream id -> [socket, outgoing bytearray]
        self.known = {}         # The game's own sockets (source address -> last seen)
        self.inbox = queue.Queue()
        self.next_sid = 1
        self.closed = False
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)

    def start(self):
        try:
            for name, port in TCP_SERVICES.items():
                listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.listeners[listener] = name
                _exclusive(listener, tcp=True)
                listener.bind((self.host, port))
                listener.listen(16)
                listener.setblocking(False)
                self.selector.register(listener, selectors.EVENT_READ, ('listen', name))
            for name, port in UDP_SERVICES.items():
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self.udp[name] = sock
                _exclusive(sock)
                sock.bind((self.host, port))
                sock.setblocking(False)
                self.selector.register(sock, selectors.EVENT_READ, ('udp', name))
        except OSError:
            self._close_all()
            raise
        self.selector.register(self._wake_r, selectors.EVENT_READ, ('wake', None))
        self.thread = threading.Thread(target=self._run, name='wfc-front', daemon=True)
        self.thread.start()
        return self

    def deliver(self, message):
        self.inbox.put(message)
        try:
            self._wake_w.send(b'x')
        except OSError:
            pass

    def close(self):
        """Stop, and free the ports (in a few seconds at most)."""
        self.closed = True
        self.deliver(b'')
        thread = getattr(self, 'thread', None)
        if thread is not None and thread is not threading.current_thread():
            thread.join(3)

    def _run(self):
        while not self.closed:
            for sid, (sock, out) in self.conns.items():
                try:
                    self.selector.modify(sock, selectors.EVENT_READ | (selectors.EVENT_WRITE if out else 0),
                                         ('tcp', sid))
                except (KeyError, ValueError, OSError):
                    pass
            try:
                ready = self.selector.select(timeout=1.0)
            except OSError:
                ready = []
            for key, events in ready:
                kind, name = key.data
                try:
                    if kind == 'listen':
                        self._accept(key.fileobj, name)
                    elif kind == 'udp':
                        self._datagram(key.fileobj, name)
                    elif kind == 'relay':
                        self._relayed(key.fileobj, name)
                    elif kind == 'tcp':
                        if events & selectors.EVENT_READ:
                            self._read(name)
                        if events & selectors.EVENT_WRITE and name in self.conns:
                            self._write(name)
                    elif kind == 'wake':
                        self._wake_r.recv(4096)
                except OSError:
                    pass
            while True:
                try:
                    message = self.inbox.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._server_message(message)
                except (struct.error, ValueError, OSError) as exc:
                    log('front', exc)
        self._close_all()

    def _accept(self, listener, name):
        sock, address = listener.accept()
        if len(self.conns) >= MAX_STREAMS or address[0] != '127.0.0.1':
            sock.close()
            return
        sock.setblocking(False)
        sid = self.next_sid
        self.next_sid += 1
        self.conns[sid] = [sock, bytearray()]
        self.selector.register(sock, selectors.EVENT_READ, ('tcp', sid))
        self.send(struct.pack('!BIB', OPEN, sid, SERVICE_NUMBERS[name]))

    def _read(self, sid):
        sock = self.conns[sid][0]
        try:
            data = sock.recv(16384)
        except BlockingIOError:
            return
        except OSError:
            data = b''
        if data:
            self.send(struct.pack('!BI', DATA, sid) + data)
        else:
            self._drop(sid)
            self.send(struct.pack('!BI', CLOSE, sid))

    def _write(self, sid):
        sock, out = self.conns[sid]
        try:
            sent = sock.send(out)
        except BlockingIOError:
            return
        except OSError:
            self._drop(sid)
            self.send(struct.pack('!BI', CLOSE, sid))
            return
        del out[:sent]
        if not out and getattr(sock, '_closing', False):
            self._drop(sid)

    def _drop(self, sid):
        entry = self.conns.pop(sid, None)
        if entry is not None:
            try:
                self.selector.unregister(entry[0])
            except (KeyError, ValueError):
                pass
            entry[0].close()

    def _note(self, address):
        if address[0] == '127.0.0.1':
            if address not in self.known and len(self.known) >= 4 * MAX_ENDPOINTS:
                del self.known[min(self.known, key=self.known.get)]
            self.known[address] = time.monotonic()
            return True
        return False

    def _datagram(self, sock, name):
        data, address = sock.recvfrom(MAX_DATAGRAM)
        if self._note(address):
            self.send(bytes((DATAGRAM, SERVICE_NUMBERS[name])) + _ADDR.pack(socket.inet_aton(address[0]), address[1])
                      + data)

    def _relayed(self, sock, port):
        data, address = sock.recvfrom(MAX_DATAGRAM)
        if self._note(address):
            self.send(struct.pack('!BH', RELAY, port) + _ADDR.pack(socket.inet_aton(address[0]), address[1]) + data)

    def _server_message(self, message):
        if not message:
            return
        kind = message[0]
        if kind == DATA and len(message) > 5:
            sid, = struct.unpack_from('!I', message, 1)
            entry = self.conns.get(sid)
            if entry is not None:
                if len(entry[1]) + len(message) - 5 > 4 * STREAM_LIMIT:
                    self._drop(sid)
                    self.send(struct.pack('!BI', CLOSE, sid))
                else:
                    entry[1] += message[5:]
                    self._write(sid)
        elif kind == CLOSE and len(message) == 5:
            sid, = struct.unpack_from('!I', message, 1)
            entry = self.conns.get(sid)
            if entry is not None:
                if entry[1]:
                    entry[0]._closing = True
                else:
                    self._drop(sid)
        elif kind == DATAGRAM and len(message) >= 8:
            name = SERVICE_NAMES.get(message[1])
            address = self._local(message[2:8])
            if name in self.udp and address:
                self.udp[name].sendto(message[8:], address)
        elif kind == DELIVER and len(message) >= 9:
            port, = struct.unpack_from('!H', message, 1)
            address = self._local(message[3:9])
            sock = self.relays.get(port)
            if sock is not None and address:
                sock.sendto(message[9:], address)
        elif kind == PORTS:
            ports = {p for p, in struct.iter_unpack('!H', message[1:1 + 2 * MAX_ENDPOINTS])
                     if PLAYER_PORT <= p < PLAYER_PORT + MAX_ENDPOINTS}
            for port in set(self.relays) - ports:
                sock = self.relays.pop(port)
                self.selector.unregister(sock)
                sock.close()
            for port in ports - set(self.relays):
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                _exclusive(sock)
                try:
                    sock.bind((self.host, port))
                except OSError as exc:
                    log('player port taken', port, exc)
                    sock.close()
                    continue
                sock.setblocking(False)
                self.relays[port] = sock
                self.selector.register(sock, selectors.EVENT_READ, ('relay', port))

    def _local(self, packed):
        """Only the game's own sockets on this computer are ever sent to."""
        ip, port = _ADDR.unpack(packed)
        address = (socket.inet_ntoa(ip), port)
        return address if address in self.known else None

    def _close_all(self):
        for sock in [*self.listeners, *self.udp.values(), *self.relays.values(),
                     *(entry[0] for entry in self.conns.values()), self._wake_r, self._wake_w]:
            try:
                sock.close()
            except OSError:
                pass
        self.listeners.clear()
        self.udp.clear()
        self.relays.clear()
        self.conns.clear()


def _exclusive(sock, tcp=False):
    """No other program may share the port. A listening port is free again at once after a game
    (its closed connections may linger: POSIX needs SO_REUSEADDR for that, which for UDP would share)."""
    if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    elif tcp:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


def standalone(game_name):
    """A server and a front on this computer alone (tests): (server, front)."""
    front = None
    server = Server(game_name, lambda machine, message: front.deliver(message)).start()
    front = Front(lambda message: server.feed(0, message)).start()
    server.join(0)
    return server, front


# ----- Pointing games at this computer ----------------------------------------------

# Retro Pocket's games whose Nintendo WFC play works in a room: their GameSpy name, and
# the catalogue's releases the patches below were made for (addresses differ between releases).
ROOM_GAMES = {
    'nds-mario-kart-ds': ('mariokartds', ('USA, Australia (En,Fr,De,Es,It)',)),
    'wii-smash-brawl': ('smashbrosxwii', ('USA (Rev 2) (RVZ)', 'USA, Canada (Rev 2)')),
}


def room_game(game, release=None):
    """The GameSpy name of ``game`` if its Nintendo WFC play works in rooms with this release, else None."""
    entry = ROOM_GAMES.get(game.get('id')) if isinstance(game, dict) else None
    release = release if release is not None else game.get('release') if isinstance(game, dict) else None
    return entry[0] if entry and release in entry[1] else None


def release_problem(game, release=None):
    """Why this copy of a game can't use Nintendo WFC in a room, or None if it can (or the game has none)."""
    entry = ROOM_GAMES.get(game.get('id'))
    if entry is None or room_game(game, release) is not None:
        return None
    return 'Nintendo WFC play works with the ' + ' or '.join(entry[1]) + ' release'


# Mario Kart DS (USA): where its server names are, once the online code (overlay 0) is loaded.
_MKDS_USA = {
    0x021b0fe0: 'https://nas.nintendowifi.net/ac',
    0x021b13c0: 'https://nas.nintendowifi.net/ac',
    0x021b420c: 'https://nas.nintendowifi.net/ac',
    0x021b1348: 'http://conntest.nintendowifi.net/',
    0x021b2224: '%s.ms%d.gs.nintendowifi.net',
    0x021b2274: '%s.available.gs.nintendowifi.net',
    0x021b2aa8: 'gpcm.gs.nintendowifi.net',
    0x021b3578: 'gpsp.gs.nintendowifi.net',
    0x021b3c08: 'gamestats.gs.nintendowifi.net',
    0x021b3fd4: 'natneg1.gs.nintendowifi.net',
    0x021b3ff0: 'natneg2.gs.nintendowifi.net',
    0x021b4424: '%s.master.gs.nintendowifi.net',
}
DS_GAMES = {'AMCE': ('mariokartds', _MKDS_USA, (0x021870E0, 0x02186DE4))}
CHEAT_MARK = 'CAT Retro Pocket'


def ds_cheats(gamecode, host='10.64.0.1', http_port=HTTP_PORT):
    """A melonDS cheat file (.mch) pointing a DS game's online play at Retro Pocket, or None if unsupported."""
    known = DS_GAMES.get(gamecode)
    if known is None:
        return None
    _, names, (port_literal, port_code) = known
    lines = []
    for address, original in names.items():
        old = original.encode() + b'\0'
        new = (f'http://{host}/ac' if original.startswith('https://nas') else
               f'http://{host}/' if original.startswith('http://') else host).encode() + b'\0'
        new += bytes(-len(new) % 4)
        # Only once the overlay is there: if its word 4 bytes in is still the original's.
        lines.append(f'5{address + 4:07X} {struct.unpack_from("<I", old, 4)[0]:08X}')
        lines += [f'0{address + i:07X} {struct.unpack_from("<I", new, i)[0]:08X}' for i in range(0, len(new), 4)]
        lines.append('D0000000 00000000')
    # The DS's HTTP can't take a port in a URL. It loads HTTPS's port (443) from a literal: plain
    # HTTP takes the same path (an ldr instead of "movs r1, #80"), and the literal is our port.
    lines += [f'5{port_literal:07X} 000001BB', f'0{port_literal:07X} {http_port:08X}', 'D0000000 00000000',
              f'5{port_code:07X} 2150E000', f'1{port_code + 2:07X} 000049BE', 'D0000000 00000000',
              'D2000000 00000000']
    return f'{CHEAT_MARK}\n\nCODE 1 Nintendo Wi-Fi Connection\n' + '\n'.join(lines) + '\n\n'


# Super Smash Bros. Brawl (USA, revision 2): its server names, in the main program's data.
_BRAWL_USA_REV2 = {
    0x80489f20: 'gpcm.gs.nintendowifi.net',
    0x80489f3c: 'gpsp.gs.nintendowifi.net',
    0x80489f58: 'gamestats.gs.nintendowifi.net',
    0x80489f78: 'gamestats2.gs.nintendowifi.net',
    0x80489f98: '%s.available.gs.nintendowifi.net',
    0x80489fbc: '%s.natneg1.gs.nintendowifi.net',
    0x80489fdc: '%s.natneg2.gs.nintendowifi.net',
    0x80489ffc: '%s.natneg3.gs.nintendowifi.net',
    0x8048a01c: '%s.master.gs.nintendowifi.net',
    0x8048a03c: '%s.gamestats.gs.nintendowifi.net',
    0x8048a060: '%s.gamestats2.gs.nintendowifi.net',
    0x8048a084: '%s.ms%d.gs.nintendowifi.net',
    0x8048d440: 'https://naswii.nintendowifi.net/ac',
    0x8048d4c0: 'https://naswii.nintendowifi.net/pr',
    0x8048dd1c: 'http://gamestats2.gs.nintendowifi.net/',
    0x8048de54: 'https://%s/download',
    0x8048e870: '%s.available.gs.nintendowifi.net',
    0x8048edf8: 'gpcm.gs.nintendowifi.net',
    0x8048f800: 'gpsp.gs.nintendowifi.net',
    0x8048ff74: '%s.master.gs.nintendowifi.net',
    0x804909d0: 'gamestats.gs.nintendowifi.net',
    0x80490bf8: 'natneg1.gs.nintendowifi.net',
    0x80490c14: 'natneg2.gs.nintendowifi.net',
    0x80490c30: 'natneg3.gs.nintendowifi.net',
    0x80490d80: '%s.ms%d.gs.nintendowifi.net',
    0x80490fa8: 'http://%s.sake.gs.nintendowifi.net/SakeStorageServer/StorageServer.asmx',
}
# Library id -> (disc id, disc revision, server names)
WII_GAMES = {'wii-smash-brawl': ('RSBE01', 2, _BRAWL_USA_REV2)}
PATCH_MARK = '# Retro Pocket: Nintendo Wi-Fi Connection'


def _wii_replacement(original, host, port):
    if original.startswith('https://naswii'):  # The login: the Wii's HTTP takes a port in a URL
        return f'http://{host}:{port}/' + original.rsplit('/', 1)[1]
    if original == 'https://%s/download':      # The download server's address comes from the login server
        return 'http://%s/download'
    if original.startswith('http://%s.sake'):
        return f'http://{host}:{port}/SakeStorageServer/StorageServer.asmx'
    if original.startswith('http://'):
        return f'http://{host}:{port}/'
    return host


def dolphin_patches(game_id, host='127.0.0.1', http_port=HTTP_PORT):
    """(file name, text): a Dolphin game settings file whose patches point a Wii game's online play
    at Retro Pocket, or None if the game has none. The file is for the one disc revision the
    addresses are for, and each word is only written while it still holds the original."""
    known = WII_GAMES.get(game_id)
    if known is None:
        return None
    disc, revision, names = known
    lines = [PATCH_MARK, '[OnFrame]', '$Retro Pocket WFC']
    for address, original in sorted(names.items()):
        old = original.encode() + b'\0'
        new = _wii_replacement(original, host, http_port).encode() + b'\0'
        new += bytes(-len(new) % 4)
        if len(new) > len(old):
            raise ValueError(f'{original!r} has no room for its replacement')
        for i in range(0, len(new), 4):
            value, = struct.unpack_from('>I', new, i)
            was, = struct.unpack_from('>I', old, i)
            lines.append(f'0x{address + i:08X}:dword:0x{value:08X}:0x{was:08X}')
    lines += ['[OnFrame_Enabled]', '$Retro Pocket WFC']
    return f'{disc}r{revision}.ini', '\n'.join(lines) + '\n'
