"""Online rooms: host a game for friends, or join theirs, on one network or over the internet.

One player hosts: their Retro Pocket listens on one TCP port (47630, or the
next free one) and every message goes through it, so only the host's port
has to be reachable from the internet. Retro Pocket asks the host's router to
forward it (UPnP); without that, the host forwards it by hand. Players on
the same network find rooms by themselves (a UDP broadcast on that port).
Others join with an invite code (the host's address and port, written as
ten letters and digits) or an address such as 203.0.113.5:47630.

Each player picks a game in their library first, then hosts or joins with
it. What a room can play depends on the console (MODES):

- NES, SNES, N64: every player runs the same dump in the built-in player,
  in lockstep (netplay.py). Up to the game's number of players.
- Game Boy and Game Boy Color, Game Boy Advance: link cable play in the
  built-in player (Gambatte, gpSP), two players, any games of the family
  (Pokémon Red with Blue, Ruby with Emerald...).
- GameCube and Wii (Dolphin NetPlay), DS (melonDS local wireless, two
  players) and 3DS (Azahar multiplayer rooms): the emulators play together
  themselves. Their traffic (UDP) travels through the room's connection, so
  guests reach the host's emulator at a port on their own computer, already
  filled in.

Wii U and Switch games have no online play here.

The host's hub runs on a thread of its own; the library's main loop reads
its state and starts the games. Nothing here trusts what arrives: names are
cleaned, sizes limited, game connections need the room's random token, and
tunnels only reach the host's own emulator port.
"""
from collections import deque
import ipaddress
import json
import secrets
import selectors
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
from xml.etree import ElementTree

from netplay import (BROADCAST, DEFAULT_PORT, ERROR, G_DATA, G_JOINED, G_LEFT, HELLO, PROTOCOL, WELCOME, Frames,
                     frame, json_frame)

STATE, START, END, PING, PONG, BYE, GAME_STATUS, TUNNEL = 3, 6, 7, 8, 9, 11, 12, 31
DISCOVER = b'RETRO-POCKET?1'
MODES = {'NES': 'lockstep', 'SNES': 'lockstep', 'N64': 'lockstep', 'GB': 'link', 'GBC': 'link',
         'GBA': 'netpacket', 'GCN': 'dolphin', 'Wii': 'dolphin', 'NDS': 'melonds', '3DS': 'azahar'}
FAMILIES = {'GB': 'Game Boy', 'GBC': 'Game Boy', 'GBA': 'Game Boy Advance', 'NDS': 'Nintendo DS',
            '3DS': 'Nintendo 3DS'}
SAME_DUMP = {'lockstep', 'dolphin'}    # Every player needs the very same dump
TWO_PLAYERS = {'link', 'netpacket'}    # A link cable joins two
TUNNEL_PORTS = {'dolphin': 2626, 'melonds': 7064, 'azahar': 24872}  # The host's emulator listens here (UDP)
MAX_MEMBERS = 8
GAME_FIELDS = ('id', 'title', 'platform', 'release', 'players')  # What a room learns of a member's game
LOBBY_LIMIT = 64 * 1024
PING_EVERY = 2.0
TIMEOUT = 20.0


def online_mode(game):
    """How a game plays online (a MODES value), or None: its console must have a way, and the game more than one player."""
    mode = MODES.get(game.get('platform'))
    return mode if mode and int(game.get('players', 1) or 1) > 1 else None


def can_play_together(host_game, guest_game):
    """None if a guest's game can join the host's room, else why not."""
    mode = MODES.get(host_game.get('platform'))
    if mode is None:
        return f"{host_game.get('title', 'This game')} has no online play"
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


def invite_code(ip, port=DEFAULT_PORT):
    """Ten characters for an IPv4 address and port, such as 'K3F9Z-Q2MAB'."""
    number = int.from_bytes(ipaddress.IPv4Address(ip).packed + struct.pack('!H', port), 'big')
    text = ''.join(_ALPHABET[(number >> (5 * i)) & 31] for i in reversed(range(10)))
    return f'{text[:5]}-{text[5:]}'


def parse_address(text):
    """(host, port) from an invite code, 'host:port', '[v6]:port' or a bare host; ValueError if neither."""
    text = text.strip()
    code = text.upper().replace('-', '').replace(' ', '').replace('O', '0').replace('I', '1').replace('L', '1')
    if len(code) == 10 and all(c in _ALPHABET for c in code):
        number = 0
        for c in code:
            number = number << 5 | _ALPHABET.index(c)
        packed = number.to_bytes(7, 'big')[1:]
        return str(ipaddress.IPv4Address(packed[:4])), struct.unpack('!H', packed[4:])[0]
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
        raise ValueError('That is not an invite code or address') from None
    if not host or not 0 < port < 65536 or any(c.isspace() for c in host):
        raise ValueError('That is not an invite code or address')
    return host, port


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


# ----- UPnP: asking the router to forward the room's port --------------------------

_SERVICES = ('urn:schemas-upnp-org:service:WANIPConnection:2', 'urn:schemas-upnp-org:service:WANIPConnection:1',
             'urn:schemas-upnp-org:service:WANPPPConnection:1')


def _soap(url, service, action, arguments, timeout=4):
    body = ''.join(f'<{k}>{v}</{k}>' for k, v in arguments.items())
    envelope = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                f'<u:{action} xmlns:u="{service}">{body}</u:{action}></s:Body></s:Envelope>')
    request = urllib.request.Request(url, envelope.encode(), {
        'Content-Type': 'text/xml; charset="utf-8"', 'SOAPAction': f'"{service}#{action}"'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(LOBBY_LIMIT).decode('utf-8', 'replace')


class PortMapper:
    """Forwards a port on the router (UPnP IGD); every step is best effort."""

    def __init__(self):
        self.control = self.service = None
        self.mapped = []
        self.external_ip = None

    def find(self, timeout=2.5):
        search = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\n'
                  'ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n').encode()
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(0.5)
        locations = []
        try:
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
        except OSError:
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
        if self.control is None and not self.find():
            return False
        try:
            _soap(self.control, self.service, 'AddPortMapping', {
                'NewRemoteHost': '', 'NewExternalPort': port, 'NewProtocol': protocol, 'NewInternalPort': port,
                'NewInternalClient': internal_ip or local_address(), 'NewEnabled': 1,
                'NewPortMappingDescription': 'Retro Pocket', 'NewLeaseDuration': 0})
            self.mapped.append((port, protocol))
            answer = _soap(self.control, self.service, 'GetExternalIPAddress', {})
            found = answer.split('NewExternalIPAddress>')
            if len(found) >= 2:
                address = found[1].split('<')[0].strip()
                if address and ipaddress.ip_address(address).is_global:
                    self.external_ip = address
            return True
        except (OSError, ValueError):
            return False

    def unmap(self):
        for port, protocol in self.mapped:
            try:
                _soap(self.control, self.service, 'DeletePortMapping',
                      {'NewRemoteHost': '', 'NewExternalPort': port, 'NewProtocol': protocol}, timeout=2)
            except OSError:
                pass
        self.mapped.clear()


# ----- LAN discovery ---------------------------------------------------------------

def discover(timeout=1.2, port=DEFAULT_PORT):
    """Rooms on this network: [{'name', 'game', 'address', 'port', 'players', 'members'}]."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    probe.settimeout(0.2)
    targets = {'255.255.255.255', '127.0.0.1'}
    mine = local_address()
    if mine != '127.0.0.1':
        targets.add(str(ipaddress.IPv4Network(f'{mine}/24', strict=False).broadcast_address))
    found = {}
    try:
        for target in targets:
            for offset in range(3):  # A host on a port after a busy one
                try:
                    probe.sendto(DISCOVER, (target, port + offset))
                except OSError:
                    pass
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, (address, _) = probe.recvfrom(4096)
                room = json.loads(data)
            except (socket.timeout, ValueError, OSError):
                continue
            if isinstance(room, dict) and room.get('app') == 'retro-pocket':
                key = (address, int(room.get('port', 0)))
                found[key] = {'name': clean_name(room.get('name', '')), 'game': clean_name(room.get('game', ''), ''),
                              'address': address, 'port': int(room.get('port', 0)),
                              'players': int(room.get('players', 2)), 'members': int(room.get('members', 1))}
    finally:
        probe.close()
    # The same room reached as itself and as this computer: keep one.
    rooms = {}
    for (address, port_), room in found.items():
        rooms.setdefault((room['name'], port_), room)
    return list(rooms.values())


# ----- The host's hub ----------------------------------------------------------------

class _Peer:
    def __init__(self, sock, address):
        self.sock = sock
        self.address = address
        self.frames = Frames(LOBBY_LIMIT)
        self.out = bytearray()
        self.role = None
        self.member = None
        self.slot = None
        self.seen = time.monotonic()


class Hub:
    """The host's room: lobby members, then the players of a game, on one port."""

    def __init__(self, name, game, port=DEFAULT_PORT, version='', upnp=True):
        self.name = clean_name(name)
        self.game = dict(game)
        self.mode = MODES[game['platform']]
        self.version = version
        self.wanted_port = port
        self.port = None
        self.lock = threading.RLock()
        self.members = {0: {'id': 0, 'name': self.name, 'game': self.game, 'rtt': 0, 'host': True}}
        self.peers = {}          # socket -> _Peer
        self.session = None
        self.closed = False
        self.notes = deque(maxlen=20)  # Things to show the host
        self.upnp = PortMapper() if upnp else None
        self.upnp_status = 'Asking your router to open the port…' if upnp else ''
        self.selector = selectors.DefaultSelector()
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._next_member = 1

    # Starting and stopping
    def start(self):
        last = None
        for port in range(self.wanted_port, self.wanted_port + 10):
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
            self.listener, self.port = listener, port
            break
        else:
            raise OSError(f'No free port from {self.wanted_port}: {last}')
        self.listener.setblocking(False)
        self.selector.register(self.listener, selectors.EVENT_READ, 'listen')
        self.selector.register(self._wake_r, selectors.EVENT_READ, 'wake')
        self.discovery = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.discovery.bind(('0.0.0.0', self.port))
            self.discovery.setblocking(False)
            self.selector.register(self.discovery, selectors.EVENT_READ, 'discovery')
        except OSError:
            self.discovery.close()
            self.discovery = None
        threading.Thread(target=self._loop, name='lobby-hub', daemon=True).start()
        if self.upnp is not None:
            threading.Thread(target=self._open_router, name='lobby-upnp', daemon=True).start()
        return self

    def _open_router(self):
        ok = self.upnp.map(self.port, 'TCP')
        with self.lock:
            if ok and self.upnp.external_ip:
                self.upnp_status = 'Your router forwards the port: friends anywhere can join'
            elif ok:
                self.upnp_status = 'Port forwarded, but your internet address is shared (no direct access)'
            else:
                self.upnp_status = (f'Same network only, unless you forward TCP port {self.port} '
                                    'on your router to this computer')

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            for peer in list(self.peers.values()):
                self._queue(peer, json_frame(BYE, {'message': 'The host closed the room'}))
        self._wake()
        if self.upnp is not None:
            threading.Thread(target=self.upnp.unmap, daemon=True).start()

    # What the library shows
    def invite(self):
        """(invite code, where it works) for this room."""
        external = self.upnp.external_ip if self.upnp else None
        if external:
            return invite_code(external, self.port), 'internet'
        return invite_code(local_address(), self.port), 'network'

    def state(self):
        with self.lock:
            members = [{'id': m['id'], 'name': m['name'], 'game': m['game'].get('title', ''),
                        'rtt': round(m.get('rtt', 0) * 1000), 'host': m.get('host', False),
                        'problem': None if m.get('host') else can_play_together(self.game, m['game'])}
                       for m in sorted(self.members.values(), key=lambda m: m['id'])]
            return {'host': self.name, 'game': self.game.get('title', ''), 'game_id': self.game.get('id'),
                    'mode': self.mode, 'players': self.capacity(), 'members': members,
                    'playing': self.session is not None}

    def capacity(self):
        # melonDS's guests also connect to each other directly, which the room's relay can't carry: two players.
        if self.mode in TWO_PLAYERS or self.mode == 'melonds':
            return 2
        return max(2, min(MAX_MEMBERS, int(self.game.get('players', 2))))

    # Starting a game
    def start_game(self):
        """Send every member their seat; returns the host's own online settings. ValueError if it can't start."""
        with self.lock:
            if self.session is not None:
                raise ValueError('A game is already running in this room')
            ready = [m for m in sorted(self.members.values(), key=lambda m: m['id'])
                     if m.get('host') or not can_play_together(self.game, m['game'])]
            if len(ready) < 2:
                raise ValueError('Waiting for someone to join with a game that can play here')
            players = ready[:self.capacity()]
            token = secrets.token_hex(16)
            slots = {m['id']: slot for slot, m in enumerate(players)}
            names = {str(slot): m['name'] for slot, m in enumerate(players)}
            worst = max((m.get('rtt', 0) for m in players), default=0)
            # Inputs take half a round trip to or from the host; between two guests, relayed by the host,
            # up to a whole one. In frames, plus a margin.
            one_way = worst if len(players) > 2 else worst / 2
            delay = max(2, min(10, 2 + int(one_way * 60 + 0.999)))
            self.session = {'token': token, 'slots': slots, 'games': {}, 'queues': {s: [] for s in slots.values()},
                            'left': set(), 'tunnels': {}}
            common = {'mode': self.mode, 'token': token, 'players': len(players), 'delay': delay, 'names': names,
                      'host_game': self.game.get('title', '')}
            if self.mode == 'netpacket':
                common['serial'] = 'mul_poke'
            for member in players[1:]:
                peer = self._peer_of(member['id'])
                if peer is not None:
                    self._queue(peer, json_frame(START, dict(common, slot=slots[member['id']], name=member['name'])))
            for member in self.members.values():
                if member['id'] not in slots and not member.get('host'):
                    peer = self._peer_of(member['id'])
                    if peer is not None:
                        self._queue(peer, json_frame(ERROR, {'message': 'The room is full: watch this time'}))
            self._broadcast_state()
        self._wake()
        return dict(common, slot=0, name=self.name, address=f'127.0.0.1:{self.port}')

    def end_game(self):
        with self.lock:
            if self.session is None:
                return
            for sock in self.session['tunnels'].values():
                self._unregister(sock)
                sock.close()
            for peer in list(self.peers.values()):
                if peer.role == 'game':
                    self._drop(peer)
                elif peer.role == 'lobby':
                    self._queue(peer, json_frame(END, {}))
            self.session = None
            self._broadcast_state()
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
        peer.out += data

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
                        if peer.role == 'lobby':
                            self._queue(peer, frame(PING, struct.pack('!d', now)))
                        # Lobby members answer pings; a game's connection may be quiet (a link cable at rest).
                        if (peer.role == 'lobby' and now - peer.seen > TIMEOUT) or (
                                peer.role is None and now - peer.seen > 10):
                            self._drop(peer)
        with self.lock:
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
        if len(self.peers) >= 4 * MAX_MEMBERS:
            sock.close()
            return
        sock.setblocking(False)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        peer = _Peer(sock, address)
        self.peers[sock] = peer
        self.selector.register(sock, selectors.EVENT_READ, peer)

    def _answer_discovery(self):
        try:
            data, address = self.discovery.recvfrom(512)
        except OSError:
            return
        if data != DISCOVER or self.closed:
            return
        with self.lock:
            answer = {'app': 'retro-pocket', 'protocol': PROTOCOL, 'name': self.name,
                      'game': self.game.get('title', ''), 'port': self.port, 'players': self.capacity(),
                      'members': len(self.members)}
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
        if not data:
            self._drop(peer)
            return
        peer.seen = time.monotonic()
        try:
            messages = peer.frames.feed(data)
        except ValueError:
            self._drop(peer)
            return
        for kind, payload in messages:
            if peer.sock not in self.peers:
                return
            try:
                self._message(peer, kind, payload)
            except (ValueError, KeyError, TypeError, struct.error) as exc:
                self._queue(peer, json_frame(ERROR, {'message': f'Refused: {exc}'}))
                self._drop(peer, flush=True)
                return

    def _write(self, peer):
        try:
            sent = peer.sock.send(peer.out[:1 << 20])
        except BlockingIOError:
            return
        except OSError:
            self._drop(peer)
            return
        del peer.out[:sent]
        if not peer.out and getattr(peer, 'closing', False):
            self._drop(peer)

    def _drop(self, peer, flush=False):
        if flush and peer.out:
            peer.closing = True
            return
        if peer.sock not in self.peers:
            return
        del self.peers[peer.sock]
        self._unregister(peer.sock)
        try:
            peer.sock.close()
        except OSError:
            pass
        if peer.role == 'lobby' and peer.member in self.members:
            member = self.members.pop(peer.member)
            self._note(f"{member['name']} left the room")
            session = self.session
            if session and peer.member in session['slots']:
                slot = session['slots'][peer.member]
                if slot not in session['games']:
                    self._game_left(slot)
                tunnel = session['tunnels'].pop(peer.member, None)
                if tunnel is not None:
                    self._unregister(tunnel)
                    tunnel.close()
            self._broadcast_state()
        elif peer.role == 'game' and self.session is not None and peer.slot is not None:
            if self.session['games'].get(peer.slot) is peer:
                del self.session['games'][peer.slot]
                self._game_left(peer.slot)

    def _unregister(self, sock):
        try:
            self.selector.unregister(sock)
        except (KeyError, ValueError, OSError):
            pass

    def _game_left(self, slot):
        session = self.session
        if session is None or slot in session['left']:
            return
        session['left'].add(slot)
        self._relay(slot, BROADCAST, frame(G_LEFT, bytes((slot,))))

    def _message(self, peer, kind, payload):
        if peer.role is None:
            if kind != HELLO:
                raise ValueError('expected a greeting')
            self._hello(peer, json.loads(payload))
            return
        if peer.role == 'game':
            if kind == G_DATA and len(payload) >= 3:
                self._relay(peer.slot, payload[1], frame(G_DATA, bytes((peer.slot, payload[1])) + payload[2:]))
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

    def _hello(self, peer, hello):
        if hello.get('app') != 'retro-pocket' or int(hello.get('protocol', 0)) != PROTOCOL:
            raise ValueError('not a Retro Pocket of this version')
        role = hello.get('role')
        if role == 'game':
            session = self.session
            if session is None or not secrets.compare_digest(str(hello.get('token', '')), session['token']):
                raise ValueError('no such game')
            slot = int(hello.get('slot', -1))
            if slot not in session['queues'] or slot in session['games'] or slot in session['left']:
                raise ValueError('that seat is taken')
            peer.role, peer.slot = 'game', slot
            peer.frames.limit = 64 * 1024 * 1024  # Machine states
            session['games'][slot] = peer
            for data in session['queues'].pop(slot, []):
                self._queue(peer, data)
            session['queues'][slot] = None  # Connected: no more queueing
            self._relay(slot, BROADCAST, frame(G_JOINED, bytes((slot,))))
            return
        if role != 'lobby':
            raise ValueError('unknown role')
        if len(self.members) >= MAX_MEMBERS:
            raise ValueError('the room is full')
        game = hello.get('game') or {}
        game = {key: game.get(key) for key in GAME_FIELDS}
        game['title'] = clean_name(game.get('title') or '', 'a game', 60)
        game['release'] = clean_name(game.get('release') or '', '', 60) or None
        member_id = self._next_member
        self._next_member += 1
        self.members[member_id] = {'id': member_id, 'name': clean_name(hello.get('name')), 'game': game, 'rtt': 0}
        peer.role, peer.member = 'lobby', member_id
        self._queue(peer, json_frame(WELCOME, {'member': member_id, 'port': self.port}))
        self._note(f"{self.members[member_id]['name']} joined with {game['title']}")
        self._broadcast_state()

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

class Guest:
    """A guest's link to a room: its state, and the game start when the host starts."""

    def __init__(self, address, name, game, version=''):
        self.address = address
        self.name = clean_name(name)
        self.game = {key: game.get(key) for key in GAME_FIELDS}
        self.version = version
        self.state = None
        self.member = None
        self.port = address[1]
        self.started = deque()      # START messages for the library to act on
        self.ended = False
        self.error = ''
        self.closed = False
        self.connected = False
        self.tunnel = None
        self._emulator = None
        self._lock = threading.Lock()
        self.sock = None
        threading.Thread(target=self._run, name='lobby-guest', daemon=True).start()

    def _run(self):
        try:
            sock = socket.create_connection(self.address, timeout=8)
        except OSError as exc:
            self.error = f'Could not reach the room ({exc.strerror or exc})'
            self.closed = True
            return
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(TIMEOUT)
        self.sock = sock
        self.send(json_frame(HELLO, {'app': 'retro-pocket', 'protocol': PROTOCOL, 'role': 'lobby',
                                     'name': self.name, 'version': self.version, 'game': self.game}))
        frames = Frames(64 * 1024 * 1024)
        try:
            while not self.closed:
                data = sock.recv(1 << 16)
                if not data:
                    break
                for kind, payload in frames.feed(data):
                    self._message(kind, payload)
        except socket.timeout:
            self.error = 'The room stopped answering'
        except (OSError, ValueError) as exc:
            if not self.closed:
                self.error = self.error or f'Connection lost ({exc})'
        if not self.error and not self.closed:
            self.error = 'The host closed the room'
        self.closed = True
        self._close_tunnel()

    def _message(self, kind, payload):
        if kind == WELCOME:
            self.member = json.loads(payload).get('member')
            self.connected = True
        elif kind == STATE:
            self.state = json.loads(payload)
        elif kind == PING:
            self.send(frame(PONG, payload))
        elif kind == START:
            self.started.append(json.loads(payload))
        elif kind == END:
            self.ended = True
            self._close_tunnel()
        elif kind in (ERROR, BYE):
            self.error = clean_name(json.loads(payload).get('message', ''), 'The room refused this', 200)
            if kind == BYE:
                self.closed = True
        elif kind == TUNNEL and self.tunnel is not None and self._emulator is not None:
            try:
                self.tunnel.sendto(payload, self._emulator)
            except OSError:
                pass

    def send(self, data):
        if self.sock is None:
            return
        try:
            with self._lock:
                self.sock.sendall(data)
        except OSError as exc:
            self.error = self.error or f'Connection lost ({exc})'
            self.closed = True

    def game_status(self, running, message=''):
        self.send(json_frame(GAME_STATUS, {'running': running, 'message': message}))

    def online_settings(self, start):
        """The settings a started game runs with (handheld_player --online, the backends' online=)."""
        host, _ = self.address
        settings = dict(start, address=f'{host}:{self.port}')
        port = TUNNEL_PORTS.get(start.get('mode'))
        if port is not None:
            if _is_this_computer(host):
                settings['tunnel_port'] = port  # The host's emulator is right here
                settings['connect_address'] = '127.0.0.1'
            else:
                settings['tunnel_port'] = self.open_tunnel(port if start['mode'] == 'melonds' else 0)
                settings['connect_address'] = '127.0.0.1'
        return settings

    def open_tunnel(self, port=0):
        """A UDP port on this computer that reaches the host's emulator. melonDS needs its own port number."""
        self._close_tunnel()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(('127.0.0.1', port))
        except OSError:
            sock.bind(('127.0.0.1', 0))
        self.tunnel = sock
        threading.Thread(target=self._pump_tunnel, args=(sock,), name='lobby-tunnel', daemon=True).start()
        return sock.getsockname()[1]

    def _pump_tunnel(self, sock):
        while not self.closed and self.tunnel is sock:
            try:
                data, source = sock.recvfrom(65536)
            except OSError:
                return
            self._emulator = source
            self.send(frame(TUNNEL, data))

    def _close_tunnel(self):
        tunnel, self.tunnel = self.tunnel, None
        if tunnel is not None:
            try:
                tunnel.close()
            except OSError:
                pass

    def leave(self):
        if not self.closed:
            self.send(frame(BYE))
        self.closed = True
        self._close_tunnel()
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
