"""Opening a room's port on the router (lobby.PortMapper): UPnP and NAT-PMP, against stand-in routers."""
import errno
import http.server
import socket
import struct
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lobby  # noqa: E402

SERVICE = 'urn:schemas-upnp-org:service:WANIPConnection:2'


def fault(code):
    return ('<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault>'
            '<detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0">'
            f'<errorCode>{code}</errorCode></UPnPError></detail></s:Fault></s:Body></s:Envelope>')


class Igd:
    """A UPnP router: ``answer(action, fields)`` gives (status, body)."""

    def __init__(self, test, answer):
        self.calls = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length'])).decode()
                action = self.headers['SOAPAction'].strip('"').split('#')[1]
                fields = {name: body.split(f'<{name}>')[1].split('<')[0]
                          for name in ('NewExternalPort', 'NewLeaseDuration', 'NewInternalPort')
                          if f'<{name}>' in body}
                outer.calls.append((action, fields))
                status, reply = answer(action, fields)
                data = reply.encode()
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        test.addCleanup(self.server.server_close)
        test.addCleanup(self.server.shutdown)

    def mapper(self):
        mapper = lobby.PortMapper()
        mapper.control = f'http://127.0.0.1:{self.server.server_address[1]}/control'
        mapper.service = SERVICE
        return mapper


def external(address):
    return 200, f'<r><NewExternalIPAddress>{address}</NewExternalIPAddress></r>'


class TestUpnp(unittest.TestCase):
    def test_a_router_that_wants_a_lease_and_has_the_port_taken(self):
        def answer(action, fields):
            if action == 'GetExternalIPAddress':
                return external('1.2.3.4')
            if action == 'DeletePortMapping':
                return 200, '<ok/>'
            if fields['NewExternalPort'] == '47630' and fields['NewLeaseDuration'] == '3600':
                return 500, fault(718)  # Another computer has that outside port
            if fields['NewLeaseDuration'] == '0':
                return 500, fault(402)  # IGD 2: a mapping has to end
            return 200, '<ok/>'
        igd = Igd(self, answer)
        mapper = igd.mapper()
        self.assertTrue(mapper.map(47630, internal_ip='192.168.1.5'))
        self.assertEqual((mapper.method, mapper.external_ip, mapper.external_port, mapper.lease),
                         ('upnp', '1.2.3.4', 47631, 3600))
        self.assertEqual(igd.calls[-2][1]['NewInternalPort'], '47630')
        self.assertTrue(mapper.renew(47630, internal_ip='192.168.1.5'))
        self.assertEqual(igd.calls[-1], ('AddPortMapping', {'NewExternalPort': '47631', 'NewLeaseDuration': '3600',
                                                            'NewInternalPort': '47630'}))
        mapper.unmap()
        self.assertEqual(igd.calls[-1][0], 'DeletePortMapping')

    def test_a_shared_internet_address_is_not_one_to_give_friends(self):
        for address in ('100.64.3.4', '192.168.0.2', '10.0.0.1'):  # Carrier-grade NAT, a router behind a router
            igd = Igd(self, lambda action, fields, address=address:
                      external(address) if action == 'GetExternalIPAddress' else (200, '<ok/>'))
            mapper = igd.mapper()
            self.assertTrue(mapper.map(47630, internal_ip='192.168.1.5'))
            self.assertIsNone(mapper.external_ip, address)

    def test_a_router_with_no_internet_address_of_its_own_says_no(self):
        # miniupnpd since 2.2 behind carrier-grade NAT or another router: every mapping fails (501), and
        # GetExternalIPAddress still gives its own outside address
        for address, shared in (('100.64.0.2', True), ('192.168.0.2', True), ('0.0.0.0', False), ('', False),
                                ('1.2.3.4', False)):
            igd = Igd(self, lambda action, fields, address=address:
                      external(address) if action == 'GetExternalIPAddress' else (500, fault(501)))
            mapper = igd.mapper()
            with mock.patch.object(lobby, 'default_gateway', return_value=None):
                self.assertFalse(mapper.map(47630, internal_ip='192.168.1.5'))
            self.assertEqual(mapper.shared, shared, address)
            self.assertIsNone(mapper.external_ip)
        mapper.shared = True
        with mock.patch.object(lobby, 'default_gateway', return_value=None):
            mapper.map(47630, internal_ip='192.168.1.5')
        self.assertFalse(mapper.shared)  # Each try finds out again
        self.assertFalse(lobby.PortMapper().behind_another())  # No router found: nothing to ask

    def test_same_ports_only(self):
        igd = Igd(self, lambda action, fields: (500, fault(724)))
        with mock.patch.object(lobby, 'default_gateway', return_value=None):
            self.assertFalse(igd.mapper().map(47630, internal_ip='192.168.1.5'))
        self.assertEqual([action for action, _ in igd.calls].count('AddPortMapping'), 1)  # No other port will do


class NatPmp:
    """A NAT-PMP router on 127.0.0.1."""

    def __init__(self, test, lifetime=7200, external_port=None):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(('127.0.0.1', 0))
        test.addCleanup(self.sock.close)
        self.port = self.sock.getsockname()[1]
        self.requests = []
        self.lifetime, self.external_port = lifetime, external_port
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                data, source = self.sock.recvfrom(64)
            except OSError:
                return
            self.requests.append(data)
            if data[1] == 0:
                self.sock.sendto(struct.pack('!BBHI4s', 0, 128, 0, 1, socket.inet_aton('1.2.3.4')), source)
            else:
                _, opcode, _, internal, suggested, lifetime = struct.unpack('!BBHHHI', data[:12])
                granted = min(lifetime, self.lifetime)
                self.sock.sendto(struct.pack('!BBHIHHI', 0, 128 + opcode, 0, 1, internal,
                                             self.external_port or suggested, granted), source)


class TestNatPmp(unittest.TestCase):
    def test_when_the_router_has_no_upnp(self):
        router = NatPmp(self, lifetime=3600, external_port=50000)
        mapper = lobby.PortMapper()
        with mock.patch.object(lobby, 'default_gateway', return_value='127.0.0.1'), \
                mock.patch.object(lobby, 'NATPMP_PORT', router.port), \
                mock.patch.object(mapper, 'find', return_value=False):
            self.assertTrue(mapper.map(47630))
            self.assertEqual((mapper.method, mapper.external_ip, mapper.external_port, mapper.lease),
                             ('natpmp', '1.2.3.4', 50000, 3600))
            self.assertTrue(mapper.renew(47630))
            self.assertEqual(struct.unpack('!HH', router.requests[-1][4:8]), (47630, 50000))  # The same port again
            mapper.unmap()
        self.assertEqual(struct.unpack('!HHI', router.requests[-1][4:12]), (47630, 0, 0))  # Removed

    def test_answers_from_elsewhere_are_ignored(self):
        router = NatPmp(self)
        with mock.patch.object(lobby, 'NATPMP_PORT', router.port), \
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            # Asked of 127.0.0.2: the answer comes from 127.0.0.1, so it isn't the router's
            self.assertIsNone(lobby._natpmp_ask(sock, '127.0.0.2', struct.pack('!BB', 0, 0), 128, 12, tries=1))


class TestMacLocalNetwork(unittest.TestCase):
    """Until a Mac lets Retro Pocket reach its home network, sending there fails with "No route to host"."""
    REFUSED = OSError(errno.EHOSTUNREACH, 'No route to host')

    def test_the_router_search_notes_the_refusal_only_on_a_mac(self):
        for on_mac in (True, False):
            with self.subTest(on_mac=on_mac):
                probe = mock.MagicMock()
                probe.sendto.side_effect = self.REFUSED
                probe.__enter__.return_value = probe
                mapper = lobby.PortMapper()
                with mock.patch.object(lobby, 'ON_MAC', on_mac), \
                        mock.patch.object(lobby, 'local_address', return_value='127.0.0.1'), \
                        mock.patch.object(lobby.socket, 'socket', return_value=probe), \
                        mock.patch.object(lobby, 'default_gateway', return_value='192.168.1.1'):
                    self.assertFalse(mapper.map(47630))
                self.assertEqual(mapper.refused, on_mac)
                probe.close.assert_called()

    def test_natpmp_passes_on_only_the_refusal(self):
        sock = mock.Mock()
        for error, on_mac in ((self.REFUSED, True), (self.REFUSED, False), (OSError(errno.ENETDOWN, 'down'), True)):
            sock.sendto.side_effect = error
            with self.subTest(error=error.errno, on_mac=on_mac), mock.patch.object(lobby, 'ON_MAC', on_mac):
                if on_mac and error is self.REFUSED:
                    with self.assertRaises(OSError):
                        lobby._natpmp_ask(sock, '192.168.1.1', b'\0\0', 128, 12, tries=1)
                else:
                    self.assertIsNone(lobby._natpmp_ask(sock, '192.168.1.1', b'\0\0', 128, 12, tries=1))


class TestGateway(unittest.TestCase):
    def test_linux_route_table(self):
        table = ('Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n'
                 'eth0\t0002A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0\n'
                 'eth0\t00000000\t0102A8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0\n')
        self.assertEqual(lobby.route_table_gateway(table), '192.168.2.1')
        self.assertIsNone(lobby.route_table_gateway(table.splitlines()[0] + '\n' + table.splitlines()[1]))

    def test_this_computer(self):
        gateway = lobby.default_gateway()
        if gateway is not None:
            self.assertTrue(lobby.ipaddress.IPv4Address(gateway).is_private)


class TestHubStatus(unittest.TestCase):
    def status(self, mapped, external_ip, shared=False):
        hub = lobby.Hub('Host', {'id': 'snes-x', 'title': 'X', 'platform': 'SNES', 'players': 2}, port=0)
        for part in (hub._wake_r, hub._wake_w, hub.selector):
            self.addCleanup(part.close)
        hub.upnp = mock.Mock(external_ip=external_ip, external_port=50000, lease=0, refused=False, shared=shared)
        hub.upnp.map.return_value = mapped
        hub.port = 47630
        hub._open_router()
        return hub

    def test_what_the_host_reads(self):
        hub = self.status(True, '1.2.3.4')
        self.assertIn('Friends anywhere', hub.upnp_status)
        code, reach = hub.invite()
        self.assertEqual(reach, 'internet')
        self.assertEqual(lobby.parse_address(code)[:2], ('1.2.3.4', 50000))  # The router's outside port
        self.assertIn("internet connection doesn't let others in", self.status(True, None).upnp_status)
        self.assertIn("router didn't let others in", self.status(False, None).upnp_status)

    def test_a_router_with_no_internet_address_of_its_own_is_not_blamed(self):
        status = self.status(False, None, shared=True).upnp_status
        self.assertIn("internet connection doesn't let others in", status)
        self.assertNotIn('UPnP', status)  # It's on: turning it on wouldn't help

    def test_a_mac_asking_about_its_network_is_waited_for(self):
        hub = self.status(False, None)
        answers = iter([False, False, True])

        def map_port(port, protocol):
            ok = next(answers)
            hub.upnp.refused = not ok
            return ok
        hub.upnp = mock.Mock(external_ip='1.2.3.4', external_port=50000, lease=0, refused=True, shared=False)
        hub.upnp.map.side_effect = map_port
        with mock.patch.object(lobby, 'ROUTER_RETRY_EVERY', 0.01):
            hub._open_router()
        self.assertEqual(hub.upnp.map.call_count, 3)
        self.assertIn('Friends anywhere', hub.upnp_status)

    def test_a_mac_that_never_allows_it_says_where_the_setting_is(self):
        hub = self.status(False, None)
        hub.upnp = mock.Mock(external_ip=None, external_port=None, lease=0, refused=True, shared=False)
        hub.upnp.map.return_value = False
        with mock.patch.object(lobby, 'ROUTER_RETRY_EVERY', 0.01), mock.patch.object(lobby, 'LOCAL_NETWORK_WAIT', 0.1):
            hub._open_router()
        self.assertGreater(hub.upnp.map.call_count, 2)
        self.assertIn('Local Network', hub.upnp_status)
        self.assertIn('Only players on your home network', hub.upnp_status)

    def test_the_port_range_matches_the_firewall_rules(self):
        import netguard
        self.assertEqual(netguard.ROOM_PORTS, (lobby.DEFAULT_PORT, lobby.DEFAULT_PORT + lobby.PORT_TRIES - 1))


if __name__ == '__main__':
    unittest.main()
