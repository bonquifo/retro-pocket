"""The rooms' handshake and records (room_crypto.py), against draft-irtf-cfrg-cpace-21's test vectors."""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import room_crypto as rc  # noqa: E402

H = bytes.fromhex


def hx(text):
    return H(''.join(text.split()))


# Appendix B.1: CPace with group X25519 and SHA-512.
CI = hx('0b415f696e69746961746f720b425f726573706f6e646572')
SID = hx('7e4b4791d6a8ef019b936c79fb7f2c57')
G = hx('d04bf6d41f6a289632a2e929fa29bebd51092512a7829fdde7d314b62f05a73f')
YA_SCALAR = hx('21b4f4bd9e64ed355c3eb676a28ebedaf6d8f17bdc365995b319097153044080')
YB_SCALAR = hx('848b0779ff415f0af4ea14df9dd1d3c29ac41d836c7808896c4eba19c51ac40a')
YA = hx('1d13c89278cdadd826f6d8d7f887701430f8380ddc17611cdd6dc989ce0c9f32')
YB = hx('248cccf6d5cdc3646f0ad593f9e6cef4e69d4945f8372e623512ecea32185623')
K = hx('5b067effbdc0b2a0e1d907b21ebb25cfedb96a852179a847c37e43ee71322c6b')
ISK = hx('6e19b875f7a561d6b3ca3dbb9ef42ac55de3e717881018204b8922b4d5e53bb2'
         'aa82c300bea7b65d2b671da71922ddf6472301b79bc270adfa8bf413285f2263')

# Appendix B.1.10: scalar_mult_vfy with low-order and non-canonical points.
LOW_ORDER_SCALAR = hx('af46e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449aff')
LOW_ORDER = [
    ('0000000000000000000000000000000000000000000000000000000000000000', '00' * 32),
    ('0100000000000000000000000000000000000000000000000000000000000000', '00' * 32),
    ('ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f', '00' * 32),
    ('e0eb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b800', '00' * 32),
    ('5f9c95bca3508c24b1d0b1559c83ef5b04445cc4581c8e86d8224eddd09f1157', '00' * 32),
    ('edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f', '00' * 32),
    ('daffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
     'd8e2c776bbacd510d09fd9278b7edcd25fc5ae9adfba3b6e040e8d3b71b21806'),
    ('eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f', '00' * 32),
    ('dbffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
     'c85c655ebe8be44ba9c0ffde69f2fe10194458d137f09bbff725ce58803cdb38'),
    ('d9ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
     'db64dafa9b8fdd136914e61461935fe92aa372cb056314e1231bc4ec12417456'),
    ('cdeb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b880',
     'e062dcd5376d58297be2618c7498f55baa07d7e03184e8aada20bca28888bf7a'),
    ('4c9c95bca3508c24b1d0b1559c83ef5b04445cc4581c8e86d8224eddd09f11d7',
     '993c6ad11c4c29da9a56f7691fd0ff8d732e49de6250b6c2e80003ff4629a175'),
]


class TestCPaceVectors(unittest.TestCase):
    def test_length_value_encoding(self):
        self.assertEqual(rc._lv_cat(b'1234', b'5', b'', b'678'), H('043132333401350003363738'))
        self.assertEqual(rc._prepend_len(bytes(200))[:2], H('c801'))  # LEB128 past one byte

    def test_generator(self):
        self.assertEqual(rc.generator(b'Password', CI, SID), G)

    def test_shares_secret_point_and_session_key(self):
        self.assertEqual(rc.x25519(YA_SCALAR, G), YA)
        self.assertEqual(rc.x25519(YB_SCALAR, G), YB)
        self.assertEqual(rc.x25519(YA_SCALAR, YB), K)
        self.assertEqual(rc.x25519(YB_SCALAR, YA), K)
        self.assertEqual(rc.session_key(SID, K, YA, b'ADa', YB, b'ADb'), ISK)

    def test_low_order_and_non_canonical_points(self):
        for point, expected in LOW_ORDER:
            with self.subTest(point=point):
                self.assertEqual(rc.x25519(LOW_ORDER_SCALAR, H(point)), H(expected))

    def test_rfc7748_x25519(self):
        scalar = hx('a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4')
        u = hx('e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c')
        self.assertEqual(rc.x25519(scalar, u), hx('c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552'))


class TestHandshake(unittest.TestCase):
    def pair(self, client_key, hub_key):
        client = rc.Handshake(client_key, initiator=True)
        hub = rc.Handshake(hub_key, initiator=False)
        self.assertIsNone(hub.hello)  # The hub's share depends on the session the client names
        self.assertEqual(len(client.hello), rc.CLIENT_HELLO_SIZE)
        to_hub = hub.finish(client.hello)
        self.assertEqual(len(hub.hello), rc.HUB_HELLO_SIZE)
        return client.finish(hub.hello), to_hub

    def test_the_same_key_makes_the_same_channel(self):
        key = rc.new_room_key()
        client, hub = self.pair(key, key)
        self.assertEqual(hub.open(client.seal(b'hello hub')), b'hello hub')
        self.assertEqual(client.open(hub.seal(b'welcome')), b'welcome')
        self.assertTrue(client.authenticated and hub.authenticated)

    def test_another_key_fails_at_the_first_record(self):
        client, hub = self.pair(rc.new_room_key(), rc.new_room_key())
        with self.assertRaises(ValueError):
            hub.open(client.seal(b'hello hub'))

    def test_every_session_differs(self):
        key = rc.new_room_key()
        first, _ = self.pair(key, key)
        second, _ = self.pair(key, key)
        self.assertNotEqual(first.seal(b'same'), second.seal(b'same'))

    def test_shares_say_nothing_without_the_scalars(self):
        """A share is a point in the prime-order group, whatever the key: no length or pattern leaks it."""
        key = rc.new_room_key()
        hellos = {rc.Handshake(key, initiator=True).hello for _ in range(4)}
        self.assertEqual(len(hellos), 4)

    def test_low_order_shares_are_refused(self):
        key = rc.new_room_key()
        hub = rc.Handshake(key, initiator=False)
        with self.assertRaisesRegex(ValueError, 'bad share'):
            hub.finish(rc.MAGIC + bytes(rc.SID_SIZE) + H(LOW_ORDER[1][0]))
        client = rc.Handshake(key, initiator=True)
        with self.assertRaisesRegex(ValueError, 'bad share'):
            client.finish(rc.MAGIC + H(LOW_ORDER[4][0]))

    def test_other_protocols_are_refused(self):
        client = rc.Handshake(rc.new_room_key(), initiator=True)
        for hello in (b'RPX1' + bytes(32), b'RPX2' + bytes(32), rc.MAGIC + bytes(31), b''):
            with self.subTest(hello=hello[:6]), self.assertRaisesRegex(ValueError, 'Retro Pocket room'):
                client.finish(hello)
        hub = rc.Handshake(rc.new_room_key(), initiator=False)
        older = rc.Handshake(rc.new_room_key(), initiator=True).hello.replace(rc.MAGIC, b'RPX2', 1)
        with self.assertRaisesRegex(ValueError, 'another version'):  # Retro Pocket 1.6 and before
            hub.finish(older)


class TestRecords(unittest.TestCase):
    """ChaCha20-Poly1305 (RFC 8439) records, numbered as TLS 1.3 numbers its own."""

    def test_rfc8439_aead_vector(self):
        """Section 2.8.2: the cipher the records use is the standard's."""
        sealed = rc.ChaCha20Poly1305(bytes(range(0x80, 0xa0))).encrypt(
            H('070000004041424344454647'),
            b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip for the future, "
            b"sunscreen would be it.", H('50515253c0c1c2c3c4c5c6c7'))
        self.assertEqual(sealed[:16], H('d31a8d34648e60db7b86afbc53ef7ec2'))
        self.assertEqual(sealed[-16:], H('1ae10b594f09e26a7e902ecbd0600691'))

    def test_a_record_is_its_length_then_the_sealed_bytes(self):
        key, nonce = bytes(range(32)), bytes(range(100, 112))
        channel = rc.Channel((key, nonce), (key, nonce))
        channel.seal(b'first')
        record = channel.seal(b'second')
        header = (6).to_bytes(4, 'big')
        number_one = bytes(11) + b'\x01'
        expected = rc.ChaCha20Poly1305(key).encrypt(bytes(a ^ b for a, b in zip(nonce, number_one)), b'second', header)
        self.assertEqual(record, header + expected)
        self.assertEqual(len(record), 4 + 6 + rc.TAG_SIZE)

    def pair(self):
        key = rc.new_room_key()
        client, hub = rc.Handshake(key, initiator=True), rc.Handshake(key, initiator=False)
        to_hub = hub.finish(client.hello)
        return client.finish(hub.hello), to_hub

    def test_a_changed_record_ends_the_connection(self):
        for where in (0, 3, 4, 7, -1):  # The length (too long, one shorter), the bytes, the tag
            client, hub = self.pair()
            record = bytearray(client.seal(b'move left'))
            record[where] ^= 1
            with self.subTest(where=where), self.assertRaises(ValueError):
                hub.open(bytes(record))

    def test_a_replayed_reordered_or_dropped_record_ends_the_connection(self):
        client, hub = self.pair()
        first, second = client.seal(b'one'), client.seal(b'two')
        self.assertEqual(hub.open(first), b'one')
        with self.assertRaises(ValueError):
            hub.open(first)  # Again
        client, hub = self.pair()
        first, second = client.seal(b'one'), client.seal(b'two')
        with self.assertRaises(ValueError):
            hub.open(second)  # Before the first, or without it

    def test_each_direction_has_its_own_keys(self):
        """What the client sent can't be played back to it as if from the hub."""
        client, hub = self.pair()
        with self.assertRaises(ValueError):
            client.open(client.seal(b'echo'))

    def test_long_messages_go_in_several_records(self):
        client, hub = self.pair()
        data = bytes(range(256)) * (rc.RECORD_MAX // 256 * 2 + 3)
        sealed = client.seal(data)
        self.assertEqual(client.sent, 3)
        received = b''.join(hub.open(sealed[i:i + 1000]) for i in range(0, len(sealed), 1000))
        self.assertEqual(received, data)


class TestWithoutTheLibrary(unittest.TestCase):
    """Running from source without setup: rooms say what to do, in plain words."""

    def setUp(self):
        patcher = mock.patch.object(rc, 'ChaCha20Poly1305', None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_handshake_says_so(self):
        self.assertFalse(rc.available())
        with self.assertRaisesRegex(RuntimeError, 'setup again'):
            rc.Handshake(rc.new_room_key(), initiator=True)

    def test_hosting_and_joining_say_so(self):
        import lobby
        game = {'id': 'snes-test', 'title': 'Test Kart', 'platform': 'SNES', 'players': 2}
        hub = lobby.Hub('Host', game, upnp=False)
        with self.assertRaisesRegex(ValueError, 'setup again'):
            hub.start()
        guest = lobby.Guest(('127.0.0.1', 9), 'Guest', game, key=rc.new_room_key())
        self.addCleanup(guest.leave)
        deadline = time.monotonic() + 5
        while not guest.closed and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(guest.error, rc.MISSING)


if __name__ == '__main__':
    unittest.main()
