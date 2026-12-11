"""Encrypted, authenticated connections to a room (lobby.py, netplay.py).

A room has a key: random, 75 bits, the second part of its invite code. Every
connection to the room's hub starts with a CPace handshake (the balanced PAKE
the IETF's CFRG chose: draft-irtf-cfrg-cpace, suite CPACE-X25519-SHA512). The
connecting side sends a random session ID and its share, computed from a
generator that only the room key leads to; the hub answers with its share for
that session. Both end up with the same session key only if they used the same
room key, and nothing either side sends tells anyone anything about the key:

- someone without the code who connects to a room, or who stands in for one
  (on a shared network, say), can test one guess at the key per connection,
  and can't test any guesses afterwards with what they saw;
- a recording of a connection can't be read later, even by someone who then
  learns the room key.

After the handshake every byte travels in records: a 4-byte big-endian length,
then the bytes sealed with ChaCha20-Poly1305 (RFC 8439, the AEAD that TLS 1.3
uses too; its 16-byte tag last), with the length as the associated data. Each
direction has its own key and nonce, derived from the session key with HKDF-SHA-512
(RFC 5869). A record's nonce is that nonce XORed with the record's number (from 0),
as in TLS 1.3, so a record that was changed, replayed, reordered or dropped doesn't
check out, and ends the connection. The first record each way confirms the keys:
the hub sends nothing else until the connecting side's checked out, and that side
trusts nothing until the hub's has.

The ciphers come from the cryptography package (OpenSSL), which every build
carries: X25519 for the handshake, ChaCha20-Poly1305 and HKDF. What's left here is
CPace's own steps: hashing the room key to a point (RFC 9380's Elligator 2), and
the transcript. Those are checked against the draft's test vectors
(tests/test_room_crypto.py). The map to a point is Python arithmetic, not
constant-time; it runs once per connection, on a hash of the room key and the
session.
"""
import hashlib
import secrets
import socket
import struct

try:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
except ImportError:  # Running from source without setup: rooms say so (available())
    ChaCha20Poly1305 = None

MAGIC = b'RPX3'                  # RPX2 (up to 1.6): the same handshake, with records of our own making
SID_SIZE = 16
CLIENT_HELLO_SIZE = len(MAGIC) + SID_SIZE + 32   # The connecting side's: session ID and share
HUB_HELLO_SIZE = len(MAGIC) + 32                 # The hub's: its share
TAG_SIZE = 16
NONCE_SIZE = 12
RECORD_MAX = 1 << 18             # Plaintext bytes in one record
KEY_BITS = 75                    # 15 characters of an invite code
KEY_BYTES = 10

_P = 2 ** 255 - 19
_A = 486662
_DSI = b'CPace255'
_CI = b'Retro Pocket room'       # The channel: a room's hub and a member, of this protocol
_RECORDS = b'Retro Pocket room records '  # HKDF's info, then the direction
MISSING = "Online play needs a part of Retro Pocket that is missing. Run Retro Pocket's setup again."


def available() -> bool:
    """Whether this computer has what rooms need (the cryptography package)."""
    return ChaCha20Poly1305 is not None


# ----- X25519 (RFC 7748) ---------------------------------------------------------

def x25519(scalar: bytes, point: bytes) -> bytes:
    """X25519(scalar, point), by OpenSSL; all zeros for a low-order point, whose result OpenSSL refuses."""
    if len(scalar) != 32 or len(point) != 32:
        raise ValueError('X25519 takes 32-byte values')
    if not available():
        raise RuntimeError(MISSING)
    try:
        return X25519PrivateKey.from_private_bytes(scalar).exchange(X25519PublicKey.from_public_bytes(point))
    except ValueError:  # "Error computing shared key": the result was the neutral element
        return bytes(32)


# ----- CPace (draft-irtf-cfrg-cpace, CPACE-X25519-SHA512) -------------------------------

def _prepend_len(data: bytes) -> bytes:
    length, encoded = len(data), bytearray()
    while True:  # LEB128
        encoded.append((length & 0x7F) | (0x80 if length >= 128 else 0))
        length >>= 7
        if not length:
            return bytes(encoded) + data


def _lv_cat(*parts: bytes) -> bytes:
    return b''.join(_prepend_len(part) for part in parts)


def _elligator2(r: int) -> int:
    """RFC 9380's Elligator 2 map onto Curve25519 (Z = 2): a field element to a point's u."""
    v = -_A * pow(1 + 2 * r * r, _P - 2, _P) % _P
    e = pow((v * v * v + _A * v * v + v) % _P, (_P - 1) // 2, _P)  # 1, -1 or 0: is it on the curve?
    return (e * v - (1 - e) * _A * pow(2, _P - 2, _P)) % _P


def generator(prs: bytes, ci: bytes, sid: bytes) -> bytes:
    """G_X25519.calculate_generator: the point that the password ``prs`` makes for this session."""
    padding = max(0, 128 - 1 - len(_prepend_len(prs)) - len(_prepend_len(_DSI)))  # SHA-512's block
    digest = hashlib.sha512(_lv_cat(_DSI, prs, bytes(padding), ci, sid)).digest()[:32]
    u = int.from_bytes(digest, 'little') & ((1 << 255) - 1)
    return _elligator2(u % _P).to_bytes(32, 'little')


def session_key(sid: bytes, k: bytes, ya: bytes, ada: bytes, yb: bytes, adb: bytes) -> bytes:
    """ISK, for the initiator-responder setting (transcript_ir)."""
    return hashlib.sha512(_lv_cat(_DSI + b'_ISK', sid, k) + _lv_cat(ya, ada) + _lv_cat(yb, adb)).digest()


# ----- Room keys -------------------------------------------------------------------

def new_room_key() -> bytes:
    return secrets.randbits(KEY_BITS).to_bytes(KEY_BYTES, 'big')


def check_room_key(key) -> bytes:
    if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_BYTES or int.from_bytes(key, 'big') >> KEY_BITS:
        raise ValueError('not a room key')
    return bytes(key)


# ----- Handshake and records -------------------------------------------------------

def _direction(isk: bytes, label: bytes):
    """(key, nonce) for one direction's records, from the session key."""
    material = HKDF(algorithm=hashes.SHA512(), length=32 + NONCE_SIZE, salt=None, info=_RECORDS + label).derive(isk)
    return material[:32], material[32:]


class Channel:
    """One connection's records: seal() what to send, open() what arrived (ValueError if it doesn't check out).
    ``send`` and ``receive``: each direction's (key, nonce)."""

    def __init__(self, send, receive):
        self._sealer, self._send_nonce = ChaCha20Poly1305(send[0]), int.from_bytes(send[1], 'big')
        self._opener, self._receive_nonce = ChaCha20Poly1305(receive[0]), int.from_bytes(receive[1], 'big')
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
            nonce = (self._send_nonce ^ self.sent).to_bytes(NONCE_SIZE, 'big')
            self.sent += 1
            records.append(header + self._sealer.encrypt(nonce, chunk, header))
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
            nonce = (self._receive_nonce ^ self.received).to_bytes(NONCE_SIZE, 'big')
            try:
                plain.append(self._opener.decrypt(nonce, record[4:], record[:4]))
            except InvalidTag:
                raise ValueError("a record didn't check out (not this room's key?)") from None
            self.received += 1
        return b''.join(plain)


class Handshake:
    """One side's CPace. The connecting side (initiator) sends ``hello`` and finish()es with the
    hub's; the hub finish()es with the connecting side's, and then has its own ``hello`` to send."""

    def __init__(self, room_key: bytes, initiator: bool):
        if not available():
            raise RuntimeError(MISSING)
        self._prs = check_room_key(room_key)
        self._initiator = initiator
        self._scalar = secrets.token_bytes(32)
        self.hello = None
        if initiator:
            self._sid = secrets.token_bytes(SID_SIZE)
            self.public = x25519(self._scalar, generator(self._prs, _CI, self._sid))
            self.hello = MAGIC + self._sid + self.public

    def finish(self, hello: bytes) -> Channel:
        hello = bytes(hello)
        if hello[:len(MAGIC)] != MAGIC or len(hello) != (HUB_HELLO_SIZE if self._initiator else CLIENT_HELLO_SIZE):
            raise ValueError('not a Retro Pocket room (or one of another version)')
        if self._initiator:
            other = hello[len(MAGIC):]
            ya, yb, sid = self.public, other, self._sid
        else:
            sid, other = hello[len(MAGIC):len(MAGIC) + SID_SIZE], hello[len(MAGIC) + SID_SIZE:]
            self.public = x25519(self._scalar, generator(self._prs, _CI, sid))
            self.hello = MAGIC + self.public
            ya, yb = other, self.public
        k = x25519(self._scalar, other)
        if not any(k):  # A low-order point: the neutral element
            raise ValueError('a bad share in the handshake')
        isk = session_key(sid, k, ya, b'', yb, b'')
        to_hub, from_hub = _direction(isk, b'to hub'), _direction(isk, b'from hub')
        return Channel(to_hub, from_hub) if self._initiator else Channel(from_hub, to_hub)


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
        while len(hello) < HUB_HELLO_SIZE:
            data = sock.recv(HUB_HELLO_SIZE - len(hello))
            if not data:
                raise ValueError('the room closed the connection (not a Retro Pocket room of this version?)')
            hello += data
        return SecureSocket(sock, handshake.finish(hello))
    except BaseException:
        sock.close()
        raise
