"""Online play: rooms (lobby.py) and the game sessions (netplay.py), on this computer."""
import http.client
import socket
import struct
import sys
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lobby  # noqa: E402
import netguard  # noqa: E402
import netplay  # noqa: E402
import room_crypto  # noqa: E402
import wfc  # noqa: E402

SNES = {'id': 'snes-test', 'title': 'Test Kart', 'platform': 'SNES', 'players': 2, 'release': 'USA'}
GB = {'id': 'pokemon-red', 'title': 'Red', 'platform': 'GB', 'players': 2}
MKDS = {'id': 'nds-mario-kart-ds', 'title': 'Mario Kart DS', 'platform': 'NDS', 'players': 8,
        'release': 'USA, Australia (En,Fr,De,Es,It)'}
BRAWL = {'id': 'wii-smash-brawl', 'title': 'Super Smash Bros. Brawl', 'platform': 'Wii', 'players': 4,
         'release': 'USA (Rev 2) (RVZ)'}


def wait_for(condition, timeout=5.0, step=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(step)
    return condition()


class FakeCore:
    """A deterministic 'emulator': its state is a checksum of every input it ran."""
    library_version = 'fake 1'

    def __init__(self):
        self.state = 0
        self.frames = 0
        self.inputs = {}

    def set_input(self, port, buttons=(), analog=None):
        self.inputs[port] = (tuple(sorted(buttons)), tuple(sorted((analog or {}).items())))

    def advance(self):
        self.state = zlib.crc32(repr(sorted(self.inputs.items())).encode(), self.state)
        self.frames += 1

    def serialize(self):
        return struct.pack('<II', self.state, self.frames)

    def unserialize(self, data):
        self.state, self.frames = struct.unpack('<II', data)


class Room:
    """A hub with a host and guests joined, started: (hub, [settings per seat])."""

    def __init__(self, test, game, guests=1, guest_game=None, **hub):
        self.hub = lobby.Hub('Host', game, port=0, upnp=False, **hub)
        self.hub.wanted_port = _free_port()
        self.hub.start()
        test.addCleanup(self.hub.close)
        self.guests = [lobby.Guest(('127.0.0.1', self.hub.port), f'Guest {i + 1}', guest_game or game,
                                   key=self.hub.key)
                       for i in range(guests)]
        for guest in self.guests:
            test.addCleanup(guest.leave)
        test.assertTrue(wait_for(lambda: len(self.hub.state()['members']) == guests + 1))

    def start(self):
        settings = [self.hub.start_game()]
        for guest in self.guests:
            assert wait_for(lambda: guest.started)
            settings.append(guest.online_settings(guest.started.popleft()))
        return settings


def _free_port():
    """A port free for TCP and UDP (Windows keeps some UDP ranges for Hyper-V and WSL)."""
    while True:
        with socket.socket() as probe, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
            try:
                udp.bind(('0.0.0.0', port))
            except OSError:
                continue
            return port


def run_lockstep(sessions, cores, frames, pads=None, timeout=20.0):
    """Drive every seat's session like the player does, until each has run ``frames``."""
    deadline = time.monotonic() + timeout
    tick = 0
    while any(s.frame < frames for s in sessions if not s.offline):
        if time.monotonic() > deadline:
            raise AssertionError(f'stuck at {[s.frame for s in sessions]}: {[s.status for s in sessions]}')
        tick += 1
        for session, core in zip(sessions, cores):
            if session.frame >= frames:
                session.poll()
                continue
            local = pads(session.slot, tick) if pads else (frozenset(), {})
            for _ in range(session.frames_due()):
                inputs = session.exchange(local)
                if inputs is None:
                    break
                for port, (pressed, analog) in inputs.items():
                    core.set_input(port, pressed, analog)
                core.advance()
                session.after_frame(core)
        time.sleep(0.0005)


def busy_pads(slot, tick):
    names = ['a', 'b', 'up', 'down', 'left', 'right', 'start']
    pressed = frozenset(name for i, name in enumerate(names) if (tick * (slot + 3) >> i) & 1)
    return pressed, {(0, 0): (tick * 977 * (slot + 1)) % 60000 - 30000}


class TestAddresses(unittest.TestCase):
    def test_invite_codes_round_trip(self):
        for ip, port in (('203.0.113.5', 47630), ('10.0.0.1', 1), ('255.255.255.255', 65535)):
            key = room_crypto.new_room_key()
            code = lobby.invite_code(ip, port, key)
            self.assertRegex(code, r'^[0-9A-Z]{5}(-[0-9A-Z]{5}){4}$')
            self.assertEqual(lobby.parse_address(code), (ip, port, key))
            self.assertEqual(lobby.parse_address(code.lower().replace('-', ' ')), (ip, port, key))
            self.assertEqual(lobby.parse_key(lobby.key_text(key)), key)
        # A code from before rooms had keys: the address alone.
        self.assertEqual(lobby.parse_address(lobby.invite_code('10.0.0.1', 5)), ('10.0.0.1', 5, None))

    def test_addresses(self):
        self.assertEqual(lobby.parse_address(' 192.168.1.20:47631 '), ('192.168.1.20', 47631, None))
        self.assertEqual(lobby.parse_address('example.org'), ('example.org', netplay.DEFAULT_PORT, None))
        self.assertEqual(lobby.parse_address('[2001:db8::1]:5000'), ('2001:db8::1', 5000, None))
        for bad in ('', 'host:port', 'host:70000', 'two words'):
            with self.assertRaises(ValueError):
                lobby.parse_address(bad)


class TestRules(unittest.TestCase):
    def test_online_modes(self):
        self.assertEqual(lobby.online_mode(SNES), 'lockstep')
        self.assertEqual(lobby.online_mode(GB), 'link')
        self.assertIsNone(lobby.online_mode(dict(SNES, players=1)))
        self.assertIsNone(lobby.online_mode({'platform': 'Switch', 'players': 4}))

    def test_who_can_join(self):
        self.assertIsNone(lobby.can_play_together(SNES, SNES))
        self.assertIn('pick it', lobby.can_play_together(SNES, dict(SNES, id='other')))
        self.assertIn('Another release (Europe)', lobby.can_play_together(SNES, dict(SNES, release='Europe')))
        gold = {'id': 'pokemon-gold', 'title': 'Gold', 'platform': 'GBC', 'players': 2}
        self.assertIsNone(lobby.can_play_together(GB, gold))
        self.assertIn('Game Boy game', lobby.can_play_together(GB, {'id': 'x', 'platform': 'GBA', 'players': 2}))
        self.assertIn("can't link", lobby.can_play_together(GB, dict(gold, id='pokemon-pinball')))
        self.assertIn('Game Boy game', lobby.can_play_together(GB, dict(gold, id='pokemon-green-jp', players=1)))

    def test_nintendo_wfc_rooms(self):
        self.assertEqual(lobby.online_modes(MKDS, MKDS['release']), ['wfc', 'melonds'])
        self.assertEqual(lobby.online_modes(BRAWL, BRAWL['release']), ['wfc', 'dolphin'])
        self.assertEqual(lobby.online_modes(BRAWL, 'USA (Rev 1)'), ['dolphin'])  # The patches fit revision 2
        self.assertEqual(lobby.online_modes(dict(MKDS, id='pokemon-platinum'), 'USA'), ['melonds'])
        self.assertIsNone(lobby.can_play_together(MKDS, MKDS, 'wfc'))
        self.assertIn('USA', lobby.can_play_together(MKDS, dict(MKDS, release='Japan'), 'wfc'))
        self.assertIn('pick it', lobby.can_play_together(MKDS, BRAWL, 'wfc'))
        with self.assertRaises(ValueError):
            lobby.Hub('Host', dict(MKDS, release='Japan'), upnp=False, mode='wfc')

    def test_names_are_cleaned(self):
        self.assertEqual(lobby.clean_name('  Ann\x00\n  Lee  '), 'Ann Lee')
        self.assertEqual(lobby.clean_name('', 'Player'), 'Player')
        self.assertEqual(len(lobby.clean_name('x' * 100)), 24)


class TestFraming(unittest.TestCase):
    def test_split_and_join(self):
        data = netplay.frame(5, b'abc') + netplay.json_frame(6, {'a': 1})
        frames = netplay.Frames()
        self.assertEqual(frames.feed(data[:4]), [])
        self.assertEqual(frames.feed(data[4:]), [(5, b'abc'), (6, b'{"a":1}')])

    def test_refuses_huge_messages(self):
        with self.assertRaises(ValueError):
            netplay.Frames(limit=100).feed(struct.pack('!IB', 1000, 1))

    def test_pads(self):
        pressed, analog = frozenset({'a', 'start', 'l2'}), {(0, 0): -32768, (1, 1): 1200}
        names, sticks = netplay.decode_pad(netplay.encode_pad(pressed, analog))
        self.assertEqual(names, pressed)
        self.assertEqual(sticks, {(0, 0): -0x7fff, (1, 1): 1200})


class TestRoom(unittest.TestCase):
    def test_join_start_and_end(self):
        room = Room(self, SNES)
        state = room.hub.state()
        self.assertEqual([m['name'] for m in state['members']], ['Host', 'Guest 1'])
        self.assertIsNone(state['members'][1]['problem'])
        host, guest = room.start()
        self.assertEqual((host['slot'], guest['slot']), (0, 1))
        self.assertEqual(host['token'], guest['token'])
        self.assertEqual(guest['address'], f'127.0.0.1:{room.hub.port}')
        self.assertEqual(guest['names'], {'0': 'Host', '1': 'Guest 1'})
        with self.assertRaises(ValueError):
            room.hub.start_game()  # One game at a time
        room.hub.end_game()
        self.assertTrue(wait_for(lambda: room.guests[0].ended))
        room.hub.close()
        self.assertTrue(wait_for(lambda: room.guests[0].closed))
        self.assertEqual(room.guests[0].error, 'The host closed the room')

    def test_n64_plays_one_way_when_the_room_mixes_processors(self):
        def options(game, processors):
            room = Room(self, game, guests=len(processors) - 1)
            with room.hub.lock:
                members = sorted(room.hub.members.values(), key=lambda m: m['id'])
                self.assertEqual({m['cpu'] for m in members}, {lobby.processor()})  # Each one says what it has
                for member, cpu in zip(members, processors):
                    member['cpu'] = cpu
            settings = room.start()
            room.hub.close()
            self.assertEqual(len({tuple(sorted((s.get('options') or {}).items())) for s in settings}), 1)
            return settings[0].get('options')
        n64 = {'id': 'n64-test', 'title': 'Test Smash', 'platform': 'N64', 'players': 4, 'release': 'USA'}
        interpreter = {'parallel-n64-cpucore': 'cached_interpreter'}
        self.assertIsNone(options(n64, ['x86_64', 'x86_64']))             # Windows and Linux: the recompiler
        self.assertIsNone(options(n64, ['arm64', 'arm64']))               # Two Apple Silicon Macs too
        self.assertEqual(options(n64, ['x86_64', 'x86_64', 'arm64']), interpreter)
        self.assertEqual(options(n64, ['arm64', '']), interpreter)        # A player that doesn't say
        self.assertIsNone(options(SNES, ['x86_64', 'arm64']))             # Snes9x plays the same on both

    def test_processor_names(self):
        for machine, expected in (('AMD64', 'x86_64'), ('x86_64', 'x86_64'), ('arm64', 'arm64'),
                                  ('aarch64', 'arm64'), ('riscv64', 'riscv64')):
            with mock.patch('platform.machine', return_value=machine):
                self.assertEqual(lobby.processor(), expected)

    def test_input_delay_follows_the_slowest_ping(self):
        def delay(game, guests, rtt):
            room = Room(self, game, guests=guests)
            with room.hub.lock:
                for member in room.hub.members.values():
                    member['rtt'] = 0 if member.get('host') else rtt
            settings = room.start()
            room.hub.close()
            self.assertEqual(len({s['delay'] for s in settings}), 1)
            return settings[0]['delay']
        four = dict(SNES, players=4)
        self.assertEqual(delay(SNES, 1, 0), 2)         # One network: as little as the game allows
        self.assertEqual(delay(SNES, 1, 0.1), 5)       # Half a 100 ms round trip is 3 frames, plus 2
        self.assertEqual(delay(four, 2, 0.1), 8)       # Guest to guest goes through the host: a whole round trip
        self.assertEqual(delay(four, 2, 1.0), 10)      # Capped: a slow link slows the game rather than lagging more

    def test_a_different_game_cannot_play(self):
        room = Room(self, SNES, guest_game=dict(SNES, id='snes-other', title='Other'))
        self.assertIn('pick it', room.hub.state()['members'][1]['problem'])
        with self.assertRaises(ValueError):
            room.hub.start_game()

    def test_games_need_the_rooms_token(self):
        room = Room(self, SNES)
        host, _ = room.start()
        for token, slot in (('wrong', 1), (host['token'], 7)):
            connection = netplay.Connection(('127.0.0.1', room.hub.port), token, slot, key=room.hub.key)
            self.addCleanup(connection.close)
            self.assertTrue(wait_for(lambda: connection.closed))
            self.assertIn((netplay.ERROR,), [(kind,) for kind, _ in connection.messages])

    def test_lan_discovery(self):
        room = Room(self, SNES, guests=0)
        rooms = lobby.discover(timeout=1.0, port=room.hub.port)
        self.assertIn(('Host', 'Test Kart', room.hub.port),
                      [(r['name'], r['game'], r['port']) for r in rooms])
        self.assertFalse(any('key' in r for r in rooms))  # The key is only ever in the invite code
        # Joining a room found on this network takes its code's key, all the same.
        guest = lobby.Guest(('127.0.0.1', room.hub.port), 'Neighbour', SNES, key=room.hub.key)
        self.addCleanup(guest.leave)
        self.assertTrue(wait_for(lambda: guest.connected))

    def test_discovery_answers_never_hold_the_key(self):
        room = Room(self, SNES, guests=0)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.settimeout(2)
            probe.sendto(lobby.DISCOVER, ('127.0.0.1', room.hub.port))
            answer, _ = probe.recvfrom(4096)
        self.assertIn(b'Test Kart', answer)
        for secret in (room.hub.key, room.hub.key.hex().encode(), room.hub.invite()[0].encode()):
            self.assertNotIn(secret, answer)

    def test_a_full_room_refuses(self):
        room = Room(self, SNES, guests=lobby.MAX_MEMBERS - 1)
        late = lobby.Guest(('127.0.0.1', room.hub.port), 'Late', SNES, key=room.hub.key)
        self.addCleanup(late.leave)
        self.assertTrue(wait_for(lambda: late.closed or late.error))
        self.assertIn('full', late.error)


class Tap:
    """A relay between a guest and the hub: keeps what crosses it, and can flip a bit of the guest's bytes."""

    def __init__(self, test, port, flip_at=None):
        self.seen = bytearray()
        self.from_hub = bytearray()
        self.flip_at = flip_at
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        test.addCleanup(self.listener.close)
        self.socks = []
        test.addCleanup(lambda: [s.close() for s in self.socks])
        threading.Thread(target=self._run, args=(port,), daemon=True).start()

    def _run(self, port):
        guest, _ = self.listener.accept()
        hub = socket.create_connection(('127.0.0.1', port))
        self.socks += [guest, hub]
        threading.Thread(target=self._pump, args=(guest, hub, True), daemon=True).start()
        self._pump(hub, guest, False)

    def _pump(self, source, target, from_guest):
        sent = 0
        try:
            while True:
                data = bytearray(source.recv(65536))
                if not data:
                    break
                if from_guest and self.flip_at is not None and sent <= self.flip_at < sent + len(data):
                    data[self.flip_at - sent] ^= 1
                sent += len(data)
                self.seen += data
                if not from_guest:
                    self.from_hub += data
                target.sendall(data)
        except OSError:
            pass
        for sock in (source, target):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class TestSecurity(unittest.TestCase):
    def test_nothing_readable_crosses_the_network(self):
        room = Room(self, SNES, guests=0)
        tap = Tap(self, room.hub.port)
        guest = lobby.Guest(('127.0.0.1', tap.port), 'Secret Name', SNES, key=room.hub.key)
        self.addCleanup(guest.leave)
        self.assertTrue(wait_for(lambda: guest.state and len(guest.state['members']) == 2))
        for text in (b'Secret Name', b'Test Kart', b'retro-pocket', b'Host'):
            self.assertNotIn(text, tap.seen)

    def test_the_wrong_key_gets_nothing(self):
        room = Room(self, SNES, guests=0)
        tap = Tap(self, room.hub.port)
        guest = lobby.Guest(('127.0.0.1', tap.port), 'Guess', SNES, key=room_crypto.new_room_key())
        self.addCleanup(guest.leave)
        self.assertTrue(wait_for(lambda: guest.closed))
        self.assertEqual(guest.error, lobby.WRONG_CODE)
        self.assertEqual(len(room.hub.state()['members']), 1)
        self.assertEqual(len(tap.from_hub), room_crypto.HUB_HELLO_SIZE)  # Its half of the handshake, nothing more

    def test_a_changed_byte_ends_the_connection(self):
        room = Room(self, SNES, guests=0)
        tap = Tap(self, room.hub.port, flip_at=room_crypto.CLIENT_HELLO_SIZE + 10)  # In the first record
        guest = lobby.Guest(('127.0.0.1', tap.port), 'Guest', SNES, key=room.hub.key)
        self.addCleanup(guest.leave)
        self.assertTrue(wait_for(lambda: guest.closed))
        self.assertEqual(len(room.hub.state()['members']), 1)

    def test_strangers_are_dropped(self):
        room = Room(self, SNES, guests=0)
        old = socket.create_connection(('127.0.0.1', room.hub.port), timeout=5)  # A client without encryption
        self.addCleanup(old.close)
        old.sendall(netplay.json_frame(netplay.HELLO, {'app': 'retro-pocket', 'protocol': 1, 'role': 'lobby',
                                                       'name': 'Old', 'game': SNES}))
        self.assertEqual(old.recv(100), b'')
        with mock.patch.object(lobby, 'HANDSHAKE_TIMEOUT', 0.2):
            quiet = socket.create_connection(('127.0.0.1', room.hub.port), timeout=8)  # Says nothing
            self.addCleanup(quiet.close)
            self.assertEqual(quiet.recv(100), b'')
        self.assertEqual(len(room.hub.state()['members']), 1)

    def test_a_hidden_room(self):
        room = Room(self, SNES, guests=0, visible=False)
        self.assertNotIn(room.hub.port, [r['port'] for r in lobby.discover(timeout=0.8, port=room.hub.port)])
        guest = lobby.Guest(('127.0.0.1', room.hub.port), 'Neighbour', SNES)  # No key: can't even try
        self.addCleanup(guest.leave)
        self.assertTrue(wait_for(lambda: guest.closed))
        self.assertIn('invite code', guest.error)
        self.assertEqual(len(room.hub.state()['members']), 1)
        code, _ = room.hub.invite()
        host, port, key = lobby.parse_address(code)
        self.assertEqual(key, room.hub.key)

    def test_only_nearby_computers_see_the_room(self):
        self.assertTrue(all(lobby._nearby(ip) for ip in ('127.0.0.1', '192.168.1.5', '10.1.2.3', '169.254.0.9')))
        self.assertFalse(any(lobby._nearby(ip) for ip in ('1.1.1.1', '8.8.8.8', 'nonsense')))

    def test_a_recorded_handshake_tells_nothing_about_the_code(self):
        """What crosses the network before the first record: the client's session id and two shares."""
        room = Room(self, SNES, guests=0)
        tap = Tap(self, room.hub.port)
        guest = lobby.Guest(('127.0.0.1', tap.port), 'Guest', SNES, key=room.hub.key)
        self.addCleanup(guest.leave)
        self.assertTrue(wait_for(lambda: guest.connected))
        self.assertEqual(bytes(tap.from_hub[:room_crypto.HUB_HELLO_SIZE])[:4], room_crypto.MAGIC)
        for secret in (room.hub.key, room.hub.key.hex().encode()):
            self.assertNotIn(secret, tap.seen)

    def test_game_connections_need_the_key(self):
        room = Room(self, SNES)
        host, _ = room.start()
        connection = netplay.Connection(('127.0.0.1', room.hub.port), host['token'], 1,
                                        key=room_crypto.new_room_key())
        self.addCleanup(connection.close)
        self.assertTrue(wait_for(lambda: connection.closed))
        self.assertEqual(list(connection.messages), [])

    def test_the_key_stays_off_the_command_line(self):
        from session import EmulatorSession
        captured = {}
        with mock.patch.object(EmulatorSession, 'start', lambda argv, log, env=None: captured.update(
                argv=argv, env=env)):
            library = mock.Mock(root=Path(self._tmp()), rom_dir=None)
            EmulatorSession.for_game(library, SNES, online={'mode': 'lockstep', 'key': 'ab' * 10, 'slot': 1})
        self.assertNotIn('ab' * 10, ' '.join(map(str, captured['argv'])))
        self.assertEqual(captured['env'][netplay.ROOM_KEY_VARIABLE], 'ab' * 10)

    def _tmp(self):
        import tempfile
        folder = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, folder, True)
        return folder


class TestNintendoWfcRoom(unittest.TestCase):
    def test_a_guests_game_goes_online_through_the_room(self):
        from test_wfc import nas, read_gamespy
        room = Room(self, MKDS, mode='wfc', local_front=False)  # The host's own game isn't played here
        self.assertEqual(room.hub.state()['players'], 4)  # Four at a time online, of Mario Kart DS's eight
        host, guest = room.start()                             # Opens the guest's front
        self.addCleanup(room.guests[0]._close_front)
        self.assertEqual((host['mode'], guest['mode']), ('wfc', 'wfc'))
        created = nas({'action': 'acctcreate', 'gamecd': 'AMCE', 'unitcd': '0'})
        self.assertEqual(created['returncd'], '002')
        answer = nas({'action': 'login', 'userid': created['userid'], 'gamecd': 'AMCE', 'unitcd': '0',
                      'gsbrcd': 'AMCEroom', 'ingamesn': 'Guest'.encode('utf-16-le')})
        sock = socket.create_connection(('127.0.0.1', 29900), timeout=5)
        self.addCleanup(sock.close)
        _, _, fields = read_gamespy(sock)
        mine = 'g' * 32
        sock.sendall(wfc.gamespy('login', '', challenge=mine, authtoken=answer['token'], id=1,
                                 response=wfc.gpcm_proof(answer['challenge'], answer['token'], mine,
                                                         fields['challenge'])))
        command, value, reply = read_gamespy(sock)
        self.assertEqual((command, value), ('lc', '2'))
        self.assertIn(int(reply['profileid']), room.hub.session['wfc'].logins)  # On the host's server
        sock.close()
        room.hub.end_game()
        self.assertTrue(wait_for(lambda: room.guests[0].front is None))
        with self.assertRaises(OSError):  # The ports are closed
            http.client.HTTPConnection('127.0.0.1', wfc.HTTP_PORT, timeout=2).request('GET', '/')


class TestLockstep(unittest.TestCase):
    def sessions(self, players=2):
        game = dict(SNES, players=players)
        settings = Room(self, game, guests=players - 1).start()
        sessions = [netplay.connect(s) for s in settings]
        for session in sessions:
            self.addCleanup(session.close)
        cores = [FakeCore() for _ in sessions]
        cores[1].state = 12345  # A guest's own game differs until the host's state arrives
        for session, core in zip(sessions, cores):
            session.start(core)
        return sessions, cores

    def test_every_seat_computes_the_same_game(self):
        sessions, cores = self.sessions(players=3)
        run_lockstep(sessions, cores, 400, busy_pads)
        self.assertEqual(len({core.serialize() for core in cores}), 1)
        self.assertTrue(all(core.frames == 401 for core in cores))  # The start's frame, then 400
        self.assertTrue(all(s.status == '' for s in sessions))

    def test_a_drifted_seat_gets_the_hosts_game(self):
        sessions, cores = self.sessions()
        run_lockstep(sessions, cores, 100, busy_pads)
        cores[1].state ^= 1  # Something went differently on the guest's computer
        with mock.patch('sys.stderr'):
            run_lockstep(sessions, cores, netplay.CHECK_EVERY + 60, busy_pads)
            run_lockstep(sessions, cores, 2 * netplay.CHECK_EVERY + 10, busy_pads)
        self.assertEqual(cores[0].serialize(), cores[1].serialize())

    def test_the_host_plays_on_when_a_guest_leaves(self):
        sessions, cores = self.sessions()
        run_lockstep(sessions, cores, 50, busy_pads)
        sessions[1].close()
        sessions[1].offline = True
        run_lockstep(sessions[:1], cores[:1], 200, busy_pads)
        self.assertIn('left', sessions[0].status)

    def test_a_guest_plays_on_when_the_host_is_gone(self):
        sessions, cores = self.sessions()
        run_lockstep(sessions, cores, 50, busy_pads)
        sessions[0].close()
        sessions[0].offline = True
        run_lockstep(sessions[1:], cores[1:], 200, busy_pads)
        self.assertIn('left', sessions[1].status)

    def test_the_host_starts_without_a_guest_that_never_loads(self):
        settings = Room(self, SNES).start()
        host = netplay.connect(settings[0])
        self.addCleanup(host.close)
        core = FakeCore()
        host.start(core)
        self.assertEqual(host.frames_due(), 0)
        with mock.patch.object(netplay, 'LOAD_TIMEOUT', 0):
            host.waiting_since = time.monotonic() - 1
            host.frames_due()
            run_lockstep([host], [core], 30)
        self.assertEqual(core.frames, 31)


class TestLinkCable(unittest.TestCase):
    def cables(self):
        settings = Room(self, GB, guest_game={'id': 'pokemon-gold', 'title': 'Gold', 'platform': 'GBC',
                                              'players': 2}).start()
        sessions = [netplay.connect(s) for s in settings]
        cables = []
        for session in sessions:
            self.addCleanup(session.close)
            cable = socket.create_connection(('127.0.0.1', session.port), timeout=5)
            self.addCleanup(cable.close)
            cables.append(cable)
        return sessions, cables

    def test_bytes_cross(self):
        sessions, (a, b) = self.cables()
        self.assertEqual(sessions[0].core_options()['gambatte_gb_link_mode'], 'Network Client')
        a.sendall(bytes((0x42, 0)))
        self.assertEqual(b.recv(2), bytes((0x42, 0)))
        b.sendall(bytes((0x99, 0x80)))
        self.assertEqual(a.recv(2), bytes((0x99, 0x80)))

    def test_a_departed_partner_reads_as_an_empty_cable(self):
        sessions, (a, b) = self.cables()
        a.sendall(bytes((0x42, 0)))  # Sent, and waiting for the answer...
        self.assertEqual(b.recv(2), bytes((0x42, 0)))
        sessions[1].close()          # ...that never comes
        self.assertEqual(a.recv(2), netplay.LinkSession.NO_PARTNER)
        a.sendall(bytes((0x10, 0)))  # Later sends are answered at once
        self.assertEqual(a.recv(2), netplay.LinkSession.NO_PARTNER)


class TestTunnel(unittest.TestCase):
    def test_a_guests_emulator_reaches_the_hosts(self):
        emulator = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # The host's emulator, echoing
        emulator.bind(('127.0.0.1', 0))
        emulator.settimeout(5)
        self.addCleanup(emulator.close)
        with mock.patch.dict(lobby.TUNNEL_PORTS, {'dolphin': emulator.getsockname()[1]}), \
                mock.patch.dict(netguard.HOST_PORTS, {'dolphin': (emulator.getsockname()[1],)}):
            room = Room(self, {'id': 'gcn-x', 'title': 'X', 'platform': 'GCN', 'players': 4})
            room.start()
            self.assertIsNotNone(room.hub.guard())  # Keeps other devices from the host's emulator
            guest = room.guests[0]
            port = guest.open_tunnel()
            client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # The guest's emulator
            client.settimeout(5)
            self.addCleanup(client.close)
            client.sendto(b'hello', ('127.0.0.1', port))
            data, source = emulator.recvfrom(100)
            self.assertEqual(data, b'hello')
            emulator.sendto(b'welcome', source)
            self.assertEqual(client.recvfrom(100)[0], b'welcome')
            guard = room.hub.guard()
            room.hub.end_game()
            self.assertIsNone(room.hub.guard())
            self.assertEqual(guard.guarded(), set())

    def test_no_tunnel_on_the_same_computer(self):
        guest = mock.Mock(address=('127.0.0.1', 47630), port=47630, key=None)
        with mock.patch.object(netguard, 'Guard') as guard, mock.patch.dict(netguard.GUEST_PORTS, {'melonds': (netguard.MELONDS_DISCOVERY,)}):  # As on macOS
            settings = lobby.Guest.online_settings.__get__(guest)({'mode': 'melonds', 'slot': 1})
        self.assertEqual((settings['tunnel_port'], settings['connect_address']), (7064, '127.0.0.1'))
        guard.assert_called_once_with((netguard.MELONDS_DISCOVERY,))  # Its melonDS hears announcements there
        self.assertIs(guest.guard, guard.return_value.start.return_value)

    def test_a_guests_guard_outlives_its_tunnel(self):
        guest = lobby.Guest(('192.0.2.7', 47630), 'Guest', SNES, key=room_crypto.new_room_key())
        self.addCleanup(guest.leave)
        with mock.patch.object(netguard, 'Guard') as guard, mock.patch.dict(netguard.GUEST_PORTS, {'melonds': (netguard.MELONDS_DISCOVERY,)}):
            guest.online_settings({'mode': 'melonds', 'slot': 1})
        self.addCleanup(guest._close_tunnel)
        self.assertIs(guest.guard, guard.return_value.start.return_value)
        guard.return_value.start.return_value.close.assert_not_called()
        guest._close_tunnel()
        guard.return_value.start.return_value.close.assert_called_once()

    def test_only_macs_guard_a_guests_emulator(self):
        """Linux's emulator gets the shim; on Windows the firewall rules cover it, and a guard's sockets
        could make Windows ask about Retro Pocket in the middle of joining."""
        self.assertEqual(bool(netguard.GUEST_PORTS), netguard.compat.MACOS)

    def test_the_guests_melonds_lists_the_hosts_game(self):
        """Join LAN game on the guest's computer shows "Ana's game" at 127.0.0.1: the tunnel to Ana's melonDS."""
        melonds = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # The guest's melonDS, on Join LAN game
        self.addCleanup(melonds.close)
        melonds.bind(('127.0.0.1', 0))
        melonds.settimeout(5)
        guest = lobby.Guest.__new__(lobby.Guest)  # Joined a room on another computer
        guest.__dict__.update(address=('192.0.2.7', 47630), port=47630, key=None, closed=False, tunnel=None,
                              guard=None, front=None, _emulator=None, _lock=threading.Lock(), sock=None,
                              state={'host': 'Ana', 'players': 2, 'members': []})
        self.addCleanup(guest._close_tunnel)
        with mock.patch.object(netguard, 'MELONDS_DISCOVERY', melonds.getsockname()[1]), \
                mock.patch.object(lobby, 'ANNOUNCE_EVERY', 0.05):
            guest.online_settings({'mode': 'melonds', 'slot': 1})
            first, source = melonds.recvfrom(256)
            second, _ = melonds.recvfrom(256)
            guest._close_tunnel()  # The game ended
            time.sleep(0.2)
            melonds.setblocking(False)
            try:
                while melonds.recvfrom(256):
                    pass
            except BlockingIOError:
                pass
            time.sleep(0.2)
            self.assertRaises(BlockingIOError, melonds.recvfrom, 256)  # Not listed once it's over
        self.assertEqual(source[0], '127.0.0.1')  # melonDS connects to whoever announced the game
        self.assertEqual(len(first), 80)  # melonDS skips anything shorter
        magic, version, tick, name, players, most, status = struct.unpack('<III64sBBBx', first)
        self.assertEqual((magic, version, name.rstrip(b'\0'), players, most, status),
                         (0x444E414C, 1, b"Ana's game", 1, 2, 0))
        self.assertGreater(struct.unpack('<III', second[:12])[2], tick)  # melonDS keeps only newer ones

    def test_a_long_name_in_melonds_list(self):
        data = lobby.melonds_announcement('Zoë' * 30, 2 ** 32 + 5, most=40)
        _, _, tick, name, players, most, _ = struct.unpack('<III64sBBBx', data)
        self.assertEqual((tick, players, most, name[63]), (5, 1, 16, 0))  # 16 players at most; ends in a zero
        self.assertTrue(name.rstrip(b'\0').decode().startswith('ZoëZoë'))  # Cut between characters


if __name__ == '__main__':
    unittest.main()
