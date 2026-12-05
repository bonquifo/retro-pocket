"""Nintendo Wi-Fi Connection in rooms (wfc.py): the protocols, and a server with its front on this computer.

The front listens on the games' own ports (127.0.0.1 only); the tests play the
game's part with plain sockets.
"""
import http.client
import socket
import struct
import sys
import time
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wfc  # noqa: E402

HOST_IP = socket.inet_aton('10.64.0.1')  # Where Mario Kart DS sees every player


def tell_addr(ip=b'\xc0\xa8\x01\x02', port=5555, version=3):
    """A match command: 'my address is ...' (version 3, Mario Kart DS's)."""
    header = b'SBCM' + struct.pack('<IBBH4sI', version, wfc.TELL_ADDR, 8, 1234, ip, 77)
    return header + ip + struct.pack('<I', port)


class TestEncodings(unittest.TestCase):
    def test_login_server_base64(self):
        for data in (b'', b'a', b'ab', b'\xff\xfe\xfd', bytes(range(64))):
            text = wfc.dwc_b64encode(data)
            self.assertNotRegex(text, r'[+/=]')
            self.assertEqual(wfc.dwc_b64decode(text), data)

    def test_gamespy_messages(self):
        message = wfc.gamespy('login', '', challenge='abc', id=1)
        self.assertEqual(message, b'\\login\\\\challenge\\abc\\id\\1\\final\\')
        self.assertEqual(wfc.parse_gamespy(message[:-len(b'\\final\\')].decode()),
                         ('login', '', {'challenge': 'abc', 'id': '1'}))
        with self.assertRaises(ValueError):
            wfc.parse_gamespy('no backslash')

    def test_server_list_cipher_round_trip(self):
        challenge = b'\x00\x01ABCDEF'  # Binary, zeros included
        data = bytes(range(256)) * 3
        sealed = wfc.encrypt_x(b'yeJ3x8', challenge, data)
        self.assertNotEqual(sealed[20:], data)
        self.assertEqual(wfc.decrypt_x(b'yeJ3x8', challenge, sealed), data)

    def test_friend_codes_have_twelve_digits(self):
        self.assertRegex(wfc.friend_code(561196653, 'RSBE'), r'^\d{4}-\d{4}-\d{4}$')
        self.assertRegex(wfc.friend_code(561196653, 'AMCE'), r'^\d{4}-\d{4}-\d{4}$')


class TestFilters(unittest.TestCase):
    def test_brawls_search(self):
        text = ("dwc_mver = 11 and dwc_pid != 5 and maxplayers = 3 and numplayers < 3 and dwc_mtype = 0 "
                "and dwc_mresv != dwc_pid and (dwc_hoststate = 2) and (dwc_suspend = 0) and (key_ver = 'SbxDef')")
        match = {'dwc_mver': '11', 'dwc_pid': '9', 'maxplayers': '3', 'numplayers': '1', 'dwc_mtype': '0',
                 'dwc_mresv': '0', 'dwc_hoststate': '2', 'dwc_suspend': '0', 'key_ver': 'SbxDef'}
        test = wfc.Filter(text)
        self.assertTrue(test.matches(match))
        self.assertFalse(test.matches(dict(match, dwc_pid='5')))     # Its own match
        self.assertFalse(test.matches(dict(match, numplayers='3')))  # Full
        self.assertFalse(test.matches(dict(match, key_ver='Other')))

    def test_arithmetic_or_and_not(self):
        test = wfc.Filter("(rk = 'vs' or rk = 'bt') and not ev > 5000 + 2 * 10")
        self.assertTrue(test.matches({'rk': 'bt', 'ev': '100'}))
        self.assertFalse(test.matches({'rk': 'vs', 'ev': '6000'}))
        self.assertFalse(test.matches({'rk': 'xx', 'ev': '1'}))

    def test_bad_filters_are_refused(self):
        for text in ('a = ', '((a = 1)', "a = 'x' junk junk"):
            with self.assertRaises(ValueError):
                wfc.Filter(text)


class TestMatchCommands(unittest.TestCase):
    def test_tell_addr_gets_the_player_port(self):
        out = wfc.rewrite_match_command(tell_addr(), HOST_IP, 47701)
        self.assertEqual(struct.unpack_from('<H4s', out, 0x0A), (47701, HOST_IP))
        self.assertEqual(out[0x14:0x18], HOST_IP)
        self.assertEqual(struct.unpack_from('<I', out, 0x18)[0], 47701)

    def test_reservation_addresses(self):
        body = struct.pack('<I4sI', 1, b'\xc0\xa8\x00\x09', 9999)
        command = b'SBCM' + struct.pack('<IBBH4sI', 11, wfc.RESERVATION, len(body), 1, bytes(4), 5) + body
        out = wfc.rewrite_match_command(command, HOST_IP, 47702)
        self.assertEqual(out[0x18:0x1C], HOST_IP)
        self.assertEqual(struct.unpack_from('<I', out, 0x1C)[0], 47702)

    def test_malformed_commands_are_refused(self):
        good = tell_addr()
        for bad in (good[:-1], good + b'\0' * 4, good.replace(b'SBCM', b'XXXX'),
                    good[:4] + struct.pack('<I', 7) + good[8:],            # Unknown version
                    good[:9] + bytes((200,)) + good[10:]):                 # Size beyond the data
            self.assertIsNone(wfc.rewrite_match_command(bad, HOST_IP, 47700))
        count = struct.pack('<I', 1000)  # A reservation answer listing more players than fit
        command = b'SBCM' + struct.pack('<IBBH4sI', 3, wfc.RESV_OK, 12, 1, bytes(4), 5) + count + bytes(8)
        self.assertIsNone(wfc.rewrite_match_command(command, HOST_IP, 47700))


class TestPatches(unittest.TestCase):
    def test_ds_cheat_waits_for_the_online_code(self):
        text = wfc.ds_cheats('AMCE')
        self.assertTrue(text.startswith(wfc.CHEAT_MARK))
        lines = text.split('\n')[3:]
        self.assertTrue(all(len(line) == 17 for line in lines if line), lines)
        # Every string is written only while the overlay holding it is loaded.
        self.assertEqual(sum(line.startswith('5') for line in lines), len(wfc._MKDS_USA) + 2)
        self.assertIn('021870E0 0000BA40', text)  # The login server's port
        self.assertIsNone(wfc.ds_cheats('XXXX'))

    def test_wii_patches_check_what_they_replace(self):
        name, text = wfc.dolphin_patches('wii-smash-brawl')
        self.assertEqual(name, 'RSBE01r2.ini')  # Revision 2 alone
        self.assertTrue(text.startswith(wfc.PATCH_MARK))
        patches = [line for line in text.splitlines() if line.startswith('0x')]
        written = {}
        for line in patches:
            address, kind, value, was = line.split(':')
            self.assertEqual(kind, 'dword')
            written[int(address, 16)] = (int(value, 16), int(was, 16))
        for start, original in wfc._BRAWL_USA_REV2.items():
            old = original.encode()
            for offset in range(0, 4 * (len(old) // 4), 4):
                if start + offset in written:
                    self.assertEqual(written[start + offset][1], struct.unpack_from('>I', old, offset)[0])
        login = b''.join(struct.pack('>I', written[0x8048d440 + i][0]) for i in range(0, 28, 4))
        self.assertEqual(login.rstrip(b'\0'), b'http://127.0.0.1:47680/ac')
        self.assertIsNone(wfc.dolphin_patches('wii-other'))

    def test_which_releases_play(self):
        mkds = {'id': 'nds-mario-kart-ds', 'release': 'USA, Australia (En,Fr,De,Es,It)'}
        self.assertEqual(wfc.room_game(mkds), 'mariokartds')
        self.assertIsNone(wfc.room_game(dict(mkds, release='Japan')))
        self.assertIn('USA', wfc.release_problem(dict(mkds, release='Japan')))
        self.assertIsNone(wfc.release_problem(mkds))
        self.assertEqual(wfc.room_game({'id': 'wii-smash-brawl'}, 'USA (Rev 2) (RVZ)'), 'smashbrosxwii')
        self.assertIsNone(wfc.room_game({'id': 'wii-smash-brawl'}, 'USA (Rev 1)'))
        self.assertIsNone(wfc.room_game({'id': 'pokemon-platinum', 'release': 'USA'}))


# ----- A server and its front -----------------------------------------------------

def nas(fields, path='/ac'):
    """A POST to the login server, as the game makes it; its answer, decoded."""
    body = '&'.join(f'{k}={wfc.dwc_b64encode(v.encode() if isinstance(v, str) else v).replace("*", "%2A")}'
                    for k, v in fields.items())
    connection = http.client.HTTPConnection('127.0.0.1', wfc.HTTP_PORT, timeout=5)
    try:
        connection.request('POST', path, body, {'Content-Type': 'application/x-www-form-urlencoded'})
        reply = connection.getresponse().read()
    finally:
        connection.close()
    answer = {}
    for pair in reply.rstrip(b'\0').decode().split('&'):
        name, _, value = pair.partition('=')
        answer[name] = wfc.dwc_b64decode(urllib.parse.unquote(value)).decode('latin-1')
    return answer


def read_gamespy(sock):
    data = b''
    while b'\\final\\' not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError('closed')
        data += chunk
    return wfc.parse_gamespy(data[:data.index(b'\\final\\')].decode('latin-1'))


def udp():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(('127.0.0.1', 0))
    sock.settimeout(5)
    return sock


class Service(unittest.TestCase):
    def setUp(self):
        self.server, self.front = wfc.standalone('mariokartds')
        self.addCleanup(self.server.close)
        self.addCleanup(self.front.close)

    def keep(self, sock):
        self.addCleanup(sock.close)
        return sock

    def register(self, sock, key=b'\x11\x22\x33\x44', pid='123'):
        """A game announcing a match it hosts; returns its player port."""
        fields = {'localip0': '192.168.1.2', 'localport': '5555', 'natneg': '1', 'statechanged': '3',
                  'gamename': 'mariokartds', 'numplayers': '1', 'maxplayers': '4', 'dwc_pid': pid, 'dwc_mtype': '0'}
        body = b''.join(k.encode() + b'\0' + v.encode() + b'\0' for k, v in fields.items()) + b'\0'
        sock.sendto(b'\x03' + key + body, ('127.0.0.1', 27900))
        challenge, _ = sock.recvfrom(256)
        self.assertEqual(challenge[:7], b'\xfe\xfd\x01' + key)
        text = challenge[7:].rstrip(b'\0').decode()
        self.assertEqual(text[8:16], HOST_IP.hex().upper())  # Its address, as the others see it
        sock.sendto(b'\x01' + key + b'response\0', ('127.0.0.1', 27900))
        self.assertEqual(sock.recvfrom(256)[0], b'\xfe\xfd\x0a' + key)
        return int(text[16:20], 16)


class TestLogin(Service):
    def login(self):
        created = nas({'action': 'acctcreate', 'gamecd': 'AMCE', 'unitcd': '0'})
        self.assertEqual(created['returncd'], '002')
        answer = nas({'action': 'login', 'userid': created['userid'], 'gamecd': 'AMCE', 'unitcd': '0',
                      'gsbrcd': 'AMCEtest', 'ingamesn': 'Ann'.encode('utf-16-le')})
        self.assertEqual(answer['returncd'], '001')
        return answer

    def test_the_login_server(self):
        answer = self.login()
        self.assertEqual(len(answer['challenge']), 8)
        self.assertEqual(nas({'action': 'svcloc', 'svc': '9000'})['returncd'], '007')
        self.assertEqual(nas({'action': 'bogus'})['returncd'], '109')
        self.assertEqual(nas({'words': 'nice'}, path='/pr')['returncd'], '000')

    def test_presence_login_checks_the_proof(self):
        answer = self.login()
        for right in (False, True):
            sock = self.keep(socket.create_connection(('127.0.0.1', 29900), timeout=5))
            command, value, fields = read_gamespy(sock)
            self.assertEqual((command, value), ('lc', '1'))
            mine = 'c' * 32
            response = wfc.gpcm_proof(answer['challenge'], answer['token'], mine, fields['challenge'])
            sock.sendall(wfc.gamespy('login', '', challenge=mine, authtoken=answer['token'],
                                     response=response if right else '0' * 32, gamename='mariokartds', id=1))
            command, value, reply = read_gamespy(sock)
            if not right:
                self.assertEqual(command, 'error')
                continue
            self.assertEqual((command, value), ('lc', '2'))
            self.assertEqual(reply['proof'], wfc.gpcm_proof(answer['challenge'], answer['token'],
                                                            fields['challenge'], mine))
            self.assertTrue(100000000 <= int(reply['profileid']) < 1000000000)

    def test_unknown_tokens_are_refused(self):
        sock = self.keep(socket.create_connection(('127.0.0.1', 29900), timeout=5))
        read_gamespy(sock)
        sock.sendall(wfc.gamespy('login', '', challenge='x', authtoken='RPforged', response='0', id=1))
        self.assertEqual(read_gamespy(sock)[0], 'error')


class TestMatchmaking(Service):
    def test_service_check(self):
        sock = self.keep(udp())
        sock.sendto(b'\x09\0\0\0\0mariokartds\0', ('127.0.0.1', 27900))
        self.assertEqual(sock.recvfrom(64)[0], b'\xfe\xfd\x09\x00\x00\x00\x00')

    def test_list_and_message_an_open_match(self):
        host = self.keep(udp())
        port = self.register(host, pid='4242')
        self.assertTrue(wfc.PLAYER_PORT <= port < wfc.PLAYER_PORT + wfc.MAX_ENDPOINTS)
        browser = self.keep(socket.create_connection(('127.0.0.1', 28910), timeout=5))
        challenge = b'\x00ABCDEFG'
        body = (b'\x01\x03' + struct.pack('!I', 0) + b'mariokartds\0mariokartds\0' + challenge
                + b'dwc_pid != 0\0\\dwc_pid\\numplayers\0' + struct.pack('!I', 0))
        browser.sendall(struct.pack('!H', 3 + len(body)) + b'\x00' + body)
        data = b''
        while True:
            data += browser.recv(4096)
            if len(data) > 20 and wfc.decrypt_x(b'yeJ3x8', challenge, data).endswith(b'\0\xff\xff\xff\xff'):
                break
        listing = wfc.decrypt_x(b'yeJ3x8', challenge, data)
        self.assertIn(HOST_IP + struct.pack('!H', port), listing)
        self.assertIn(b'\xff4242\0', listing)
        # A message for the match's host reaches its game through QR2, until it says it arrived.
        message = b'\xfd\xfc' + b'12345678'
        browser.sendall(struct.pack('!H', 9 + len(message)) + b'\x02' + HOST_IP + struct.pack('!H', port) + message)
        packet, _ = host.recvfrom(256)
        self.assertEqual(packet[:7], b'\xfe\xfd\x06\x11\x22\x33\x44')
        self.assertEqual(packet[11:], message)
        host.sendto(b'\x07\x11\x22\x33\x44' + packet[7:11], ('127.0.0.1', 27900))

    def test_messages_only_go_to_players(self):
        browser = self.keep(socket.create_connection(('127.0.0.1', 28910), timeout=5))
        stranger = socket.inet_aton('203.0.113.9')
        message = b'\xfd\xfc' + b'12345678'
        browser.sendall(struct.pack('!H', 9 + len(message)) + b'\x02' + stranger + struct.pack('!H', 80) + message)
        time.sleep(0.3)
        self.assertEqual(self.server.matches(), [])  # Nothing anywhere, and the server lives on
        sock = self.keep(udp())
        sock.sendto(b'\x09\0\0\0\0mariokartds\0', ('127.0.0.1', 27900))
        self.assertEqual(sock.recvfrom(64)[0][:3], b'\xfe\xfd\x09')

    def test_games_reach_each_other_at_player_ports(self):
        a, b = self.keep(udp()), self.keep(udp())
        port_a = self.register(a, key=b'AAAA', pid='1')
        port_b = self.register(b, key=b'BBBB', pid='2')
        self.assertNotEqual(port_a, port_b)
        a.sendto(b'\xfe\xfe\x00hello', ('127.0.0.1', port_b))
        data, source = b.recvfrom(256)
        self.assertEqual((data, source), (b'\xfe\xfe\x00hello', ('127.0.0.1', port_a)))
        # A match command arrives with the sender's address as the others reach it.
        a.sendto(tell_addr(), ('127.0.0.1', port_b))
        data, _ = b.recvfrom(256)
        self.assertEqual(data[0x14:0x18], HOST_IP)
        self.assertEqual(struct.unpack_from('<I', data, 0x18)[0], port_a)
        b.sendto(b'reply', ('127.0.0.1', port_a))
        self.assertEqual(a.recvfrom(256), (b'reply', ('127.0.0.1', port_b)))


class TestFront(unittest.TestCase):
    def test_ports_are_taken_once(self):
        server, front = wfc.standalone('smashbrosxwii')
        self.addCleanup(server.close)
        self.addCleanup(front.close)
        second = wfc.Front(lambda message: None)
        with self.assertRaises(OSError):
            second.start()

    def test_ports_free_again_after_close(self):
        for _ in range(2):
            server, front = wfc.standalone('smashbrosxwii')
            self.assertEqual(nas({'action': 'acctcreate'})['returncd'], '002')  # The server closes these
            front.close()
            server.close()


if __name__ == '__main__':
    unittest.main()
