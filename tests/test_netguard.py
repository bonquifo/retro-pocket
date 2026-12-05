"""Keeping the emulators' network play on this computer (netguard.py, net_shim.c)."""
import ipaddress
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from support import LINUX  # Also puts the app on the path
import compat
import netguard


def wait_for(condition, timeout=5.0, step=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(step)
    return condition()


def free_udp_port(exclude=()):
    """A UDP port nothing holds (Windows keeps some ranges for Hyper-V and WSL)."""
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(('0.0.0.0', 0))
            port = probe.getsockname()[1]
        if port not in exclude:
            return port


def emulator_socket(test, port):
    """Like the emulators' ENet host: every address, no socket options."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    test.addCleanup(sock.close)
    sock.bind(('0.0.0.0', port))
    sock.settimeout(0.5)
    return sock


def reaches(emulator, address, port):
    """Whether a datagram sent to ``address``:``port`` arrives at the emulator's socket."""
    payload = os.urandom(8)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.sendto(payload, (address, port))
    try:
        while True:
            data, _ = emulator.recvfrom(64)
            if data == payload:
                return True
    except (socket.timeout, OSError):
        return False


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.addresses = netguard.local_addresses()
        if not self.addresses:
            self.skipTest('this computer has no network address')
        self.address = self.addresses[0]


@unittest.skipUnless(compat.WINDOWS, 'Windows lets a guard and the emulator share a port in either order')
class TestWindowsGuards(GuardTest):
    def check(self, guard, emulator, port):
        self.assertEqual(guard.state(), 'guarded')
        self.assertEqual(guard.guarded(), {port})
        self.assertTrue(reaches(emulator, '127.0.0.1', port))     # The room's traffic gets through
        self.assertFalse(reaches(emulator, self.address, port))   # Another device's doesn't
        guard.close()
        self.assertEqual(guard.guarded(), set())
        self.assertTrue(reaches(emulator, self.address, port))    # It was the guard that stopped it

    def test_a_guard_started_before_the_emulator(self):
        port = free_udp_port()
        guard = netguard.Guard((port,)).start()
        self.addCleanup(guard.close)
        emulator = emulator_socket(self, port)  # Still binds, as the emulators do
        self.check(guard, emulator, port)

    def test_a_guard_started_after_the_emulator(self):
        port = free_udp_port()
        emulator = emulator_socket(self, port)
        guard = netguard.Guard((port,)).start()
        self.addCleanup(guard.close)
        self.check(guard, emulator, port)


@unittest.skipUnless(compat.MACOS, "macOS: a guard waits for the emulator's port")
class TestMacGuards(GuardTest):
    def test_guards_follow_the_emulator(self):
        port = free_udp_port()
        guard = netguard.Guard((port,))
        guard.POLL = 0.05
        guard.start()
        self.addCleanup(guard.close)
        self.assertEqual(guard.state(), 'waiting')
        emulator = emulator_socket(self, port)
        self.assertTrue(wait_for(lambda: guard.guarded() == {port}))
        self.assertEqual(guard.state(), 'guarded')
        self.assertTrue(reaches(emulator, '127.0.0.1', port))
        self.assertFalse(reaches(emulator, self.address, port))
        emulator.close()  # The emulator stops playing over the network...
        self.assertTrue(wait_for(lambda: guard.guarded() == set()))
        again = emulator_socket(self, port)  # ...and can start again
        self.assertTrue(wait_for(lambda: guard.guarded() == {port}))
        self.assertFalse(reaches(again, self.address, port))


@unittest.skipUnless(LINUX and shutil.which('cc'), 'Linux, with a C compiler')
class TestLinuxShim(unittest.TestCase):
    CHILD = '''
import json, socket, sys
ports = json.loads(sys.argv[1])
found, socks = {}, []
for name, family, address, port in (('v4', socket.AF_INET, '0.0.0.0', ports[0]),
                                    ('v6', socket.AF_INET6, '::', ports[1]),
                                    ('other', socket.AF_INET, '0.0.0.0', ports[2])):
    try:
        sock = socket.socket(family, socket.SOCK_DGRAM)
        sock.bind((address, port))
    except OSError as exc:
        found[name] = str(exc)
        continue
    socks.append(sock)
    found[name] = sock.getsockname()[0]
print(json.dumps(found), flush=True)
sys.stdin.read()
'''

    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.cache = Path(folder) / 'cache'

    def test_the_emulator_listens_on_this_computer_only(self):
        shim = netguard.linux_shim(self.cache)
        self.assertIsNotNone(shim)
        self.assertEqual(oct(shim.stat().st_mode & 0o777), oct(0o500))
        self.assertEqual(netguard.linux_shim(self.cache), shim)  # Built once
        ports = []
        for _ in range(3):
            ports.append(free_udp_port(exclude=ports))
        env = dict(os.environ, LD_PRELOAD=str(shim), **{netguard.PORTS_VARIABLE: f'{ports[0]},{ports[1]}'})
        child = subprocess.Popen([sys.executable, '-c', self.CHILD, json.dumps(ports)], env=env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.wait, 10)
        self.addCleanup(child.stdin.close)
        found = json.loads(child.stdout.readline())
        self.assertEqual(found['v4'], '127.0.0.1')
        if not found['v6'].startswith('['):  # IPv6 can be missing
            self.assertIn(found['v6'], ('::ffff:127.0.0.1', '127.0.0.1'))
        self.assertEqual(found['other'], '0.0.0.0')  # Ports not listed bind unchanged
        self.assertEqual(netguard.linux_bindings(ports[0]), {'127.0.0.1'})
        self.assertEqual(netguard.Guard((ports[0],)).state(), 'local')
        self.assertEqual(netguard.Guard((ports[2],)).state(), 'open')

    def test_nothing_bound_yet(self):
        self.assertEqual(netguard.Guard((free_udp_port(),)).state(), 'waiting')

    def test_preload(self):
        with mock.patch.dict(os.environ, {'LD_PRELOAD': '/elsewhere/other.so'}):
            self.assertTrue(netguard.preload({'mode': 'melonds'}, self.cache))
            first, other = os.environ['LD_PRELOAD'].split(' ')
            self.assertTrue(first.startswith(str(self.cache)))
            self.assertEqual(other, '/elsewhere/other.so')
            self.assertEqual(os.environ[netguard.PORTS_VARIABLE], '7064,7063')


class TestEverywhere(unittest.TestCase):
    def test_proc_tables(self):
        udp = ('  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n'
               '  12: 0100007F:0A42 00000000:0000 07 00000000:00000000 00:00000000 00000000  1000        0 1 2\n'
               '  13: 00000000:1B98 00000000:0000 07 00000000:00000000 00:00000000 00000000  1000        0 1 2\n'
               '  14: 0101A8C0:0A42 00000000:0000 07 00000000:00000000 00:00000000 00000000  1000        0 1 2\n')
        self.assertEqual(netguard.proc_addresses(udp, netguard.DOLPHIN), {'127.0.0.1', '192.168.1.1'})
        self.assertEqual(netguard.proc_addresses(udp, netguard.MELONDS), {'0.0.0.0'})
        self.assertEqual(netguard.proc_addresses(udp, 1), set())
        udp6 = ('  sl  local_address                         remote_address                        st\n'
                '   0: 0000000000000000FFFF00000100007F:6128 00000000000000000000000000000000:0000 07\n'
                '   1: 00000000000000000000000000000000:0A42 00000000000000000000000000000000:0000 07\n')
        self.assertEqual(netguard.proc_addresses(udp6, netguard.AZAHAR), {str(ipaddress.ip_address('::ffff:127.0.0.1'))})
        self.assertEqual(netguard.proc_addresses(udp6, netguard.DOLPHIN), {'::'})
        self.assertTrue(netguard._loopback('::ffff:127.0.0.1'))
        self.assertFalse(netguard._loopback('::'))

    def test_shim_folders_take_no_spaces_or_colons(self):
        with mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': '/run/user/1000'}):
            self.assertEqual(netguard._shim_folders('/home/me/My Games/.net-shim'),
                             [Path('/run/user/1000/retro-pocket')])
            self.assertEqual(netguard._shim_folders('/data/.net-shim')[0], Path('/data/.net-shim'))

    def test_only_network_rooms_preload(self):
        with mock.patch.object(netguard, 'LINUX', True), mock.patch.object(netguard, 'linux_shim') as shim, \
                mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(netguard.preload({'mode': 'lockstep'}, '/cache'))
            self.assertFalse(netguard.preload(None, '/cache'))
            shim.assert_not_called()
            self.assertNotIn('LD_PRELOAD', os.environ)
        with mock.patch.object(netguard, 'LINUX', False), mock.patch.object(netguard, 'linux_shim') as shim:
            self.assertFalse(netguard.preload({'mode': 'dolphin'}, '/cache'))
            shim.assert_not_called()

    def test_describe(self):
        guard = mock.Mock()
        firewall = mock.Mock(state='missing')
        self.assertEqual(netguard.describe('lockstep', None, None), (True, ''))
        with mock.patch.object(netguard, 'LINUX', True):
            with mock.patch.object(netguard, 'shim_available', return_value=True):
                self.assertTrue(netguard.describe('dolphin', None, None)[0])
            with mock.patch.object(netguard, 'shim_available', return_value=False):
                sealed, text = netguard.describe('dolphin', None, None)
                self.assertFalse(sealed)
                self.assertIn('C compiler', text)
            for state, sealed in (('local', True), ('waiting', True), ('open', False), ('unknown', False)):
                guard.state.return_value = state
                self.assertEqual(netguard.describe('melonds', guard, None)[0], sealed, state)
        with mock.patch.object(netguard, 'LINUX', False):
            guard.state.return_value = 'guarded'
            sealed, text = netguard.describe('azahar', guard, firewall)
            self.assertFalse(sealed)  # Broadcasts still reach it
            self.assertIn('firewall rule', text)
            self.assertFalse(netguard.describe('azahar', None, None)[0])
            firewall.state = 'on'
            self.assertTrue(netguard.describe('azahar', guard, firewall)[0])
            guard.state.return_value = 'open'
            self.assertTrue(netguard.describe('azahar', guard, firewall)[0])  # The firewall rule holds regardless
            firewall.state = 'off'
            sealed, text = netguard.describe('azahar', guard, firewall)
            self.assertFalse(sealed)
            self.assertIn("couldn't guard", text)

    def firewall(self, answer):
        result = mock.Mock(stdout=json.dumps(answer).encode())
        with mock.patch.object(compat, 'WINDOWS', True), mock.patch('subprocess.run', return_value=result):
            return netguard.firewall_state()

    def test_firewall_state(self):
        on = {'enabled': 'True', 'action': 'Block', 'ports': ['2626', '7063', '7064', '24872'],
              'active': ['Private'], 'profiles': ['Domain=True', 'Private=True', 'Public=True']}
        self.assertEqual(self.firewall(on), 'on')
        self.assertEqual(self.firewall(dict(on, ports=['2626'])), 'missing')
        self.assertEqual(self.firewall(dict(on, enabled='False')), 'missing')
        self.assertEqual(self.firewall(dict(on, enabled='', action='', ports=[])), 'missing')
        self.assertEqual(self.firewall(dict(on, profiles=['Domain=True', 'Private=False', 'Public=True'])), 'off')
        self.assertEqual(self.firewall(dict(on, active=['DomainAuthenticated'])), 'on')  # Private is off-network
        self.assertIsNone(self.firewall('nonsense'))
        with mock.patch.object(compat, 'WINDOWS', False):
            self.assertIsNone(netguard.firewall_state())

    def test_adding_the_firewall_rule(self):
        fake = mock.Mock()
        with mock.patch.dict(sys.modules, {'_win32': fake}):
            fake.run_elevated.return_value = 0
            self.assertIsNone(netguard.add_firewall_rule())
            program, parameters, _ = fake.run_elevated.call_args.args
            self.assertTrue(str(program).lower().endswith('powershell.exe'))
            self.assertIn('-EncodedCommand', parameters)
            fake.run_elevated.return_value = None  # The player said no
            self.assertIn('permission', netguard.add_firewall_rule())
            fake.run_elevated.return_value = 1
            self.assertIn('Could not', netguard.add_firewall_rule())
            fake.run_elevated.side_effect = OSError('nope')
            self.assertIn('nope', netguard.add_firewall_rule())
        for port in netguard.ALL_PORTS:
            self.assertIn(str(port), netguard._ADD_SCRIPT)
        self.assertIn('-Action Block', netguard._ADD_SCRIPT)
        self.assertIn('-Profile Any', netguard._ADD_SCRIPT)


if __name__ == '__main__':
    unittest.main()
