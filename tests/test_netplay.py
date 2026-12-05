"""Online play: rooms (lobby.py) and the game sessions (netplay.py), on this computer."""
import socket
import struct
import sys
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lobby  # noqa: E402
import netplay  # noqa: E402

SNES = {'id': 'snes-test', 'title': 'Test Kart', 'platform': 'SNES', 'players': 2, 'release': 'USA'}
GB = {'id': 'pokemon-red', 'title': 'Red', 'platform': 'GB', 'players': 2}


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

    def __init__(self, test, game, guests=1, guest_game=None):
        self.hub = lobby.Hub('Host', game, port=0, upnp=False)
        self.hub.wanted_port = _free_port()
        self.hub.start()
        test.addCleanup(self.hub.close)
        self.guests = [lobby.Guest(('127.0.0.1', self.hub.port), f'Guest {i + 1}', guest_game or game)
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
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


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
            code = lobby.invite_code(ip, port)
            self.assertRegex(code, r'^[0-9A-Z]{5}-[0-9A-Z]{5}$')
            self.assertEqual(lobby.parse_address(code), (ip, port))
            self.assertEqual(lobby.parse_address(code.lower().replace('-', ' ')), (ip, port))

    def test_addresses(self):
        self.assertEqual(lobby.parse_address(' 192.168.1.20:47631 '), ('192.168.1.20', 47631))
        self.assertEqual(lobby.parse_address('example.org'), ('example.org', netplay.DEFAULT_PORT))
        self.assertEqual(lobby.parse_address('[2001:db8::1]:5000'), ('2001:db8::1', 5000))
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
            connection = netplay.Connection(('127.0.0.1', room.hub.port), token, slot)
            self.addCleanup(connection.close)
            self.assertTrue(wait_for(lambda: connection.closed))
            self.assertIn((netplay.ERROR,), [(kind,) for kind, _ in connection.messages])

    def test_lan_discovery(self):
        room = Room(self, SNES, guests=0)
        rooms = lobby.discover(timeout=1.0, port=room.hub.port)
        self.assertIn(('Host', 'Test Kart', room.hub.port), [(r['name'], r['game'], r['port']) for r in rooms])

    def test_a_full_room_refuses(self):
        room = Room(self, SNES, guests=lobby.MAX_MEMBERS - 1)
        late = lobby.Guest(('127.0.0.1', room.hub.port), 'Late', SNES)
        self.addCleanup(late.leave)
        self.assertTrue(wait_for(lambda: late.closed or late.error))
        self.assertIn('full', late.error)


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
        with mock.patch.dict(lobby.TUNNEL_PORTS, {'dolphin': emulator.getsockname()[1]}):
            room = Room(self, {'id': 'gcn-x', 'title': 'X', 'platform': 'GCN', 'players': 4})
            room.start()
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

    def test_no_tunnel_on_the_same_computer(self):
        settings = lobby.Guest.online_settings.__get__(mock.Mock(address=('127.0.0.1', 47630), port=47630))(
            {'mode': 'melonds', 'slot': 1})
        self.assertEqual((settings['tunnel_port'], settings['connect_address']), (7064, '127.0.0.1'))


if __name__ == '__main__':
    unittest.main()
