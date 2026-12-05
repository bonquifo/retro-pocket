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

    def test_the_firewall_rule_is_offered_only_when_missing(self):
        self.assertIsNotNone(self.panel.firewall)
        hub = self.panel.hub = mock.Mock()
        hub.guard.return_value = None
        self.panel.mode = 'dolphin'
        drawn = []
        self.panel.app.action.side_effect = lambda label, *a, **k: drawn.append(label)
        for state, offered in (('missing', True), ('on', False), ('off', False), (None, False)):
            drawn.clear()
            self.panel.firewall.state = state
            with mock.patch.object(netguard, 'LINUX', False):
                self.panel.draw_protection(300)
            self.assertEqual('Block it' in drawn, offered, state)

    def test_a_firewall_problem_is_shown(self):
        self.panel.firewall.message = 'Windows did not get permission to add the firewall rule'
        self.panel.update()
        self.assertIn('permission', self.panel.message)
        self.assertEqual(self.panel.firewall.message, '')


if __name__ == '__main__':
    unittest.main()
