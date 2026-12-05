"""Encrypted, authenticated connections to a room (lobby.py, netplay.py).

A room has a key: random, 75 bits, the second part of its invite code. Every
connection to the room's hub starts with a handshake: each side sends a fresh
X25519 public key (36 bytes with a magic number), and both derive the
connection's keys from the Diffie-Hellman secret and the room key. Only someone
who knows the room key ends up with the same keys, and a recording of the
connection can't be read later, even by someone who learns the room key.

After the handshake every byte travels in records: a 4-byte big-endian length,
the bytes XORed with a SHAKE-256 key stream, and a 16-byte BLAKE2b tag over the
record's number, length and ciphertext. Each direction has its own keys and
numbers records from 0, so a record that was changed, replayed, reordered or
dropped doesn't check out, and ends the connection.

The connecting side sends the first record. The hub sends nothing encrypted
before that record checked out, so it never hands someone without the room key
a record to test guesses against.

Pure Python (hashlib only), so every build has it. The X25519 arithmetic isn't
constant-time; its keys live for one connection.
"""
import hashlib
import hmac
import secrets
import socket
import struct

MAGIC = b'RPX1'
HELLO_SIZE = len(MAGIC) + 32
TAG_SIZE = 16
RECORD_MAX = 1 << 18             # Plaintext bytes in one record
KEY_BITS = 75                    # 15 characters of an invite code
KEY_BYTES = 10

_P = 2 ** 255 - 19
_A24 = 121665
_BASE = (9).to_bytes(32, 'little')


# ----- X25519 (RFC 7748) ---------------------------------------------------------

def x25519(scalar: bytes, point: bytes) -> bytes:
    if len(scalar) != 32 or len(point) != 32:
        raise ValueError('X25519 takes 32-byte values')
    k = bytearray(scalar)
    k[0] &= 248
    k[31] = (k[31] & 127) | 64
    k = int.from_bytes(k, 'little')
    x1 = int.from_bytes(point, 'little') & ((1 << 255) - 1)
    x1 %= _P
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for t in range(254, -1, -1):
        bit = (k >> t) & 1
        swap ^= bit
        if swap:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = bit
        a = (x2 + z2) % _P
        aa = a * a % _P
        b = (x2 - z2) % _P
        bb = b * b % _P
        e = (aa - bb) % _P
        c = (x3 + z3) % _P
        d = (x3 - z3) % _P
        da = d * a % _P
        cb = c * b % _P
        x3 = (da + cb) * (da + cb) % _P
        z3 = x1 * (da - cb) * (da - cb) % _P
        x2 = aa * bb % _P
        z2 = e * (aa + _A24 * e) % _P
    if swap:
        x2, x3, z2, z3 = x3, x2, z3, z2
    return (x2 * pow(z2, _P - 2, _P) % _P).to_bytes(32, 'little')


def public_key(secret: bytes) -> bytes:
    return x25519(secret, _BASE)


# ----- Room keys -------------------------------------------------------------------

def new_room_key() -> bytes:
    return secrets.randbits(KEY_BITS).to_bytes(KEY_BYTES, 'big')


def check_room_key(key) -> bytes:
    if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_BYTES or int.from_bytes(key, 'big') >> KEY_BITS:
        raise ValueError('not a room key')
    return bytes(key)


# ----- Handshake and records -------------------------------------------------------

def _xor(data: bytes, stream: bytes) -> bytes:
    return (int.from_bytes(data, 'big') ^ int.from_bytes(stream, 'big')).to_bytes(len(data), 'big')


class Channel:
    """One connection's records: seal() what to send, open() what arrived (ValueError if it doesn't check out)."""

    def __init__(self, send_key, send_mac, receive_key, receive_mac):
        self._send_key, self._send_mac = send_key, send_mac
        self._receive_key, self._receive_mac = receive_key, receive_mac
        self.sent = 0
        self.received = 0
        self.buffer = bytearray()
        self.limit = RECORD_MAX

    @property
    def authenticated(self):
        """True once a record from the other side checked out: it knows the room key."""
        return self.received > 0

    def seal(self, data) -> bytes:
        records = []
        view = memoryview(data)
        for start in range(0, len(view), RECORD_MAX):
            chunk = bytes(view[start:start + RECORD_MAX])
            header = struct.pack('!I', len(chunk))
            number = struct.pack('!Q', self.sent)
            self.sent += 1
            cipher = _xor(chunk, hashlib.shake_256(self._send_key + number).digest(len(chunk)))
            tag = hashlib.blake2b(number + header + cipher, key=self._send_mac, digest_size=TAG_SIZE).digest()
            records.append(header + cipher + tag)
        return b''.join(records)

    def open(self, data) -> bytes:
        self.buffer += data
        plain = []
        while len(self.buffer) >= 4:
            length, = struct.unpack_from('!I', self.buffer)
            if not 0 < length <= self.limit:
                raise ValueError('a record of a wrong size')
            end = 4 + length + TAG_SIZE
            if len(self.buffer) < end:
                break
            record = bytes(self.buffer[:end])
            del self.buffer[:end]
            number = struct.pack('!Q', self.received)
            cipher, tag = record[4:4 + length], record[4 + length:]
            expected = hashlib.blake2b(number + record[:4] + cipher, key=self._receive_mac,
                                       digest_size=TAG_SIZE).digest()
            if not hmac.compare_digest(tag, expected):
                raise ValueError("a record didn't check out (not this room's key?)")
            self.received += 1
            plain.append(_xor(cipher, hashlib.shake_256(self._receive_key + number).digest(length)))
        return b''.join(plain)


class Handshake:
    """One side's half: send ``hello``, then finish() with the other side's."""

    def __init__(self, room_key: bytes, initiator: bool):
        self._psk = hashlib.blake2b(check_room_key(room_key), digest_size=32, person=b'RetroPocketRoom').digest()
        self._initiator = initiator
        self._secret = secrets.token_bytes(32)
        self.public = public_key(self._secret)
        self.hello = MAGIC + self.public

    def finish(self, hello: bytes) -> Channel:
        if len(hello) != HELLO_SIZE or hello[:len(MAGIC)] != MAGIC:
            raise ValueError('not a Retro Pocket room (or one of another version)')
        other = bytes(hello[len(MAGIC):])
        shared = x25519(self._secret, other)
        if not any(shared):
            raise ValueError('a bad key in the handshake')
        client, server = (self.public, other) if self._initiator else (other, self.public)
        seed = hashlib.blake2b(MAGIC + client + server + shared, key=self._psk, digest_size=64).digest()
        keys = {label: hashlib.blake2b(seed, digest_size=32, person=label).digest()
                for label in (b'to hub', b'to hub tag', b'from hub', b'from hub tag')}
        to_hub = keys[b'to hub'], keys[b'to hub tag']
        from_hub = keys[b'from hub'], keys[b'from hub tag']
        return Channel(*to_hub, *from_hub) if self._initiator else Channel(*from_hub, *to_hub)


class SecureSocket:
    """A connected socket's sendall() and recv() through a Channel; everything else is the socket's."""

    def __init__(self, sock, channel):
        self._sock = sock
        self.channel = channel

    def sendall(self, data):
        self._sock.sendall(self.channel.seal(data))

    def recv(self, size):
        while True:
            data = self._sock.recv(max(size, 4096))
            if not data:
                return b''
            plain = self.channel.open(data)  # ValueError if it doesn't check out
            if plain:
                return plain

    def __getattr__(self, name):
        return getattr(self._sock, name)


def connect(address, room_key, timeout=8):
    """A SecureSocket to a room's hub. OSError if it can't be reached, ValueError if it isn't one."""
    handshake = Handshake(room_key, initiator=True)
    sock = socket.create_connection(address, timeout=timeout)
    try:
        sock.sendall(handshake.hello)
        hello = b''
        while len(hello) < HELLO_SIZE:
            data = sock.recv(HELLO_SIZE - len(hello))
            if not data:
                raise ValueError('the room closed the connection (not a Retro Pocket room of this version?)')
            hello += data
        return SecureSocket(sock, handshake.finish(hello))
    except BaseException:
        sock.close()
        raise
