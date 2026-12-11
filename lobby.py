"""Online rooms: host a game for friends, or join theirs, on one network or over the internet.

One player hosts: their Retro Pocket listens on one TCP port (47630, or the
next free one) and every message goes through it, so only the host's port
has to be reachable from the internet. Retro Pocket asks the host's router to
forward it (UPnP, else NAT-PMP); without that, friends outside the host's network
can't join, and the room says so in plain words. Players on
the same network find rooms by themselves (a UDP broadcast on that port).
Others join with the invite code: the host's address and port (ten letters
and digits), then the room's key (fifteen more).

Every connection to the room is encrypted and authenticated with that key
(room_crypto.py, a CPace handshake): someone without the invite code can't
join, read or change what the players send, nor test guesses at the key with
what they see. Only the code carries the key. A room is listed on its own
network (to private addresses only) unless the host hides it, and joining a
listed room still takes its code.

A guest whose connection drops (no goodbye: a line gone quiet, a router
restarting) gets back in by itself for a few minutes, with its place and
seat: the room keeps them (Hub.away) and knows the member by a secret it
gave only them (WELCOME). The game, if one runs, connects again on its own
(netplay.py).

Each player picks a game in their library first, then hosts or joins with
it. What a room can play depends on the console (MODES), and for Mario Kart
DS and Super Smash Bros. Brawl, also the games' own Nintendo Wi-Fi Connection
modes, which the host's Retro Pocket serves (wfc.py; mode 'wfc'). Otherwise:

- NES, SNES, N64: every player runs the same dump in the built-in player,
  in lockstep (netplay.py). Up to the game's number of players.
- Game Boy and Game Boy Color, Game Boy Advance: link cable play in the
  built-in player (Gambatte, gpSP), two players, any games of the family
  (Pokémon Red with Blue, Ruby with Emerald...).
- GameCube and Wii (Dolphin NetPlay), DS (melonDS local wireless, two
  players) and 3DS (Azahar multiplayer rooms): the emulators play together
  themselves. Their traffic (UDP) travels through the room's connection, so
  guests reach the host's emulator at a port on their own computer, already
  filled in. Those emulators listen on every network address, so Retro
  Pocket keeps other devices away from their ports while they play
  (netguard.py).

Wii U and Switch games have no online play here.

The host's hub runs on a thread of its own; the library's main loop reads
its state and starts the games. Nothing here trusts what arrives: names are
cleaned, sizes limited, connections must prove they know the room's key
within seconds, game connections also need the game's random token, and
tunnels only reach the host's own emulator port.
"""
from collections import deque
import errno
import ipaddress
import json
import platform
import secrets
import select
import selectors
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from xml.etree import ElementTree

from netplay import (BROADCAST, BYE, DEFAULT_PORT, ERROR, G_DATA, G_JOINED, G_LEFT, GAME_TIMEOUT, HELLO, PING, PONG,
                     PROTOCOL, REJOIN_EVERY, REJOIN_FOR, WELCOME, Frames, frame, json_frame)
import netguard
import room_crypto
import wfc

STATE, START, END, GAME_STATUS, TUNNEL, WFC = 3, 6, 7, 12, 31, 32
DISCOVER = b'RETRO-POCKET?3'
MODES = {'NES': 'lockstep', 'SNES': 'lockstep', 'N64': 'lockstep', 'GB': 'link', 'GBC': 'link',
         'GBA': 'netpacket', 'GCN': 'dolphin', 'Wii': 'dolphin', 'NDS': 'melonds', '3DS': 'azahar'}
FAMILIES = {'GB': 'Game Boy', 'GBC': 'Game Boy', 'GBA': 'Game Boy Advance', 'NDS': 'Nintendo DS',
            '3DS': 'Nintendo 3DS'}
SAME_DUMP = {'lockstep', 'dolphin'}    # Every player needs the very same dump
TWO_PLAYERS = {'link', 'netpacket'}    # A link cable joins two
# The host's emulator listens here (UDP)
TUNNEL_PORTS = {mode: ports[0] for mode, ports in netguard.HOST_PORTS.items()}
MAX_MEMBERS = 8
# ParaLLEl N64's recompiler writes different machine code for Apple Silicon (ARM) and other (x86)
# processors, and their games drift apart; its cached interpreter plays the same on both, at about half
# the speed (on Intel Macs too: their core is built from source, see install_emulators.py). A room with
# both kinds of computer plays N64 that way.
MIXED_PROCESSOR_OPTIONS = {'N64': {'parallel-n64-cpucore': 'cached_interpreter'}}
PORT_TRIES = 10  # The room's port is DEFAULT_PORT or one of the next nine (netguard.ROOM_PORTS)
GAME_FIELDS = ('id', 'title', 'platform', 'release', 'players')  # What a room learns of a member's game
LOBBY_LIMIT = 64 * 1024
PING_EVERY = 2.0
TIMEOUT = 20.0
AWAY_FOR = REJOIN_FOR + TIMEOUT + 30  # How long a member who lost the connection keeps their place
HANDSHAKE_TIMEOUT = 10.0       # To prove it knows the room's key
PENDING_PER_ADDRESS = 8        # Connections from one address still doing that (a whole room behind one router)
WFC_PLAYERS = 4                # Mario Kart DS and Brawl play four at a time online
# A Mac asks once whether Retro Pocket may reach devices on its home network (System Settings → Privacy
# & Security → Local Network). Until that's allowed, reaching one fails at once with "No route to host";
# connections coming in from the network are let through anyway.
ON_MAC = sys.platform == 'darwin'
LOCAL_NETWORK_WAIT = 30.0      # Joining, or asking the router to let friends in, keeps trying while the Mac asks
ROUTER_RETRY_EVERY = 2.0


def processor():
    """This computer's kind of processor, as a room compares them: 'arm64', 'x86_64' or what Python says."""
    machine = platform.machine().lower()
    return {'aarch64': 'arm64', 'amd64': 'x86_64', 'x64': 'x86_64'}.get(machine, machine)


def local_network_refused(error, address=None):
    """True when a Mac's Local Network setting (not answered yet, or turned off) may have stopped ``error``:
    "No route to host" on a Mac, on the way to ``address`` on a home network if given."""
    return (ON_MAC and isinstance(error, OSError) and error.errno == errno.EHOSTUNREACH
            and (address is None or _nearby(address)))


def online_mode(game):
    """How a game plays online (a MODES value), or None: its console must have a way, and the game more than one player."""
    mode = MODES.get(game.get('platform'))
    return mode if mode and int(game.get('players', 1) or 1) > 1 else None


def online_modes(game, release=None):
    """Every way a game can play online here, the usual first: its own Nintendo WFC modes ('wfc')
    where Retro Pocket serves them for this release, then its console's way (online_mode)."""
    modes = ['wfc'] if wfc.room_game(game, release) else []
    mode = online_mode(game)
    return modes + [mode] if mode else modes


def can_play_together(host_game, guest_game, mode=None):
    """None if a guest's game can join the host's room (playing ``mode``), else why not."""
    mode = mode or MODES.get(host_game.get('platform'))
    if mode is None:
        return f"{host_game.get('title', 'This game')} has no online play"
    if mode == 'wfc':
        if guest_game.get('id') != host_game.get('id'):
            return f"Needs {host_game.get('title')}: pick it in the library to join"
        if wfc.room_game(guest_game) is None:
            return wfc.release_problem(guest_game) or 'This game has no Nintendo WFC play here'
        return None
    if mode in SAME_DUMP:
        if guest_game.get('id') != host_game.get('id'):
            return f"Needs {host_game.get('title')}: pick it in the library to join"
        if host_game.get('release') and guest_game.get('release') and guest_game['release'] != host_game['release']:
            return f"Another release ({guest_game['release']}) than the host's ({host_game['release']})"
        return None
    family = FAMILIES.get(host_game.get('platform'))
    if FAMILIES.get(guest_game.get('platform')) != family or online_mode(guest_game) is None:
        return f"Needs a {family} game that links with {host_game.get('title')}"
    if link_group(guest_game) != link_group(host_game):
        return f"{guest_game.get('title', 'This game')} can't link with {host_game.get('title')}"
    return None


# Games that link with other games (trades between the versions of one
# generation; Gold, Silver and Crystal also with Red, Blue and Yellow); any
# other game links only with itself. Japanese Game Boy releases are left out:
# trading them with other languages damages saves.
LINK_GROUPS = {
    **dict.fromkeys(('pokemon-red', 'pokemon-blue', 'pokemon-yellow', 'pokemon-gold', 'pokemon-silver',
                     'pokemon-crystal'), 'pokemon-gb'),
    **dict.fromkeys(('pokemon-ruby', 'pokemon-sapphire', 'pokemon-emerald', 'pokemon-firered',
                     'pokemon-leafgreen'), 'pokemon-gba'),
    **dict.fromkeys(('pokemon-diamond', 'pokemon-pearl', 'pokemon-platinum', 'pokemon-heartgold',
                     'pokemon-soulsilver'), 'pokemon-gen4'),
    **dict.fromkeys(('pokemon-black', 'pokemon-white', 'pokemon-black-2', 'pokemon-white-2'), 'pokemon-gen5'),
    **dict.fromkeys(('3ds-x', '3ds-y', '3ds-alpha-sapphire', '3ds-omega-ruby'), 'pokemon-gen6'),
    **dict.fromkeys(('3ds-sun', '3ds-moon', '3ds-ultra-sun', '3ds-ultra-moon'), 'pokemon-gen7'),
}


def link_group(game):
    return LINK_GROUPS.get(game.get('id'), game.get('id'))


def clean_name(name, fallback='Player', limit=24):
    """Text from another computer, fit to show: printable, one line, at most ``limit`` characters."""
    text = ' '.join(''.join(c for c in str(name) if c.isprintable()).split())[:limit]
    return text or fallback


# ----- Addresses and invite codes ------------------------------------------------

_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'  # Crockford's base 32: no I, L, O or U
KEY_CHARACTERS = room_crypto.KEY_BITS // 5


def _encode(number, length):
    return ''.join(_ALPHABET[(number >> (5 * i)) & 31] for i in reversed(range(length)))


def _decode(code):
    number = 0
    for c in code:
        number = number << 5 | _ALPHABET.index(c)
    return number


def _normalize(text):
    return text.strip().upper().replace('-', '').replace(' ', '').replace('O', '0').replace('I', '1').replace('L', '1')


def key_text(key):
    """A room key as fifteen invite code characters."""
    return _encode(int.from_bytes(room_crypto.check_room_key(key), 'big'), KEY_CHARACTERS)


def parse_key(text):
    """A room key from key_text(); ValueError if it isn't one."""
    code = _normalize(str(text))
    if len(code) != KEY_CHARACTERS or not all(c in _ALPHABET for c in code):
        raise ValueError('not a room key')
    return _decode(code).to_bytes(room_crypto.KEY_BYTES, 'big')


def invite_code(ip, port=DEFAULT_PORT, key=None):
    """A room's invite code: its IPv4 address and port, then its key, in groups of five,
    such as 'K3F9Z-Q2MAB-7T0VE-1RX4P-HHM2D' (the first two groups alone without a key)."""
    number = int.from_bytes(ipaddress.IPv4Address(ip).packed + struct.pack('!H', port), 'big')
    text = _encode(number, 10) + (key_text(key) if key is not None else '')
    return '-'.join(text[i:i + 5] for i in range(0, len(text), 5))


def parse_address(text):
    """(host, port, key) from an invite code, or (host, port, None) from 'host:port', '[v6]:port',
    a bare host or an invite code from before rooms had keys; ValueError if neither."""
    text = text.strip()
    code = _normalize(text)
    if len(code) in (10, 10 + KEY_CHARACTERS) and all(c in _ALPHABET for c in code):
        packed = _decode(code[:10]).to_bytes(7, 'big')[1:]
        key = _decode(code[10:]).to_bytes(room_crypto.KEY_BYTES, 'big') if code[10:] else None
        return str(ipaddress.IPv4Address(packed[:4])), struct.unpack('!H', packed[4:])[0], key
    if text.startswith('['):
        host, _, rest = text[1:].partition(']')
        port = rest.lstrip(':') or DEFAULT_PORT
    elif text.count(':') == 1:
        host, port = text.split(':')
    else:
        host, port = text, DEFAULT_PORT
    try:
        port = int(port)
    except ValueError:
        raise ValueError("That isn't an invite code: copy the whole code the host sent") from None
    if not host or not 0 < port < 65536 or any(c.isspace() for c in host):
        raise ValueError("That isn't an invite code: copy the whole code the host sent")
    return host, port, None


def local_address():
    """This computer's address on its network (no packet is sent)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(('192.0.2.1', 9))  # TEST-NET: only picks the outgoing interface
        return probe.getsockname()[0]
    except OSError:
        return '127.0.0.1'
    finally:
        probe.close()


# ----- The router: opening the room's port to the internet ------------------------------------

_SERVICES = ('urn:schemas-upnp-org:service:WANIPConnection:2', 'urn:schemas-upnp-org:service:WANIPConnection:1',
             'urn:schemas-upnp-org:service:WANPPPConnection:1')
NATPMP_PORT = 5351
_UPNP_CONFLICT = 718            # ConflictInMappingEntry: that outside port goes to another computer
_UPNP_SAME_PORTS = 724          # SamePortValuesRequired: no other outside port will do


def _soap(url, service, action, arguments, timeout=4):
    body = ''.join(f'<{k}>{v}</{k}>' for k, v in arguments.items())
    envelope = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                f'<u:{action} xmlns:u="{service}">{body}</u:{action}></s:Body></s:Envelope>')
    request = urllib.request.Request(url, envelope.encode(), {
        'Content-Type': 'text/xml; charset="utf-8"', 'SOAPAction': f'"{service}#{action}"'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(LOBBY_LIMIT).decode('utf-8', 'replace')


def _upnp_fault(error):
    """The UPnP error code in a router's SOAP fault (an HTTP 500), or None."""
    try:
        text = error.read(LOBBY_LIMIT).decode('utf-8', 'replace')
        return int(text.split('errorCode>')[1].split('<')[0])
    except (OSError, IndexError, ValueError):
        return None


def default_gateway():
    """The router this computer reaches the internet through (an IPv4 address on its own network), or None."""
    found = None
    try:
        if sys.platform == 'win32':
            import ctypes

            class Route(ctypes.Structure):
                _fields_ = [(name, ctypes.c_uint32) for name in (
                    'dest', 'mask', 'policy', 'next_hop', 'interface', 'type', 'proto', 'age', 'next_hop_as',
                    'metric1', 'metric2', 'metric3', 'metric4', 'metric5')]
            route = Route()
            outside = struct.unpack('<I', socket.inet_aton('192.0.2.1'))[0]
            if ctypes.windll.iphlpapi.GetBestRoute(outside, 0, ctypes.byref(route)) == 0:
                found = socket.inet_ntoa(struct.pack('<I', route.next_hop))
        elif sys.platform == 'darwin':
            output = subprocess.run(['/sbin/route', '-n', 'get', 'default'], capture_output=True, text=True,
                                    timeout=5, stdin=subprocess.DEVNULL).stdout
            found = next((line.split(':', 1)[1].strip() for line in output.splitlines()
                          if line.strip().startswith('gateway:')), None)
        else:
            with open('/proc/net/route', encoding='ascii') as table:
                found = route_table_gateway(table.read())
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        return None
    try:
        return found if found and ipaddress.IPv4Address(found).is_private else None
    except ValueError:
        return None


def route_table_gateway(table):
    """The default route's gateway in Linux's /proc/net/route, or None."""
    for line in table.splitlines()[1:]:
        fields = line.split()
        if len(fields) > 3 and fields[1] == '00000000' and int(fields[3], 16) & 2:  # RTF_GATEWAY
            return socket.inet_ntoa(struct.pack('<I', int(fields[2], 16)))
    return None


class PortMapper:
    """Asks the router to forward the room's port: UPnP IGD, else NAT-PMP. Every step is best effort.

    Some routers only give a mapping for a while: the hub renews it (renew) while the room is open.
    """

    def __init__(self):
        self.control = self.service = None
        self.method = None          # 'upnp' or 'natpmp', once mapped
        self.mapped = []            # (method, outside port, this computer's port, protocol)
        self.external_ip = None     # The router's internet address, if it is one
        self.external_port = None   # The port friends connect to (the room's own unless that was taken)
        self.lease = 0              # Seconds a mapping lasts (0: until removed)
        self.refused = False        # A Mac's Local Network setting stopped the last try (local_network_refused)
        self.shared = False         # The router said no as it has no internet address of its own (behind_another)

    def find(self, timeout=2.5):
        search = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\n'
                  'ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n').encode()
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(0.5)
        locations = []
        try:
            # From the network the internet is reached through: with several (WSL, VPNs, a second
            # adapter), the system may send the search out another one, where no router answers.
            here = local_address()
            if here != '127.0.0.1':
                probe.bind((here, 0))
                probe.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(here))
            probe.sendto(search, ('239.255.255.250', 1900))
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and not locations:
                try:
                    data, _ = probe.recvfrom(4096)
                except socket.timeout:
                    continue
                for line in data.decode('latin-1').split('\r\n'):
                    if line.lower().startswith('location:'):
                        locations.append(line.split(':', 1)[1].strip())
        except OSError as exc:
            self.refused = self.refused or local_network_refused(exc)
            return False
        finally:
            probe.close()
        for location in locations:
            if not location.startswith('http://'):
                continue
            try:
                with urllib.request.urlopen(location, timeout=3) as response:
                    tree = ElementTree.fromstring(response.read(1 << 20))
            except (OSError, ElementTree.ParseError, ValueError):
                continue
            for node in tree.iter():
                if node.tag.endswith('serviceType') and node.text in _SERVICES:
                    parent = next(p for p in tree.iter() if node in list(p))
                    control = next((c.text for c in parent if c.tag.endswith('controlURL')), None)
                    if control:
                        self.control = urllib.parse.urljoin(location, control)
                        self.service = node.text
                        return True
        return False

    def map(self, port, protocol='TCP', internal_ip=None):
        """Forward ``port`` on this computer from the router's internet side. True if the router agreed."""
        self.refused = self.shared = False
        if self._upnp(port, protocol, internal_ip or local_address()):
            self.method = 'upnp'
        elif self._natpmp(port, protocol):
            self.method = 'natpmp'
        else:
            self.shared = self.behind_another()
            return False
        if self.external_ip:
            try:
                if not ipaddress.ip_address(self.external_ip).is_global:
                    self.external_ip = None  # The router is behind another one, or the provider shares an address
            except ValueError:
                self.external_ip = None
        return True

    def renew(self, port, protocol='TCP', internal_ip=None):
        """Ask again for a mapping that only lasts a while. True if the router still agrees."""
        if self.method == 'upnp':
            try:
                self._add(self.external_port, port, protocol, internal_ip or local_address(), self.lease)
                return True
            except OSError:
                return False
        if self.method == 'natpmp':
            return self._natpmp(port, protocol)
        return False

    def behind_another(self):
        """Whether the UPnP router has no internet address of its own: it's behind another router, or the
        provider shares one address among many homes (carrier-grade NAT). Routers since miniupnpd 2.2 turn
        every mapping down then, as no one outside could use it, yet still say which address they have."""
        if self.control is None:
            return False
        try:
            answer = _soap(self.control, self.service, 'GetExternalIPAddress', {})
            address = ipaddress.ip_address(answer.split('NewExternalIPAddress>')[1].split('<')[0].strip())
        except (OSError, IndexError, ValueError):
            return False
        return not (address.is_global or address.is_unspecified)

    # UPnP IGD
    def _add(self, external, port, protocol, internal, lease):
        _soap(self.control, self.service, 'AddPortMapping', {
            'NewRemoteHost': '', 'NewExternalPort': external, 'NewProtocol': protocol, 'NewInternalPort': port,
            'NewInternalClient': internal, 'NewEnabled': 1, 'NewPortMappingDescription': 'Retro Pocket',
            'NewLeaseDuration': lease})

    def _upnp(self, port, protocol, internal):
        if self.control is None and not self.find():
            return False
        for external in range(port, port + 10):
            for lease in (0, 3600):  # IGD 2 routers may refuse a mapping that never ends, older ones one that does
                try:
                    self._add(external, port, protocol, internal, lease)
                except urllib.error.HTTPError as error:
                    fault = _upnp_fault(error)
                    if fault == _UPNP_SAME_PORTS:
                        return False
                    if fault == _UPNP_CONFLICT:
                        break  # Try the next outside port
                    continue
                except OSError:
                    return False
                self.mapped.append(('upnp', external, port, protocol))
                self.external_port, self.lease = external, lease
                try:
                    answer = _soap(self.control, self.service, 'GetExternalIPAddress', {})
                    self.external_ip = answer.split('NewExternalIPAddress>')[1].split('<')[0].strip() or None
                except (OSError, IndexError):
                    self.external_ip = None
                return True
        return False

    # NAT-PMP (RFC 6886): Apple's routers and many others; PCP routers answer it too
    def _natpmp(self, port, protocol, lifetime=7200):
        gateway = default_gateway()
        if gateway is None:
            return False
        opcode = 2 if protocol == 'TCP' else 1
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                address = _natpmp_ask(sock, gateway, struct.pack('!BB', 0, 0), 128, 12)
                if address is None:
                    return False
                answer = _natpmp_ask(sock, gateway, struct.pack('!BBHHHI', 0, opcode, 0, port,
                                                                self.external_port or port, lifetime),
                                     128 + opcode, 16)
        except OSError as exc:  # The Mac's Local Network setting (the one error _natpmp_ask passes on)
            self.refused = self.refused or local_network_refused(exc)
            return False
        if answer is None:
            return False
        internal, external, granted = struct.unpack('!HHI', answer[8:16])
        if internal != port or not granted:
            return False
        if self.method is None:
            self.mapped.append(('natpmp', external, port, protocol))
        self.external_ip = socket.inet_ntoa(address[8:12])
        self.external_port, self.lease = external, granted
        return True

    def unmap(self):
        for method, external, internal, protocol in self.mapped:
            try:
                if method == 'upnp':
                    _soap(self.control, self.service, 'DeletePortMapping',
                          {'NewRemoteHost': '', 'NewExternalPort': external, 'NewProtocol': protocol}, timeout=2)
                else:
                    gateway = default_gateway()
                    if gateway:
                        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                            _natpmp_ask(sock, gateway, struct.pack('!BBHHHI', 0, 2 if protocol == 'TCP' else 1, 0,
                                                                   internal, 0, 0),
                                        130 if protocol == 'TCP' else 129, 16, tries=1)
            except OSError:
                pass
        self.mapped.clear()


def _natpmp_ask(sock, gateway, request, opcode, size, tries=3):
    """A NAT-PMP answer (``size`` bytes, result 0) from ``gateway``, or None. Waits 0.25 s, then twice as long.
    Raises the OSError of a Mac's Local Network setting (local_network_refused), which trying again won't change."""
    wait = 0.25
    for _ in range(tries):
        try:
            sock.settimeout(wait)
            sock.sendto(request, (gateway, NATPMP_PORT))
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                data, source = sock.recvfrom(64)
                if source[0] == gateway and len(data) >= size and data[0] == 0 and data[1] == opcode:
                    return data if struct.unpack('!H', data[2:4])[0] == 0 else None
        except socket.timeout:
            wait *= 2
        except OSError as exc:
            if local_network_refused(exc):
                raise
            return None
    return None


# ----- LAN discovery ---------------------------------------------------------------

def _nearby(ip):
    """An address on this computer's own kind of network (private, link-local or loopback)."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local


def discover(timeout=1.2, port=DEFAULT_PORT):
    """Rooms visible on this network: [{'name', 'game', 'mode', 'address', 'port', 'players', 'members'}].
    Joining one still takes its invite code, which holds its key: a room never tells its key."""
    probes = []
    found = {}
    try:
        anywhere = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probes.append(anywhere)
        anywhere.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sends = [(anywhere, target) for target in ('255.255.255.255', '127.0.0.1')]
        mine = local_address()
        if mine != '127.0.0.1':
            sends.append((anywhere, str(ipaddress.IPv4Network(f'{mine}/24', strict=False).broadcast_address)))
            try:  # A computer on several networks broadcasts on one of its choosing: this one is sure
                here = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                probes.append(here)
                here.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                here.bind((mine, 0))
                sends.append((here, '255.255.255.255'))
            except OSError:
                pass
        for probe, target in sends:
            for offset in range(3):  # A host on a port after a busy one
                try:
                    probe.sendto(DISCOVER, (target, port + offset))
                except OSError:
                    pass
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, _, _ = select.select(probes, [], [], max(0.0, min(0.2, deadline - time.monotonic())))
            for probe in ready:
                try:
                    data, (address, _) = probe.recvfrom(4096)
                    room = json.loads(data)
                except (ValueError, OSError):
                    continue
                if isinstance(room, dict) and room.get('app') == 'retro-pocket' and _nearby(address):
                    try:
                        entry = {'name': clean_name(room.get('name', '')),
                                 'game': clean_name(room.get('game', ''), ''),
                                 'mode': room.get('mode') if room.get('mode') in (*MODES.values(), 'wfc') else None,
                                 'address': address, 'port': int(room.get('port', 0)),
                                 'players': int(room.get('players', 2)), 'members': int(room.get('members', 1))}
                    except (ValueError, TypeError):
                        continue
                    if 0 < entry['port'] < 65536:
                        found[(address, entry['port'])] = entry
    finally:
        for probe in probes:
            probe.close()
    # The same room reached as itself and as this computer: keep one.
    rooms = {}
    for (address, port_), room in found.items():
        rooms.setdefault((room['name'], port_), room)
    return list(rooms.values())


# ----- The host's hub ----------------------------------------------------------------

class _Peer:
    def __init__(self, sock, address, room_key):
        self.sock = sock
        self.address = address
        self.frames = Frames(LOBBY_LIMIT)
        self.out = bytearray()
        self.role = None
        self.member = None
        self.slot = None
        self.seen = self.accepted = time.monotonic()
        self.handshake = room_crypto.Handshake(room_key, initiator=False)
        self.hello = bytearray()  # The other side's half of the handshake, as it arrives
        self.channel = None
        self.pongs = False        # A game's connection that answers pings: silence means its line is gone
        self.bye = False          # A game that said it's closing: it left, it didn't lose the connection


class _NotYet(ValueError):
    """A refusal worth trying again in a moment: a seat whose player isn't back in the room yet."""


class Hub:
    """The host's room: lobby members, then the players of a game, on one port.

    ``mode`` is how its games play (one of online_modes(game)), the console's
    way by default. ``local_front``: whether the host's own game plays Nintendo
    WFC on this computer (tests run without).
    """

    def __init__(self, name, game, port=DEFAULT_PORT, version='', upnp=True, mode=None, visible=True,
                 local_front=True):
        self.name = clean_name(name)
        self.game = dict(game)
        self.mode = mode or MODES[game['platform']]
        if self.mode == 'wfc' and wfc.room_game(self.game) is None:
            raise ValueError(wfc.release_problem(self.game) or 'This game has no Nintendo WFC play here')
        self.key = room_crypto.new_room_key()
        self.visible = visible     # Listed on this network (joining still takes the code)
        self.local_front = local_front
        self.version = version
        self.wanted_port = port
        self.port = None
        self.lock = threading.RLock()
        self.members = {0: {'id': 0, 'name': self.name, 'game': self.game, 'rtt': 0, 'host': True,
                            'cpu': processor()}}
        self.peers = {}          # socket -> _Peer
        self.away = {}           # member id -> (member, since when): lost the connection, may come back
        self.session = None
        self.closed = False
        self.notes = deque(maxlen=20)  # Things to show the host
        self.upnp = PortMapper() if upnp else None
        self.upnp_status = 'Checking whether friends outside your home can join…' if upnp else ''
        self.selector = selectors.DefaultSelector()
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._next_member = 1

    # Starting and stopping
    def start(self):
        if not room_crypto.available():
            raise ValueError(room_crypto.MISSING)
        # A port free for TCP (the room) and UDP (discovery on its network), else for TCP alone.
        # Windows keeps ranges of UDP ports for Hyper-V and WSL, which TCP may still use.
        last, tcp_only, found = None, None, None
        for port in range(self.wanted_port, self.wanted_port + PORT_TRIES):
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if not hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                listener.bind(('0.0.0.0', port))
                listener.listen(16)
            except OSError as exc:
                listener.close()
                last = exc
                continue
            discovery = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                discovery.bind(('0.0.0.0', port))
            except OSError:
                discovery.close()
                if tcp_only is None:
                    tcp_only = (listener, port)
                else:
                    listener.close()
                continue
            found = (listener, port, discovery)
            break
        if found is None and tcp_only is None:
            raise OSError(f'No free port from {self.wanted_port}: {last}')
        if found is None:
            found = (*tcp_only, None)
        elif tcp_only is not None:
            tcp_only[0].close()
        self.listener, self.port, self.discovery = found
        self.listener.setblocking(False)
        self.selector.register(self.listener, selectors.EVENT_READ, 'listen')
        self.selector.register(self._wake_r, selectors.EVENT_READ, 'wake')
        if self.discovery is not None:
            self.discovery.setblocking(False)
            self.selector.register(self.discovery, selectors.EVENT_READ, 'discovery')
        threading.Thread(target=self._loop, name='lobby-hub', daemon=True).start()
        if self.upnp is not None:
            threading.Thread(target=self._open_router, name='lobby-upnp', daemon=True).start()
        return self

    def _open_router(self):
        ok = self.upnp.map(self.port, 'TCP')
        deadline = time.monotonic() + LOCAL_NETWORK_WAIT
        while not ok and self.upnp.refused and not self.closed and time.monotonic() < deadline:
            time.sleep(ROUTER_RETRY_EVERY)  # The Mac is likely asking whether Retro Pocket may reach its network
            ok = self.upnp.map(self.port, 'TCP')
        with self.lock:
            if ok and self.upnp.external_ip:
                self.upnp_status = 'Friends anywhere can join with this code.'
            elif ok or self.upnp.shared:
                self.upnp_status = ("Only players on your home network can join: your internet connection "
                                    "doesn't let others in. Someone else can host instead.")
            elif self.upnp.refused:
                self.upnp_status = ("Only players on your home network can join: your Mac didn't let Retro Pocket "
                                    "talk to your router. To let friends anywhere join, turn on Retro Pocket in "
                                    "System Settings → Privacy & Security → Local Network, then open the room "
                                    "again.")
            else:
                self.upnp_status = ("Only players on your home network can join: your router didn't let others "
                                    "in. Someone else can host instead (or turn on UPnP in the router's settings).")
        while ok and self.upnp.lease and not self.closed:  # A mapping that lasts a while: keep it
            deadline = time.monotonic() + max(60, self.upnp.lease // 2)
            while time.monotonic() < deadline and not self.closed:
                time.sleep(1)
            if not self.closed:
                self.upnp.renew(self.port, 'TCP')

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            for peer in list(self.peers.values()):
                self._queue(peer, json_frame(BYE, {'message': 'The host closed the room'}))
            if self.session is not None:
                self._stop_services(self.session)
        self._wake()
        if self.upnp is not None:
            threading.Thread(target=self.upnp.unmap, daemon=True).start()

    # What the library shows
    def invite(self):
        """(invite code, where it works) for this room."""
        external = self.upnp.external_ip if self.upnp else None
        if external:
            return invite_code(external, self.upnp.external_port or self.port, self.key), 'internet'
        return invite_code(local_address(), self.port, self.key), 'network'

    def state(self):
        with self.lock:
            members = [{'id': m['id'], 'name': m['name'], 'game': m['game'].get('title', ''),
                        'rtt': round(m.get('rtt', 0) * 1000), 'host': m.get('host', False),
                        'problem': None if m.get('host') else can_play_together(self.game, m['game'], self.mode)}
                       for m in sorted(self.members.values(), key=lambda m: m['id'])]
            return {'host': self.name, 'game': self.game.get('title', ''), 'game_id': self.game.get('id'),
                    'mode': self.mode, 'players': self.capacity(), 'members': members,
                    'playing': self.session is not None}

    def guard(self):
        """The running game's netguard.Guard, if its emulator plays over the network."""
        with self.lock:
            return self.session.get('guard') if self.session else None

    def capacity(self):
        # melonDS: as many as the game has. Its guests' tries to reach each other directly end at their own
        # tunnel (melonds_connect_id): a DS's wireless game runs between its host and each other player, so
        # the room's host hosts in the game and everything passes through the host's melonDS.
        if self.mode in TWO_PLAYERS:
            return 2
        most = WFC_PLAYERS if self.mode == 'wfc' else MAX_MEMBERS
        return max(2, min(most, int(self.game.get('players', 2))))

    # Starting a game
    def start_game(self):
        """Send every member their seat; returns the host's own online settings. ValueError if it can't start."""
        with self.lock:
            if self.session is not None:
                raise ValueError('A game is already running in this room')
            ready = [m for m in sorted(self.members.values(), key=lambda m: m['id'])
                     if m.get('host') or not can_play_together(self.game, m['game'], self.mode)]
            if len(ready) < 2:
                raise ValueError('Waiting for someone to join with a game that can play here')
            players = ready[:self.capacity()]
            token = secrets.token_hex(16)
            slots = {m['id']: slot for slot, m in enumerate(players)}
            seats = {slot: secrets.token_hex(16) for slot in slots.values()}  # Each seat's own, to take it back
            names = {str(slot): m['name'] for slot, m in enumerate(players)}
            worst = max((m.get('rtt', 0) for m in players), default=0)
            # Inputs take half a round trip to or from the host; between two guests, relayed by the host,
            # up to a whole one. In frames, plus a margin.
            one_way = worst if len(players) > 2 else worst / 2
            delay = max(2, min(10, 2 + int(one_way * 60 + 0.999)))
            session = {'token': token, 'slots': slots, 'seats': seats, 'games': {},
                       'queues': {s: [] for s in slots.values()}, 'left': set(), 'tunnels': {}, 'wfc': None,
                       'front': None, 'guard': None}
            if self.mode == 'wfc':
                self._start_wfc(session, [m['id'] for m in players])  # ValueError if it can't
            if self.mode in netguard.HOST_PORTS:  # Before the emulator starts: only the room reaches it
                session['guard'] = netguard.Guard(netguard.HOST_PORTS[self.mode]).start()
            self.session = session
            common = {'mode': self.mode, 'token': token, 'players': len(players), 'delay': delay, 'names': names,
                      'host_game': self.game.get('title', '')}
            if self.mode == 'netpacket':
                common['serial'] = 'mul_poke'
            mixed = MIXED_PROCESSOR_OPTIONS.get(self.game.get('platform'))
            if mixed and len({m.get('cpu') for m in players}) > 1:  # A player that doesn't say counts as other
                common['options'] = dict(mixed)
            for member in players[1:]:
                peer = self._peer_of(member['id'])
                if peer is not None:
                    slot = slots[member['id']]
                    self._queue(peer, json_frame(START, dict(common, slot=slot, seat=seats[slot], name=member['name'])))
            for member in self.members.values():
                if member['id'] not in slots and not member.get('host'):
                    peer = self._peer_of(member['id'])
                    if peer is not None:
                        self._queue(peer, json_frame(ERROR, {'message': 'The room is full: watch this time'}))
            self._broadcast_state()
        self._wake()
        return dict(common, slot=0, seat=seats[0], name=self.name, address=f'127.0.0.1:{self.port}',
                    key=self.key.hex())

    def end_game(self):
        with self.lock:
            if self.session is None:
                return
            self._stop_services(self.session)
            for sock in self.session['tunnels'].values():
                self._unregister(sock)
                sock.close()
            for peer in list(self.peers.values()):
                if peer.role == 'game':  # Said, so a game doesn't take it for a lost line and try to get back in
                    self._queue(peer, json_frame(BYE, {'message': 'The host ended the game'}))
                    self._drop(peer, flush=True)
                elif peer.role == 'lobby':
                    self._queue(peer, json_frame(END, {}))
            self.session = None
            self._broadcast_state()
        self._wake()

    # Nintendo WFC: the server here, every player's front on their computer (the host's too)
    def _start_wfc(self, session, members):
        server = wfc.Server(wfc.room_game(self.game), self._wfc_send)
        if self.local_front:
            front = wfc.Front(lambda message: server.feed(0, message))
            try:
                front.start()
            except OSError as exc:
                raise ValueError('Could not open the Nintendo WFC ports on this computer '
                                 f'({exc.strerror or exc}): another program may be using them') from None
            session['front'] = front
        session['wfc'] = server.start()
        for member in members:
            server.join(member)

    def _stop_services(self, session):
        for part in ('wfc', 'front', 'guard'):
            if session.get(part) is not None:
                session[part].close()
                session[part] = None

    def _wfc_send(self, machine, message):
        """The server's messages (its own thread): to the host's front, or through a member's connection."""
        with self.lock:
            session = self.session
            if session is None or session.get('wfc') is None:
                return
            if machine == 0:
                if session['front'] is not None:
                    session['front'].deliver(message)
                return
            peer = self._peer_of(machine)
            if peer is not None:
                self._queue(peer, frame(WFC, message))
        self._wake()

    # Internals (the hub thread, or under self.lock)
    def _wake(self):
        try:
            self._wake_w.send(b'x')
        except OSError:
            pass

    def _peer_of(self, member_id):
        return next((p for p in self.peers.values() if p.role == 'lobby' and p.member == member_id), None)

    def _queue(self, peer, data):
        # Encrypted, and only to a connection that proved it knows the room's key.
        if peer.channel is not None and peer.channel.authenticated:
            peer.out += peer.channel.seal(data)

    def _broadcast_state(self):
        state = json_frame(STATE, self.state())
        for peer in self.peers.values():
            if peer.role == 'lobby':
                self._queue(peer, state)

    def _note(self, text):
        self.notes.append(text)

    def _loop(self):
        last_ping = 0.0
        while True:
            with self.lock:
                if self.closed and not any(p.out for p in self.peers.values()):
                    break
                for peer in self.peers.values():
                    events = selectors.EVENT_READ | (selectors.EVENT_WRITE if peer.out else 0)
                    self.selector.modify(peer.sock, events, peer)
            try:
                ready = self.selector.select(timeout=0.5)
            except OSError:
                ready = []
            with self.lock:
                for key, events in ready:
                    if key.data == 'listen':
                        self._accept()
                    elif key.data == 'wake':
                        try:
                            self._wake_r.recv(4096)
                        except OSError:
                            pass
                    elif key.data == 'discovery':
                        self._answer_discovery()
                    elif isinstance(key.data, tuple):  # A tunnel to the host's emulator
                        self._tunnel_reply(*key.data)
                    elif key.data in self.peers.values():
                        if events & selectors.EVENT_READ:
                            self._read(key.data)
                        if events & selectors.EVENT_WRITE and key.data.sock in self.peers:
                            self._write(key.data)
                now = time.monotonic()
                if now - last_ping >= PING_EVERY:
                    last_ping = now
                    for peer in list(self.peers.values()):
                        if peer.role in ('lobby', 'game'):
                            self._queue(peer, frame(PING, struct.pack('!d', now)))
                        # Lobby members answer pings, and games that do (a game may otherwise be quiet: a link
                        # cable at rest). A game is given less time: the others wait for its input meanwhile.
                        if (peer.role == 'lobby' and now - peer.seen > TIMEOUT) or (
                                peer.role == 'game' and peer.pongs and now - peer.seen > GAME_TIMEOUT):
                            self._drop(peer, lost=True)
                        elif peer.role is None and now - peer.accepted > HANDSHAKE_TIMEOUT:
                            self._drop(peer)
                    for member_id, (member, since) in list(self.away.items()):
                        if now - since > AWAY_FOR:
                            del self.away[member_id]
                            self._close_tunnel(member_id)
        with self.lock:
            if self.session is not None:
                self._stop_services(self.session)
            for peer in list(self.peers.values()):
                self._drop(peer)
            for sock in (self.listener, self.discovery, self._wake_r, self._wake_w):
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

    def _accept(self):
        try:
            sock, address = self.listener.accept()
        except OSError:
            return
        pending = sum(1 for p in self.peers.values() if p.role is None and p.address[0] == address[0])
        if len(self.peers) >= 4 * MAX_MEMBERS or pending >= PENDING_PER_ADDRESS:
            sock.close()
            return
        sock.setblocking(False)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        peer = _Peer(sock, address, self.key)
        self.peers[sock] = peer
        self.selector.register(sock, selectors.EVENT_READ, peer)

    def _answer_discovery(self):
        try:
            data, address = self.discovery.recvfrom(512)
        except OSError:
            return
        if data != DISCOVER or self.closed or not _nearby(address[0]):
            return  # Only computers on this network see a room, and none learns its key here
        with self.lock:
            if not self.visible:
                return  # Hidden: only the invite code leads here
            answer = {'app': 'retro-pocket', 'protocol': PROTOCOL, 'name': self.name,
                      'game': self.game.get('title', ''), 'mode': self.mode, 'port': self.port,
                      'players': self.capacity(), 'members': len(self.members)}
        try:
            self.discovery.sendto(json.dumps(answer).encode(), address)
        except OSError:
            pass

    def _read(self, peer):
        try:
            data = peer.sock.recv(1 << 16)
        except BlockingIOError:
            return
        except OSError:
            data = b''
        if not data:  # Ended without saying goodbye: a member may come back (Guest._rejoin)
            self._drop(peer, lost=not peer.bye)
            return
        peer.seen = time.monotonic()
        try:
            if peer.channel is None:  # The handshake: its half, then ours
                peer.hello += data
                if len(peer.hello) < room_crypto.CLIENT_HELLO_SIZE:
                    return
                peer.channel = peer.handshake.finish(bytes(peer.hello[:room_crypto.CLIENT_HELLO_SIZE]))
                peer.channel.limit = LOBBY_LIMIT  # Until a record checks out
                peer.out += peer.handshake.hello
                data, peer.hello = bytes(peer.hello[room_crypto.CLIENT_HELLO_SIZE:]), None
            plain = peer.channel.open(data)
            if peer.channel.authenticated:
                peer.channel.limit = room_crypto.RECORD_MAX
            messages = peer.frames.feed(plain)
        except ValueError:
            self._drop(peer)  # Not this room's key, or something tampered with
            return
        for kind, payload in messages:
            if peer.sock not in self.peers:
                return
            try:
                self._message(peer, kind, payload)
            except (ValueError, KeyError, TypeError, struct.error) as exc:
                self._queue(peer, json_frame(ERROR, {'message': f'Refused: {exc}', 'retry': isinstance(exc, _NotYet)}))
                self._drop(peer, flush=True)
                return

    def _write(self, peer):
        try:
            sent = peer.sock.send(peer.out[:1 << 20])
        except BlockingIOError:
            return
        except OSError:
            self._drop(peer, lost=not peer.bye)
            return
        del peer.out[:sent]
        if not peer.out and getattr(peer, 'closing', False):
            self._drop(peer)

    def _drop(self, peer, flush=False, lost=False):
        """Close a connection. ``lost``: it ended without a goodbye, so a member keeps their place for a while
        (self.away) and the others read that they lost the connection, not that they left."""
        if flush and peer.out:
            peer.closing = True
            return
        if not self._retire(peer):
            return
        if peer.role == 'lobby' and peer.member in self.members:
            member = self.members.pop(peer.member)
            if lost:
                self.away[peer.member] = (member, time.monotonic())
                self._note(f"{member['name']} lost the connection")
            else:
                self._note(f"{member['name']} left the room")
            session = self.session
            if session and peer.member in session['slots']:
                slot = session['slots'][peer.member]
                if slot not in session['games']:
                    self._game_left(slot, lost)
                if not lost:  # Kept for one who may come back: their emulator's link to the host's stays the same
                    self._close_tunnel(peer.member)
                if session.get('wfc') is not None:
                    session['wfc'].leave(peer.member)
            self._broadcast_state()
        elif peer.role == 'game' and self.session is not None and peer.slot is not None:
            if self.session['games'].get(peer.slot) is peer:
                del self.session['games'][peer.slot]
                self._game_left(peer.slot, lost)

    def _retire(self, peer):
        """Forget a connection and close it; False if it was already gone."""
        if peer.sock not in self.peers:
            return False
        del self.peers[peer.sock]
        self._unregister(peer.sock)
        try:
            peer.sock.close()
        except OSError:
            pass
        return True

    def _close_tunnel(self, member_id):
        session = self.session
        tunnel = session['tunnels'].pop(member_id, None) if session else None
        if tunnel is not None:
            self._unregister(tunnel)
            tunnel.close()

    def _unregister(self, sock):
        try:
            self.selector.unregister(sock)
        except (KeyError, ValueError, OSError):
            pass

    def _game_left(self, slot, lost=False):
        session = self.session
        if session is None or slot in session['left']:
            return
        session['left'].add(slot)
        self._relay(slot, BROADCAST, frame(G_LEFT, bytes((slot, 1 if lost else 0))))

    def _message(self, peer, kind, payload):
        if peer.role is None:
            if kind != HELLO:
                raise ValueError('expected a greeting')
            self._hello(peer, json.loads(payload))
            return
        if peer.role == 'game':
            if kind == G_DATA and len(payload) >= 3:
                self._relay(peer.slot, payload[1], frame(G_DATA, bytes((peer.slot, payload[1])) + payload[2:]))
            elif kind == PONG:
                peer.pongs = True
            elif kind == BYE:
                peer.bye = True
            return
        if kind == PONG and len(payload) == 8:
            sent, = struct.unpack('!d', payload)
            member = self.members.get(peer.member)
            if member is not None and 0 <= time.monotonic() - sent < 30:
                rtt = time.monotonic() - sent
                member['rtt'] = rtt if not member.get('rtt') else 0.7 * member['rtt'] + 0.3 * rtt
        elif kind == BYE:
            self._drop(peer)
        elif kind == GAME_STATUS:
            status = json.loads(payload)
            session = self.session
            if session and not status.get('running') and peer.member in session['slots']:
                slot = session['slots'][peer.member]
                if slot not in session['games']:
                    self._game_left(slot)
                if status.get('message'):
                    self._note(f"{self.members[peer.member]['name']}: {clean_name(status['message'], '', 80)}")
        elif kind == TUNNEL:
            self._tunnel_out(peer, payload)
        elif kind == WFC:
            session = self.session
            if session and session.get('wfc') is not None and peer.member in session['slots']:
                session['wfc'].feed(peer.member, payload)

    def _hello(self, peer, hello):
        if hello.get('app') != 'retro-pocket' or int(hello.get('protocol', 0)) != PROTOCOL:
            raise ValueError('not a Retro Pocket of this version')
        role = hello.get('role')
        if role == 'game':
            session = self.session
            if session is None or not secrets.compare_digest(str(hello.get('token', '')), session['token']):
                raise ValueError('no such game')
            slot = int(hello.get('slot', -1))
            if slot not in session['queues']:
                raise ValueError('that seat is taken')
            old = session['games'].get(slot)
            if old is not None or slot in session['left']:
                self._take_seat_back(session, slot, str(hello.get('seat') or ''), old)
            peer.role, peer.slot = 'game', slot
            peer.frames.limit = 64 * 1024 * 1024  # Machine states
            session['games'][slot] = peer
            self._queue(peer, json_frame(WELCOME, {'slot': slot}))
            for data in session['queues'].pop(slot, None) or ():
                self._queue(peer, data)
            session['queues'][slot] = None  # Connected: no more queueing
            self._relay(slot, BROADCAST, frame(G_JOINED, bytes((slot,))))
            return
        if role != 'lobby':
            raise ValueError('unknown role')
        back = self._returning(hello.get('rejoin'))
        if back is not None:
            member_id, member = back
            self.members[member_id] = member
            peer.role, peer.member = 'lobby', member_id
            self._queue(peer, json_frame(WELCOME, {'member': member_id, 'port': self.port, 'secret': member['secret']}))
            self._note(f"{member['name']} is back")
            session = self.session
            if session and member_id in session['slots'] and session.get('wfc') is not None:
                session['wfc'].join(member_id)
            self._broadcast_state()
            return
        if len(self.members) >= MAX_MEMBERS:
            raise ValueError('the room is full')
        game = hello.get('game') or {}
        game = {key: game.get(key) for key in GAME_FIELDS}
        game['title'] = clean_name(game.get('title') or '', 'a game', 60)
        game['release'] = clean_name(game.get('release') or '', '', 60) or None
        member_id = self._next_member
        self._next_member += 1
        # The secret lets this member back in, with their seat, after losing the connection (Guest._rejoin)
        self.members[member_id] = {'id': member_id, 'name': clean_name(hello.get('name')), 'game': game, 'rtt': 0,
                                   'cpu': str(hello.get('cpu') or '')[:16], 'secret': secrets.token_hex(16)}
        peer.role, peer.member = 'lobby', member_id
        self._queue(peer, json_frame(WELCOME, {'member': member_id, 'port': self.port,
                                               'secret': self.members[member_id]['secret']}))
        self._note(f"{self.members[member_id]['name']} joined with {game['title']}")
        self._broadcast_state()

    def _returning(self, rejoin):
        """(member id, member) for a lobby connection that proves it is a member who lost theirs, else None.
        One the room still thinks is here (its old connection hasn't timed out yet) replaces it."""
        if not isinstance(rejoin, dict) or type(rejoin.get('member')) is not int:
            return None
        member_id, secret = rejoin['member'], str(rejoin.get('secret') or '')
        if member_id in self.away:
            member = self.away[member_id][0]
            if not secrets.compare_digest(secret, member['secret']):
                return None
            del self.away[member_id]
            return member_id, member
        member, old = self.members.get(member_id), self._peer_of(member_id)
        if member is None or old is None or not secrets.compare_digest(secret, member.get('secret', '')):
            return None
        self._retire(old)
        return member_id, member

    def _take_seat_back(self, session, slot, seat, old):
        """A game connecting to a seat that has one, or had and lost it: only with the seat's own key, and
        once its player is back in the room. The old connection, if the room hasn't seen it end, goes."""
        if not seat or not secrets.compare_digest(seat, session['seats'].get(slot, '')):
            raise ValueError('that seat is taken')
        member_id = next((m for m, s in session['slots'].items() if s == slot), None)
        if member_id not in self.members and member_id not in self.away:
            raise ValueError("that seat's player left the room")
        if member_id != 0 and self._peer_of(member_id) is None:
            raise _NotYet("that seat's player isn't back in the room yet")
        if old is not None:
            self._drop(old, lost=True)
        session['left'].discard(slot)

    def _relay(self, src, dst, data):
        session = self.session
        if session is None:
            return
        targets = [s for s in session['queues'] if s != src] if dst == BROADCAST else [dst]
        for slot in targets:
            peer = session['games'].get(slot)
            if peer is not None:
                self._queue(peer, data)
            elif session['queues'].get(slot) is not None and slot not in session['left']:
                session['queues'][slot].append(data)  # Not connected yet: kept until it is

    # Tunnels: a guest's emulator reaching the host's, through the room connection
    def _tunnel_out(self, peer, payload):
        session = self.session
        port = TUNNEL_PORTS.get(self.mode)
        if session is None or port is None or peer.member not in session['slots']:
            return
        sock = session['tunnels'].get(peer.member)
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(('127.0.0.1', 0))
            sock.setblocking(False)
            session['tunnels'][peer.member] = sock
            self.selector.register(sock, selectors.EVENT_READ, (sock, peer.member))
        try:
            sock.sendto(payload, ('127.0.0.1', port))
        except OSError:
            pass

    def _tunnel_reply(self, sock, member_id):
        try:
            data, _ = sock.recvfrom(65536)
        except OSError:
            return
        peer = self._peer_of(member_id)
        if peer is not None:
            self._queue(peer, frame(TUNNEL, data))


# ----- A guest's side ----------------------------------------------------------------

# What a guest is told when a room can't be joined, in words for anyone.
UNREACHABLE = ("Couldn't reach the room. Check the code and that the room is still open. If it still "
               "doesn't work, the host's internet may not let friends in: someone else can host instead.")
OTHER_VERSION = ("That room is on another version of Retro Pocket. Both of you need the newest one: "
                 "it offers to update when the library opens.")
WRONG_CODE = "That code doesn't open this room. Check it was copied whole, or ask the host for it again."
LOST = 'The connection to the room was lost.'
REJOINING = 'Lost the connection to the room: getting back in…'
LOCAL_NETWORK = ("Couldn't reach the room. Your Mac needs to let Retro Pocket find devices on your network: in "
                 "System Settings → Privacy & Security → Local Network, turn on Retro Pocket, then join again. "
                 "If it's already on, check the code and that the room is still open.")
ANNOUNCE_EVERY = 1.0  # melonDS forgets a listed game it hasn't heard of for 5 seconds
CONNECT_RETRY_FOR, CONNECT_RETRY_EVERY = 8.0, 1.0  # Joining: tries after the room turned one away


ENET_CONNECT = 2              # ENet's command opening a connection
ENET_NO_PEER = 0x0FFF         # The peer ID in a datagram from a peer that isn't connected yet
ENET_SENT_TIME, ENET_COMPRESSED = 0x8000, 0x4000


def melonds_connect_id(datagram):
    """The connect ID of an ENet datagram opening a connection (melonDS's LAN play runs on ENet), else None.

    A guest's melonDS opens one connection, to the host, through the room's tunnel. Once the host lists
    the other players, it also tries each of them directly, at the address the host saw them at: here,
    the same tunnel. The host's melonDS would take each of those for one more player, so a guest's tunnel
    lets one connection through from each of its melonDS's sockets."""
    if len(datagram) < 2:
        return None
    header = struct.unpack_from('!H', datagram)[0]
    if header & ENET_NO_PEER != ENET_NO_PEER or header & ENET_COMPRESSED:
        return None
    command = 4 if header & ENET_SENT_TIME else 2
    connect_id = command + 40  # The command's own header, then ENetProtocolConnect's fields up to connectID
    if len(datagram) < connect_id + 4 or datagram[command] & 0x0F != ENET_CONNECT:
        return None
    return datagram[connect_id:connect_id + 4]


def melonds_announcement(host, tick, players=1, most=2):
    """What a melonDS host sends around its network each second, so Join LAN game lists it: melonDS's
    DiscoveryData (src/net/LAN.h), 80 bytes. ``tick`` has to grow from one to the next."""
    name = f"{host}'s game".encode()[:63].decode(errors='ignore').encode()  # Whole characters only
    most = max(1, min(16, int(most)))
    return struct.pack('<III64sBBBx', 0x444E414C, 1, tick % 2 ** 32, name, min(players, most), most, 0)


class Guest:
    """A guest's link to a room: its state, and the game start when the host starts.

    ``key`` is the room's key, from its invite code: without it there's no joining.
    """

    def __init__(self, address, name, game, version='', key=None):
        self.address = address
        self.name = clean_name(name)
        self.game = {key: game.get(key) for key in GAME_FIELDS}
        self.version = version
        self.key = room_crypto.check_room_key(key) if key is not None else None
        self.state = None
        self.member = None
        self.secret = None          # From the room: what lets this member back in after a lost connection
        self.port = address[1]
        self.started = deque()      # START messages for the library to act on
        self.ended = False
        self.error = ''
        self.closed = False
        self.connected = False      # Has been in the room
        self.rejoining = False      # Lost the connection, trying to get back in
        self._rejoin_until = None
        self._in_room = self._refused = False  # This connection: welcomed, or turned away
        self.tunnel = None
        self.guard = None           # Keeps other devices from this computer's emulator (netguard)
        self.front = None           # Nintendo WFC: this computer's side (wfc.Front)
        self._emulator = None
        self._lock = threading.Lock()
        self.sock = None
        threading.Thread(target=self._run, name='lobby-guest', daemon=True).start()

    def _run(self):
        if self.key is None:
            self.error = "Join with the room's invite code: it holds the room's key"
            self.closed = True
            return
        sock = self._connect()
        if sock is None:
            self.closed = True
            return
        while sock is not None:
            self._serve(sock)
            # In the room before, and it ended without a goodbye or a refusal: the line may be back soon
            sock = self._rejoin() if self.connected and not (self.closed or self._refused) else None
        if self.rejoining and not (self.closed or self._refused):  # Not back in time
            self.error = LOST
        if not self.error and not self.closed:
            # A room drops a connection whose key is wrong without a word.
            self.error = LOST if self.connected else WRONG_CODE
        self.closed = True
        self.rejoining = False
        self._close_tunnel()
        self._close_front()

    def _serve(self, sock):
        """One connection to the room, until it ends."""
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(TIMEOUT)
        self.sock = sock
        self._in_room = self._refused = False
        hello = {'app': 'retro-pocket', 'protocol': PROTOCOL, 'role': 'lobby', 'name': self.name,
                 'version': self.version, 'game': self.game, 'cpu': processor()}
        if self.member is not None and self.secret:
            hello['rejoin'] = {'member': self.member, 'secret': self.secret}
        self.send(json_frame(HELLO, hello))
        frames = Frames(64 * 1024 * 1024)
        try:
            while not self.closed:
                data = sock.recv(1 << 16)
                if not data:
                    break
                for kind, payload in frames.feed(data):
                    self._message(kind, payload)
        except (OSError, ValueError):
            pass
        self.sock = None
        try:
            sock.close()
        except OSError:
            pass

    def _rejoin(self):
        """A new connection to the room after losing the last, for up to REJOIN_FOR (since it was first lost,
        however often a new one ends before the room takes it), else None. The room keeps this member's
        place and seat meanwhile; the game, if one runs, gets back in by itself (netplay)."""
        if self._rejoin_until is None:
            self._rejoin_until = time.monotonic() + REJOIN_FOR
        self.rejoining = True
        while not self.closed and time.monotonic() < self._rejoin_until:
            try:
                sock = room_crypto.connect(self.address, self.key, timeout=8)
            except (OSError, ValueError):
                if not self.closed:
                    time.sleep(REJOIN_EVERY)
                continue
            if self.closed:
                sock.close()
                return None
            return sock
        return None

    def _connect(self):
        """The room's connection, else None and why in ``error``. A room that turns the first try away
        (a network waking up, a busy router) gets a few more, for a few seconds; one that never answers
        doesn't, so a wrong code says so without a longer wait. On a Mac that hasn't let Retro Pocket reach
        its home network yet, one there gets longer: the Mac is likely asking, and it works once allowed.
        A room whose internet address doesn't lead back here may be in this very home (_same_home)."""
        if not room_crypto.available():
            self.error = room_crypto.MISSING
            return None
        started = time.monotonic()
        while True:
            try:
                sock = room_crypto.connect(self.address, self.key, timeout=8)
            except ValueError:
                self.error = OTHER_VERSION
                return None
            except OSError as exc:
                if self.closed:
                    return None
                refused = local_network_refused(exc, self.address[0])
                waited = time.monotonic() - started
                if isinstance(exc, socket.timeout) or waited >= (LOCAL_NETWORK_WAIT if refused else CONNECT_RETRY_FOR):
                    sock = None if refused else self._same_home()
                    if sock is None:
                        self.error = LOCAL_NETWORK if refused else UNREACHABLE
                        return None
                else:
                    time.sleep(CONNECT_RETRY_EVERY)
                    continue
            if self.closed:  # Left while it connected
                sock.close()
                return None
            return sock

    def _same_home(self):
        """The room on this computer's own network, when the code's internet address didn't answer: many
        home routers don't let the computers behind them reach the router's own internet address, so
        someone in the host's home who pastes the code would never get in. Rooms that answer on this
        network are tried, those on the code's port first. Only the code's room lets the guest in: another
        drops it after its first message, and the player reads WRONG_CODE."""
        try:
            if not ipaddress.ip_address(self.address[0]).is_global:
                return None
            rooms = sorted(discover(), key=lambda room: room['port'] != self.address[1])
        except (OSError, ValueError):
            return None
        for room in rooms:
            if self.closed:
                return None
            try:
                sock = room_crypto.connect((room['address'], room['port']), self.key, timeout=3)
            except (OSError, ValueError):
                continue
            self.address, self.port = (room['address'], room['port']), room['port']
            return sock
        return None

    def _message(self, kind, payload):
        if kind == WELCOME:
            welcome = json.loads(payload)
            self.member, self.secret = welcome.get('member'), welcome.get('secret')
            self.connected = self._in_room = True
            self.rejoining, self._rejoin_until = False, None
        elif kind == STATE:
            self.state = json.loads(payload)
        elif kind == PING:
            self.send(frame(PONG, payload))
        elif kind == START:
            self.started.append(json.loads(payload))
        elif kind == END:
            self.ended = True
            self._close_tunnel()
            self._close_front()
        elif kind in (ERROR, BYE):
            self.error = clean_name(json.loads(payload).get('message', ''), 'The room refused this', 200)
            if kind == BYE:
                self.closed = True
            elif not self._in_room:  # Turned away: no trying again
                self._refused = True
        elif kind == TUNNEL and self.tunnel is not None and self._emulator is not None:
            try:
                self.tunnel.sendto(payload, self._emulator)
            except OSError:
                pass
        elif kind == WFC and self.front is not None:
            self.front.deliver(payload)

    def send(self, data):
        sock = self.sock
        if sock is None:  # Between connections: what the room would have heard is lost with the line
            return
        try:
            with self._lock:
                sock.sendall(data)
        except OSError:
            if not self.connected:
                self.error = self.error or LOST
                self.closed = True
            try:  # The reading side sees it end, and gets back in (_rejoin)
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def game_status(self, running, message=''):
        self.send(json_frame(GAME_STATUS, {'running': running, 'message': message}))

    def online_settings(self, start):
        """The settings a started game runs with (handheld_player --online, the backends' online=).
        Nintendo WFC: opens this computer's side first (OSError if its ports are taken)."""
        host, _ = self.address
        settings = dict(start, address=f'{host}:{self.port}', key=self.key.hex() if self.key else None)
        if start.get('mode') == 'wfc':
            self.open_front()
        port = TUNNEL_PORTS.get(start.get('mode'))
        if port is not None:
            if _is_this_computer(host):
                settings['tunnel_port'] = port  # The host's emulator is right here
            else:
                melonds = start['mode'] == 'melonds'
                settings['tunnel_port'] = self.open_tunnel(port if melonds else 0, melonds=melonds)
                if start['mode'] == 'melonds':
                    threading.Thread(target=self._announce, args=(self.tunnel,), name='lobby-announce',
                                     daemon=True).start()
            settings['connect_address'] = '127.0.0.1'
            self._close_guard()  # After the tunnel: opening one closes the last game's guard
            if start.get('mode') in netguard.GUEST_PORTS:
                self.guard = netguard.Guard(netguard.GUEST_PORTS[start['mode']]).start()
        return settings

    def open_tunnel(self, port=0, melonds=False):
        """A UDP port on this computer that reaches the host's emulator. melonDS needs its own port number."""
        self._close_tunnel()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(('127.0.0.1', port))
        except OSError:
            sock.bind(('127.0.0.1', 0))
        self.tunnel = sock
        threading.Thread(target=self._pump_tunnel, args=(sock, melonds), name='lobby-tunnel', daemon=True).start()
        return sock.getsockname()[1]

    def _pump_tunnel(self, sock, melonds=False):
        opened = None  # melonDS: (its socket, the connect ID of its connection to the host)
        while not self.closed and self.tunnel is sock:
            try:
                data, source = sock.recvfrom(65536)
            except ConnectionResetError:
                continue  # Windows: an answer reached a socket the emulator closed, trying again from another
            except OSError:
                return
            connect = melonds_connect_id(data) if melonds else None
            if connect is not None:
                if opened is None or opened[0] != source:
                    opened = (source, connect)  # Its first, or a new LAN game (melonDS opens a new socket)
                elif opened[1] != connect:
                    continue  # Reaching for another guest, who can only be reached through the host
            self._emulator = source
            self.send(frame(TUNNEL, data))

    def _announce(self, tunnel):
        """melonDS: list the host's game in Join LAN game on this computer, for as long as the tunnel to it
        is open. Picking it connects to 127.0.0.1, the tunnel's end, so nobody types an address."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(('127.0.0.1', 0))
            while not self.closed and self.tunnel is tunnel:
                state = self.state or {}
                beacon = melonds_announcement(state.get('host', 'Host'), int(time.monotonic() * 1000),
                                              most=state.get('players', 2))
                try:
                    sock.sendto(beacon, ('127.0.0.1', netguard.MELONDS_DISCOVERY))
                except OSError:
                    pass  # Nothing listening yet (Windows says so): melonDS isn't on Join LAN game
                time.sleep(ANNOUNCE_EVERY)
        except OSError:
            pass
        finally:
            sock.close()

    def _close_guard(self):
        guard, self.guard = self.guard, None
        if guard is not None:
            guard.close()

    def _close_tunnel(self):
        self._close_guard()
        tunnel, self.tunnel = self.tunnel, None
        if tunnel is not None:
            try:
                tunnel.close()
            except OSError:
                pass

    def open_front(self):
        """Nintendo WFC: this computer's side, passing the game's traffic through the room."""
        self._close_front()
        front = wfc.Front(lambda message: self.send(frame(WFC, message)))
        front.start()
        self.front = front

    def _close_front(self):
        front, self.front = self.front, None
        if front is not None:
            front.close()

    def leave(self):
        if not self.closed:
            self.send(frame(BYE))
        self.closed = True
        self._close_tunnel()
        self._close_front()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass


def _is_this_computer(host):
    try:
        address = ipaddress.ip_address(socket.gethostbyname(host))
    except (OSError, ValueError):
        return False
    return address.is_loopback or str(address) == local_address()
