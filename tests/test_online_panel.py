"""The online panel's joining (online_panel.py): every room takes its invite code."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
os.environ.setdefault('SDL_AUDIODRIVER', 'dummy')
try:
    import pygame  # noqa: F401
except ImportError:
    pygame = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if pygame is not None:
    import lobby
    import netguard
    import online_panel
    import room_crypto

GAME = {'id': 'gcn-x', 'title': 'Test Kart', 'platform': 'GCN', 'players': 4}
SAM = {'name': 'Sam', 'address': '192.168.1.9', 'port': 47630, 'game': 'Test Kart', 'members': 1, 'players': 4}


@unittest.skipIf(pygame is None, 'pygame-ce not installed')
class TestJoining(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.root = Path(folder)
        (self.root / 'online.json').write_text(json.dumps({'name': 'Me', 'address': 'old-code'}))
        app = mock.Mock(library=mock.Mock(root=folder, release=lambda game: 'USA'))
        for patch in (mock.patch.object(online_panel.pg, 'key'),
                      mock.patch.object(online_panel.threading, 'Thread'),
                      mock.patch.object(netguard.Firewall, 'refresh', lambda self: self),
                      mock.patch.object(online_panel.OnlinePanel, '_version', staticmethod(lambda: '1')),
                      mock.patch.object(lobby, 'Guest')):
            patch.start()
            self.addCleanup(patch.stop)
        self.panel = online_panel.OnlinePanel(app, GAME)
        self.key = room_crypto.new_room_key()
        self.code = lobby.invite_code('203.0.113.5', 47630, self.key)

    def test_codes_are_never_saved(self):
        self.assertEqual(self.panel.name, 'Me')
        self.assertEqual(self.panel.address, '')  # An old file's code isn't read back
        self.panel.address = self.code
        self.panel.join()
        self.assertEqual(json.loads((self.root / 'online.json').read_text()), {'name': 'Me'})

    def test_joining_by_code(self):
        self.panel.address = self.code
        self.panel.join()
        address, name, _ = lobby.Guest.call_args.args
        self.assertEqual((address, name, lobby.Guest.call_args.kwargs['key']), (('203.0.113.5', 47630), 'Me', self.key))
        self.assertEqual(self.panel.view, 'joining')

    def test_an_address_alone_wont_do(self):
        self.panel.address = '192.168.1.9:47630'
        self.panel.join()
        lobby.Guest.assert_not_called()
        self.assertIn('invite code', self.panel.message)

    def test_a_room_on_this_network_asks_for_its_code(self):
        self.panel.join_room(SAM)
        lobby.Guest.assert_not_called()
        self.assertEqual(self.panel.picked, SAM)
        self.assertEqual(self.panel.focus, 'address')
        self.assertIn("Sam's invite code", self.panel.message)
        self.panel.address = self.code  # The code's address is the router's: the room's own here is used
        self.panel.join()
        self.assertEqual(lobby.Guest.call_args.args[0], ('192.168.1.9', 47630))
        self.assertEqual(lobby.Guest.call_args.kwargs['key'], self.key)
        self.assertIsNone(self.panel.picked)

    def test_the_wrong_kind_of_text_for_a_room(self):
        self.panel.address = 'not a code'
        self.panel.join_room(SAM)
        lobby.Guest.assert_not_called()
        self.assertEqual(self.panel.picked, SAM)

    def drawn_actions(self):
        drawn = []
        self.panel.app.action.side_effect = lambda label, *a, **k: drawn.append(label)
        return drawn

    def test_hosting_waits_for_windows_setup_once(self):
        firewall = self.panel.firewall
        firewall.state, firewall.busy = 'missing', False
        with mock.patch.object(netguard.compat, 'WINDOWS', True), \
                mock.patch.object(firewall, 'setup') as setup, mock.patch.object(lobby, 'Hub') as hub:
            self.panel.host()
            self.assertEqual(self.panel.view, 'preparing')
            self.panel.update()
            setup.assert_not_called()  # The player reads what Windows is about to ask first
            self.panel.preparing -= online_panel.SETUP_PAUSE
            self.panel.update()
            setup.assert_called_once()
            hub.assert_not_called()
            firewall.asked = True       # Windows asked; whatever the answer, the room opens
            self.panel.update()
            hub.assert_called_once()
            self.assertEqual(self.panel.view, 'hosting')

    def test_joining_waits_for_windows_setup_too(self):
        """A friend who only joins sets Windows up the same way: its emulators then play without Windows
        stopping them to ask, and the setup names each online game's own emulator copy."""
        firewall = self.panel.firewall
        firewall.state, firewall.busy = 'missing', False
        kart = {'id': 'nds-kart', 'title': 'Kart', 'platform': 'NDS', 'players': 4}
        solo = {'id': 'nds-solo', 'title': 'Solo', 'platform': 'NDS', 'players': 1}
        self.panel.app.library.games = [kart, solo]
        lobby.Guest.return_value.configure_mock(closed=False, connected=False, state=None, error='', started=[])
        with mock.patch.object(netguard.compat, 'WINDOWS', True), mock.patch.object(firewall, 'setup') as setup:
            self.panel.address = self.code
            self.panel.join()
            self.assertEqual(self.panel.view, 'preparing')
            lobby.Guest.assert_not_called()
            self.panel.preparing -= online_panel.SETUP_PAUSE
            self.panel.update()
            setup.assert_called_once_with(self.root / 'saves', [kart])  # Games that play online
            firewall.asked = True
            self.panel.update()
            lobby.Guest.assert_called_once()
            self.assertEqual(lobby.Guest.call_args.kwargs['key'], self.key)
            self.assertEqual(self.panel.view, 'joining')

    def test_cancelling_the_setup_forgets_the_room(self):
        firewall = self.panel.firewall
        firewall.state, firewall.busy = 'missing', False
        with mock.patch.object(netguard.compat, 'WINDOWS', True), mock.patch.object(firewall, 'setup'):
            self.panel.address = self.code
            self.panel.join()
            self.panel.leave()  # Cancel
            firewall.asked = True
            self.panel.update()
        lobby.Guest.assert_not_called()
        self.assertEqual(self.panel.view, 'menu')

    def test_hosting_when_all_is_set(self):
        for state in ('on', 'off', None, 'none'):  # Set up, firewall off, couldn't tell, not Windows
            self.panel.firewall.state, self.panel.firewall.busy = state, False
            with mock.patch.object(lobby, 'Hub') as hub:
                self.panel.host()
            hub.assert_called_once()
            self.assertEqual(self.panel.view, 'hosting', state)
            self.panel.view = 'menu'

    def test_the_room_speaks_up_only_when_windows_said_no(self):
        hub = self.panel.hub = mock.Mock()
        hub.guard.return_value = None
        self.panel.mode = 'lockstep'
        firewall = self.panel.firewall
        drawn = self.drawn_actions()
        with mock.patch.object(netguard.compat, 'WINDOWS', True):
            for state, asked, offered in (('missing', True, True), ('missing', False, False), ('on', True, False)):
                drawn.clear()
                self.panel.app.wrapped.reset_mock()
                firewall.state, firewall.asked = state, asked
                self.panel.draw_problem(300)
                self.assertEqual('Set up' in drawn, offered, state)
                self.assertEqual(self.panel.app.wrapped.called, offered, state)

    def test_a_firewall_problem_is_shown(self):
        self.panel.firewall.message = "Windows couldn't finish setting up online play (error 1)"
        self.panel.update()
        self.assertIn('setting up', self.panel.message)
        self.assertEqual(self.panel.firewall.message, '')

    def test_a_ds_guest_picks_the_hosts_game_by_name(self):
        """The guide names the game the guest's Retro Pocket lists in melonDS (lobby.melonds_announcement)."""
        self.panel.mode = 'melonds'
        self.panel.app.wrapped.return_value = 130  # Where the next line goes
        self.panel.guest = mock.Mock(state={'host': 'Ana', 'game': 'Test Kart', 'members': []}, member=1, error='',
                                     rejoining=False)
        with mock.patch.object(online_panel, 'joins_by_itself', return_value=False):  # melonDS's own build
            self.panel.draw_joined(100)
        guide = self.panel.app.wrapped.call_args_list[-1].args[0]
        self.assertIn("pick Ana's game", guide)
        self.assertIn(b"Ana's game", lobby.melonds_announcement('Ana', 1))
        self.assertNotIn('127.0.0.1', guide)

    def test_a_guest_getting_back_into_the_room_says_so_and_stays(self):
        self.panel.app.wrapped.return_value = 130
        self.panel.view, self.panel.playing = 'joined', True
        self.panel.guest = mock.Mock(state={'host': 'Ana', 'game': 'Test Kart', 'members': []}, member=1, error='',
                                     rejoining=True, closed=False, connected=True, started=[])
        self.panel.update()
        self.assertEqual(self.panel.view, 'joined')  # Still in the room while it gets back in
        self.panel.draw_joined(100)
        self.assertIn(lobby.REJOINING, [c.args[0] for c in self.panel.app.wrapped.call_args_list])

    def test_in_a_ds_room_for_more_than_two_everyone_joins_the_hosts_wireless_play(self):
        """Only the room's host reaches every other player, so the game's own wireless play has to be theirs."""
        for ours in (False, True):
            with self.subTest(ours=ours):
                self.assertIn('you host the wireless play', online_panel.guide('melonds', False, 4, ours=ours))
                self.assertIn("join Ana's wireless play", online_panel.guide('melonds', True, 4, 'Ana', ours=ours))
                self.assertNotIn('wireless play', online_panel.guide('melonds', True, 2, 'Ana', ours=ours))
        self.assertEqual(online_panel.guide('dolphin', True, 4, ours=False), online_panel.GUIDES['dolphin'][1])
        self.assertEqual(online_panel.guide('lockstep', True, 4), '')

    def test_our_melonds_needs_no_multiplayer_menu(self):
        """Retro Pocket's build of melonDS hosts or joins by itself: the guide only asks for the game's part."""
        for guest, players in ((False, 2), (True, 2), (False, 4), (True, 4)):
            with self.subTest(guest=guest, players=players):
                ours = online_panel.guide('melonds', guest, players, 'Ana', ours=True)
                self.assertIn('by itself', ours)
                self.assertNotIn('Multiplayer >', ours)
                self.assertIn('Multiplayer >', online_panel.guide('melonds', guest, players, 'Ana', ours=False))
        with tempfile.TemporaryDirectory() as folder:  # Ours: its package says so beside the program
            program = Path(folder) / 'melonDS.exe'
            program.write_bytes(b'MZ')
            with mock.patch('ds._find_executable', return_value=program):
                self.assertFalse(online_panel.joins_by_itself('melonds'))
                (Path(folder) / online_panel.compat.OUR_BUILD).write_text('ours', encoding='utf-8')
                self.assertTrue(online_panel.joins_by_itself('melonds'))
                self.assertIn('by itself', online_panel.guide('melonds', True, 2, 'Ana'))
                other = Path(folder) / 'other' / 'Dolphin.exe'  # Another emulator's package says nothing
                with mock.patch('dolphin_backend._find_executable', return_value=other):
                    self.assertFalse(online_panel.joins_by_itself('dolphin'))
            with mock.patch('ds._find_executable', side_effect=FileNotFoundError('no melonDS')):
                self.assertFalse(online_panel.joins_by_itself('melonds'))
            azahar = Path(folder) / 'azahar' / 'azahar.exe'  # Azahar's: the same, beside its program
            azahar.parent.mkdir()
            azahar.write_bytes(b'MZ')
            with mock.patch('azahar_backend._find_executable', return_value=azahar):
                self.assertFalse(online_panel.joins_by_itself('azahar'))
                self.assertIn('Multiplayer >', online_panel.guide('azahar', True, 2, 'Ana'))
                (azahar.parent / online_panel.compat.OUR_BUILD).write_text('ours', encoding='utf-8')
                self.assertTrue(online_panel.joins_by_itself('azahar'))
                self.assertEqual(online_panel.guide('azahar', False, 3), online_panel.OUR_GUIDES['azahar'][0])
                self.assertEqual(online_panel.guide('azahar', True, 3, 'Ana'),
                                 "Azahar joins Ana's room by itself. Then use the wireless play in the game.")
            dolphin = Path(folder) / 'dolphin' / 'Dolphin.exe'  # Dolphin's: the same
            dolphin.parent.mkdir()
            dolphin.write_bytes(b'MZ')
            with mock.patch('dolphin_backend._find_executable', return_value=dolphin):
                self.assertFalse(online_panel.joins_by_itself('dolphin'))
                self.assertIn('Tools > Start NetPlay', online_panel.guide('dolphin', False, 2))
                (dolphin.parent / online_panel.compat.OUR_BUILD).write_text('ours', encoding='utf-8')
                self.assertTrue(online_panel.joins_by_itself('dolphin'))
                self.assertEqual(online_panel.guide('dolphin', False, 4), online_panel.OUR_GUIDES['dolphin'][0])
                self.assertEqual(online_panel.guide('dolphin', True, 4, 'Ana'),
                                 "Dolphin joins Ana's NetPlay by itself, and the game starts once everyone is in.")
            app = Path(folder) / 'mac' / 'melonDS.app' / 'Contents' / 'MacOS' / 'melonDS'
            app.parent.mkdir(parents=True)
            app.write_bytes(b'')
            self.assertFalse(online_panel.compat.our_build(app))
            (Path(folder) / 'mac' / online_panel.compat.OUR_BUILD).write_text('ours', encoding='utf-8')
            self.assertTrue(online_panel.compat.our_build(app))


if __name__ == '__main__':
    unittest.main()
