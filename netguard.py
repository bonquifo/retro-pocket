"""The network side of online play that players shouldn't have to think about.

In Dolphin NetPlay, melonDS's local wireless and Azahar's rooms, the host's emulator
listens for the other players on every network address, with no password, and has no
setting to listen on 127.0.0.1 only. In a room its players reach it through Retro
Pocket, on 127.0.0.1, so nothing else should reach it. While a game runs:

- Windows: Windows Firewall rules, added once with the player's permission the first
  time they host (setup_windows). Other devices can't reach those UDP ports, for any
  program (Windows Firewall leaves 127.0.0.1 alone, so the room still gets through),
  and friends reach Retro Pocket's own room ports whatever Windows calls the network,
  without Windows asking about Retro Pocket. Blocks Windows made for Retro Pocket
  before (someone chose Cancel when it asked) would beat that, so they go.
- Linux: net_shim.c, preloaded into the emulator (preload), binds those ports to
  127.0.0.1. /proc/net/udp tells whether it worked.
- macOS, and Windows without the rules: guard sockets bound to each of this
  computer's own addresses on those ports take what other devices send to the
  computer's address, so the emulator never sees it. Broadcasts reach every socket on
  a port, the emulator's too: against those only the rules (or Linux's shim) help.
  Windows lets a guard and the emulator share a port in either order; macOS only once
  the emulator has it, so there the guard waits for it.
"""
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

import compat

LINUX = not (compat.WINDOWS or compat.MACOS)
ROOT = Path(__file__).resolve().parent
DOLPHIN, MELONDS, MELONDS_DISCOVERY, AZAHAR = 2626, 7064, 7063, 24872
# Where each room type's emulator listens (UDP): the host's, and a guest's (melonDS hears announcements).
HOST_PORTS = {'dolphin': (DOLPHIN,), 'melonds': (MELONDS, MELONDS_DISCOVERY), 'azahar': (AZAHAR,)}
# A guest's own guard: only macOS needs one (Linux has the shim; on Windows, guard sockets could make
# Windows ask about Retro Pocket mid-join, and the firewall rules cover it).
GUEST_PORTS = {'melonds': (MELONDS_DISCOVERY,)} if compat.MACOS else {}
ROOM_PORTS = (47630, 47639)  # netplay.DEFAULT_PORT and the next nine, which lobby.Hub tries
ALL_PORTS = (DOLPHIN, MELONDS_DISCOVERY, MELONDS, AZAHAR)
EMULATORS = {'dolphin': 'Dolphin', 'melonds': 'melonDS', 'azahar': 'Azahar'}
PORTS_VARIABLE = 'RETRO_POCKET_LOCAL_PORTS'


# ----- This computer's addresses -------------------------------------------------------

def _interface_addresses():
    """IPv4 addresses of the network interfaces (macOS, Linux), asked of the system directly."""
    import fcntl
    request = 0xC0206921 if compat.MACOS else 0x8915  # SIOCGIFADDR
    found = []
    try:
        names = [name for _, name in socket.if_nameindex()]
    except OSError:
        return found
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for name in names:
            try:
                data = fcntl.ioctl(sock.fileno(), request, struct.pack('256s', name.encode()[:15]))
            except OSError:
                continue  # No IPv4 address
            found.append(socket.inet_ntoa(data[20:24]))
    return found


def local_addresses():
    """This computer's own IPv4 addresses on its networks (none of 127.x)."""
    found = set()
    if compat.WINDOWS:
        try:
            found.update(info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
        except OSError:
            pass
    else:
        found.update(_interface_addresses())
    try:  # The one the way out uses
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(('192.0.2.1', 9))
            found.add(probe.getsockname()[0])
    except OSError:
        pass
    addresses = []
    for text in found:
        try:
            address = ipaddress.IPv4Address(text)
        except ValueError:
            continue
        if not (address.is_loopback or address.is_unspecified or address.is_multicast):
            addresses.append(text)
    return sorted(addresses)


# ----- Guard sockets (Windows, macOS) and the Linux check ------------------------------

def _emulator_holds(port):
    """macOS: whether something (the emulator) is bound to every address on ``port``. Doesn't
    stand in its way: a socket that can share a port only finds out, and closes at once."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(('0.0.0.0', port))
        return False
    except OSError:
        return True
    finally:
        probe.close()


def _free_for_emulator(port):
    """Windows: whether a socket like the emulator's (every address, no options) can still bind."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(('0.0.0.0', port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def linux_bindings(port):
    """The local addresses sockets on UDP ``port`` are bound to (Linux's /proc), or None if unreadable."""
    try:
        found = proc_addresses(Path('/proc/net/udp').read_text(), port)
    except OSError:
        return None
    try:
        found |= proc_addresses(Path('/proc/net/udp6').read_text(), port)
    except OSError:
        pass
    return found


def proc_addresses(table, port):
    """The local addresses on ``port`` in a /proc/net/udp or udp6 table."""
    found = set()
    for line in table.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 2 or ':' not in fields[1]:
            continue
        address, _, hex_port = fields[1].partition(':')
        try:
            if int(hex_port, 16) != port or len(address) not in (8, 32):
                continue
            raw = bytes.fromhex(address)
        except ValueError:
            continue
        # The kernel prints each 32-bit word in the machine's (little-endian) order.
        raw = b''.join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
        found.add(str(ipaddress.ip_address(raw)))
    return found


def _loopback(address):
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback


class Guard:
    """Keeps other devices away from the emulator's ports here while a room's game runs."""

    POLL = 1.0       # macOS: how often to look whether the emulator has its port
    REFRESH = 5.0    # How often to look for new addresses (another network joined)

    def __init__(self, ports):
        self.ports = tuple(ports)
        self.kind = 'shim' if LINUX else 'before' if compat.WINDOWS else 'after'
        self.failed = set()        # Ports a guard couldn't share with the emulator here
        self._sockets = {}         # (address, port): socket
        self._held = set()         # macOS: ports the emulator has, so guarded
        self._lock = threading.Lock()
        self._closed = threading.Event()

    def start(self):
        if compat.WINDOWS and _firewall_state == 'on':
            self.kind = 'firewall'  # The rules keep every other device out: nothing to guard
        if self.ports and self.kind not in ('shim', 'firewall'):
            if self.kind == 'before':
                with self._lock:
                    addresses = local_addresses()
                    for port in self.ports:
                        free = _free_for_emulator(port)  # Not if the emulator is already there
                        self._guard(port, addresses)
                        if free and not _free_for_emulator(port):
                            self._unguard(port)  # Never in the emulator's way
                            self.failed.add(port)
            threading.Thread(target=self._run, name='netguard', daemon=True).start()
        return self

    def close(self):
        self._closed.set()
        with self._lock:
            for port in self.ports:
                self._unguard(port)

    def _guard(self, port, addresses):
        for address in addresses:
            if (address, port) in self._sockets:
                continue
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((address, port))
            except OSError:
                sock.close()
                continue
            self._sockets[(address, port)] = sock  # Never read: what lands here just stops here

    def _unguard(self, port):
        for key in [key for key in self._sockets if key[1] == port]:
            self._sockets.pop(key).close()

    def _run(self):
        refreshed = time.monotonic()
        while not self._closed.wait(self.POLL if self.kind == 'after' else self.REFRESH):
            with self._lock:
                if self._closed.is_set():
                    return
                fresh = time.monotonic() - refreshed >= self.REFRESH or self.kind == 'before'
                addresses = local_addresses() if fresh else None
                if fresh:
                    refreshed = time.monotonic()
                for port in self.ports:
                    if port in self.failed:
                        continue
                    if self.kind == 'after':
                        holds = _emulator_holds(port)
                        if holds and port not in self._held:
                            self._held.add(port)
                            self._guard(port, addresses if addresses is not None else local_addresses())
                        elif not holds and port in self._held:
                            self._held.discard(port)
                            self._unguard(port)  # So it can bind again
                        elif holds and addresses is not None:
                            self._guard(port, addresses)
                    elif addresses is not None:
                        self._guard(port, addresses)

    def guarded(self):
        """The ports guards are on now."""
        with self._lock:
            return {port for _, port in self._sockets}

    def state(self):
        """'local' (only this computer can reach the emulator), 'guarded' (other devices can't connect
        the usual way), 'waiting' (the emulator hasn't opened its port yet), 'open' or 'unknown'."""
        if self.kind == 'firewall':
            return 'local'
        if self.kind == 'shim':
            seen = [linux_bindings(port) for port in self.ports]
            if any(found is None for found in seen):
                return 'unknown'
            if any(not _loopback(address) for found in seen for address in found):
                return 'open'
            return 'local' if any(seen) else 'waiting'
        if self.failed:
            return 'open'
        if self.kind == 'after' and not self.guarded():
            return 'waiting'
        return 'guarded'


# ----- Linux: the preloaded library -------------------------------------------------------

_COMPILERS = (Path('/usr/bin/cc'), Path('/usr/bin/gcc'))


def _shim_folders(cache):
    """Folders for the built library whose path LD_PRELOAD can take (no spaces or colons)."""
    candidates = [Path(cache)]
    runtime = os.environ.get('XDG_RUNTIME_DIR')
    if runtime:
        candidates.append(Path(runtime) / 'retro-pocket')
    return [folder for folder in candidates if not any(c in str(folder) for c in ' :')]


def _prebuilt():
    """The Linux build's net_shim.so (built with it, for x86-64), if this computer can load it."""
    path = ROOT / 'net_shim.so'
    return path if path.is_file() and platform.machine().lower() in ('x86_64', 'amd64') else None


def linux_shim(cache):
    """The built net_shim library to preload (Linux), or None if there's none and no compiler."""
    source = ROOT / 'net_shim.c'
    try:
        name = f'net-shim-{hashlib.sha256(source.read_bytes()).hexdigest()[:16]}.so'
    except OSError:
        return None
    folders = _shim_folders(cache)
    for folder in folders:
        target = folder / name
        if target.is_file() and not target.is_symlink():
            return target
    if not folders:
        return None
    folder = folders[0]
    prebuilt = _prebuilt()
    compiler = next((c for c in _COMPILERS if c.is_file() and os.access(c, os.X_OK)), None)
    if prebuilt is None and compiler is None:
        return None
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as temporary:
            built = Path(temporary) / 'shim.so'
            if prebuilt is not None:
                shutil.copyfile(prebuilt, built)
            else:
                result = subprocess.run([compiler, '-shared', '-fPIC', '-O2', '-o', built, source],
                                        stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
                                        env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
                if result.returncode or not built.is_file():
                    print('Could not build the network helper:\n' + result.stderr.decode(errors='replace'),
                          file=sys.stderr)
                    return None
            built.chmod(0o500)
            os.replace(built, folder / name)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f'Could not set up the network helper: {exc}', file=sys.stderr)
        return None
    return folder / name


def preload(online, cache):
    """Linux, in a room whose emulator plays over the network: make that emulator (started from
    this process after this) listen on 127.0.0.1 only. Returns whether it's set up."""
    ports = HOST_PORTS.get((online or {}).get('mode'))
    if not LINUX or not ports:
        return False
    shim = linux_shim(cache)
    if shim is None:
        print('Warning: no network helper; the emulator also listens on your network', file=sys.stderr)
        return False
    os.environ[PORTS_VARIABLE] = ','.join(str(port) for port in ports)
    os.environ['LD_PRELOAD'] = ' '.join(filter(None, (str(shim), os.environ.get('LD_PRELOAD', ''))))
    return True


# ----- Windows: the firewall rules -----------------------------------------------------------

RULE_IN = 'RetroPocket-EmulatorPorts-In'
RULE_OUT = 'RetroPocket-MelonDSAnnouncements-Out'
RULE_ROOMS = 'RetroPocket-Rooms-'  # + TCP or UDP + this program's digest: each copy of Retro Pocket has its own
RULE_EMULATOR = 'RetroPocket-Emulator-'  # + the emulator program's digest
RULE_GAMES = 'RetroPocket-Game-'  # + the saves folder's digest + a number: a game's own copy of its emulator
# A rule naming a program keeps Windows from stopping its game to ask about it, and other devices from
# it on any port. Dolphin runs from where Retro Pocket put it; melonDS and Azahar run from a copy in each
# game's save folder, which Windows knows as a program of its own (game_programs).
EMULATOR_PROGRAMS = (Path('dolphin') / 'Dolphin.exe',)
COMMAND_LIMIT = 30000  # Characters: Windows takes 32767 on a command line
_firewall_state = None             # The last firewall_state(), for guards


def program():
    """The program this process runs as (Windows): what Windows Firewall knows it by. A venv's
    python.exe starts the real one, which sys.executable doesn't name."""
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetModuleFileNameW(None, buffer, len(buffer))
    return buffer.value[:length] if length else sys.executable


def _digest(path):
    return hashlib.sha256(str(path).lower().encode('utf-8')).hexdigest()[:12]


def _rooms_rule(protocol, path):
    return f'{RULE_ROOMS}{protocol}-{_digest(path)}'


def _emulator_rules(emulators=None):
    """PowerShell lines adding a rule for each of Retro Pocket's emulators that is here."""
    lines = []
    for relative in EMULATOR_PROGRAMS:
        path = (emulators or compat.EMULATORS) / relative
        if not path.is_file():
            continue
        name = _quoted(RULE_EMULATOR + _digest(path))
        lines.append(f'Remove-NetFirewallRule -Name {name} -ErrorAction SilentlyContinue')
        lines.append(f"New-NetFirewallRule -Name {name} -Group 'Retro Pocket' -Direction Inbound -Action Block "
                     f"-Program {_quoted(path)} -Profile Any -DisplayName "
                     f"{_quoted(f'Retro Pocket: {path.stem} plays online only through rooms')} | Out-Null")
    return '\n'.join(lines)


def _game_rules(saves, programs):
    """PowerShell replacing the rules for the games' own emulator copies (``programs``, in ``saves``)."""
    saves = Path(saves).resolve()
    relative = []
    for path in programs:
        try:
            relative.append(str(Path(path).relative_to(saves)))
        except ValueError:
            continue  # Not a game's copy: only those under the saves folder get rules here
    prefix = f'{RULE_GAMES}{_digest(saves)}-'
    lines = [f'$saves = {_quoted(saves)}',
             "Get-NetFirewallRule -Group 'Retro Pocket' -ErrorAction SilentlyContinue |",
             f'  Where-Object {{ $_.Name -like {_quoted(prefix + "*")} }} | Remove-NetFirewallRule',
             '$number = 0',
             f"foreach ($relative in @({','.join(_quoted(path) for path in relative)})) {{",
             '  $number++',
             '  $path = Join-Path $saves $relative',
             f"  New-NetFirewallRule -Name ({_quoted(prefix)} + $number) -Group 'Retro Pocket' -Direction Inbound "
             "-Action Block -Program $path -Profile Any -DisplayName ('Retro Pocket: ' + "
             "[IO.Path]::GetFileNameWithoutExtension($path) + ' plays online only through rooms') | Out-Null",
             '}']
    return '\n'.join(lines)


def game_programs(saves, games):
    """Windows: the program each of ``games`` (those that play online) runs as, if its emulator runs
    from a copy in the game's save folder (compat.private_install): melonDS for DS games, Azahar for 3DS."""
    import azahar_backend
    import ds
    finders = {'NDS': ds.windows_program, '3DS': azahar_backend.windows_program}
    programs = []
    for game in games:
        finder = finders.get(game.get('platform'))
        if finder is None:
            continue
        try:
            path = finder(Path(saves) / game['id'], game['id'])
        except (OSError, ValueError, KeyError):
            continue  # Its emulator isn't installed, or the game's entry is odd
        if path is not None:
            programs.append(path)
    return programs


def _quoted(text):
    """A PowerShell string literal."""
    return "'" + str(text).replace("'", "''") + "'"


def _powershell():
    root = os.environ.get('SystemRoot') or r'C:\Windows'
    return Path(root) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'


def _encoded(script):
    return base64.b64encode(script.encode('utf-16-le')).decode('ascii')


_STATUS_SCRIPT = r'''
$ErrorActionPreference = 'SilentlyContinue'
$rule = Get-NetFirewallRule -PolicyStore ActiveStore -Name %(in)s
$ports = @()
if ($rule) { $ports = @(($rule | Get-NetFirewallPortFilter).LocalPort | ForEach-Object { [string]$_ }) }
$rooms = @(Get-NetFirewallRule -PolicyStore ActiveStore -Name %(tcp)s,%(udp)s |
           Where-Object { [string]$_.Enabled -eq 'True' -and [string]$_.Action -eq 'Allow' }).Count
$blocked = @(Get-NetFirewallApplicationFilter -PolicyStore ActiveStore -Program %(program)s | Get-NetFirewallRule |
             Where-Object { [string]$_.Enabled -eq 'True' -and [string]$_.Action -eq 'Block' -and
                            [string]$_.Direction -eq 'Inbound' }).Count
$active = @(Get-NetConnectionProfile | ForEach-Object { [string]$_.NetworkCategory })
$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore | ForEach-Object { [string]$_.Name + '=' + [string]$_.Enabled })
[pscustomobject]@{ enabled = [string]$rule.Enabled; action = [string]$rule.Action; ports = $ports;
                   rooms = $rooms; blocked = $blocked; active = $active; profiles = $profiles } | ConvertTo-Json -Compress
'''

_SETUP_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$program = %(program)s
Remove-NetFirewallRule -Name %(in)s,%(out)s,%(tcp)s,%(udp)s -ErrorAction SilentlyContinue
# Answers to Windows's own question about Retro Pocket ("Cancel", or a network type left unticked)
# block it, and a block beats any allow.
Get-NetFirewallApplicationFilter -Program $program -ErrorAction SilentlyContinue | Get-NetFirewallRule |
  Where-Object { [string]$_.Direction -eq 'Inbound' -and [string]$_.Action -eq 'Block' } | Remove-NetFirewallRule
New-NetFirewallRule -Name %(tcp)s -Group 'Retro Pocket' -Direction Inbound -Action Allow -Program $program `
  -Protocol TCP -LocalPort %(rooms)s -Profile Any -DisplayName 'Retro Pocket: friends can join your rooms' `
  -Description 'Players with your invite code connect to rooms you host on these ports.' | Out-Null
New-NetFirewallRule -Name %(udp)s -Group 'Retro Pocket' -Direction Inbound -Action Allow -Program $program `
  -Protocol UDP -LocalPort %(rooms)s -Profile Any -DisplayName 'Retro Pocket: rooms on your network' `
  -Description 'Retro Pocket on other computers here can list rooms you host (joining still takes the invite code).' | Out-Null
New-NetFirewallRule -Name %(in)s -Group 'Retro Pocket' -Direction Inbound -Action Block -Protocol UDP `
  -LocalPort %(ports)s -Profile Any `
  -DisplayName 'Retro Pocket: emulator network play stays on this computer' `
  -Description 'Other devices cannot reach Dolphin NetPlay, melonDS or Azahar here: Retro Pocket rooms carry their traffic.' | Out-Null
New-NetFirewallRule -Name %(out)s -Group 'Retro Pocket' -Direction Outbound -Action Block -Protocol UDP `
  -RemotePort %(discovery)s -Profile Any `
  -DisplayName 'Retro Pocket: melonDS games are not announced on the network' `
  -Description 'melonDS announces the games it hosts to every device on the network; Retro Pocket rooms do not need that.' | Out-Null
%(emulators)s
%(games)s
'''


def _script(template, path, emulators=None, saves=None, programs=()):
    setup = template is _SETUP_SCRIPT
    return template % {
        'emulators': _emulator_rules(emulators) if setup else '',
        'games': _game_rules(saves, programs) if setup and saves is not None and programs else '',
        'program': _quoted(path), 'in': _quoted(RULE_IN), 'out': _quoted(RULE_OUT),
        'tcp': _quoted(_rooms_rule('TCP', path)), 'udp': _quoted(_rooms_rule('UDP', path)),
        'rooms': f'{ROOM_PORTS[0]}-{ROOM_PORTS[1]}', 'ports': ','.join(str(p) for p in ALL_PORTS),
        'discovery': MELONDS_DISCOVERY}


def firewall_state(path=None):
    """Windows: 'on' (the rules are in place for this copy of Retro Pocket), 'missing' (setup_windows
    would help), 'off' (Windows Firewall is off on the networks this computer is on: nothing to set
    up) or None (couldn't tell, or not Windows)."""
    global _firewall_state
    if not compat.WINDOWS:
        return None
    try:
        result = subprocess.run([str(_powershell()), '-NoProfile', '-NonInteractive', '-EncodedCommand',
                                 _encoded(_script(_STATUS_SCRIPT, path or program()))], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=30,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        data = json.loads(result.stdout.decode('utf-8', 'replace') or 'null')
    except (OSError, ValueError, subprocess.SubprocessError):
        data = None
    _firewall_state = read_state(data)
    return _firewall_state


def read_state(data):
    """firewall_state's answer from what the status script found."""
    if not isinstance(data, dict):
        return None
    profiles = dict(entry.split('=', 1) for entry in data.get('profiles') or () if '=' in str(entry))
    names = {'DomainAuthenticated': 'Domain', 'Private': 'Private', 'Public': 'Public'}
    active = [names.get(str(category), str(category)) for category in data.get('active') or ()] or list(profiles)
    if any(profiles.get(name) != 'True' for name in active):
        return 'off'
    ports = {str(port) for port in data.get('ports') or ()}
    emulators = (data.get('enabled') == 'True' and data.get('action') == 'Block'
                 and {str(port) for port in ALL_PORTS} <= ports)
    rooms = data.get('rooms') == 2 and not data.get('blocked')
    return 'on' if emulators and rooms else 'missing'


DECLINED = "Windows wasn't allowed to set up online play"


def setup_parameters(path=None, saves=None, programs=()):
    """PowerShell's command line for setup_windows, with as many of the games' ``programs`` as fit."""
    programs = list(programs)
    while True:
        parameters = ('-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand '
                      + _encoded(_script(_SETUP_SCRIPT, path or program(), saves=saves, programs=programs)))
        if len(parameters) + len(str(_powershell())) < COMMAND_LIMIT or not programs:
            return parameters, len(programs)
        programs = programs[:len(programs) * 3 // 4]  # Games past these: Windows may ask about them once


def setup_windows(path=None, timeout=120, saves=None, programs=()):
    """Windows: add the rules (Windows asks the player for permission first). ``programs`` are the
    games' own emulator copies in ``saves`` (game_programs). Returns None when done, else what went
    wrong, for the player."""
    import _win32
    parameters, count = setup_parameters(path, saves, programs)
    try:
        code = _win32.run_elevated(_powershell(), parameters, timeout + count)  # A rule takes a moment
    except OSError as exc:
        return f"Windows couldn't finish setting up online play ({exc})"
    if code is None:
        return DECLINED
    if code != 0:
        return f"Windows couldn't finish setting up online play (error {code})"
    return None


class Firewall:
    """Windows Firewall's part, looked up in the background (it takes a second or two)."""

    def __init__(self):
        self.state = None if compat.WINDOWS else 'none'
        self.busy = False
        self.asked = False      # Setup has run, or been turned down, while this panel was open
        self.message = ''

    def refresh(self):
        if compat.WINDOWS and not self.busy:
            self.busy = True
            threading.Thread(target=self._refresh, name='netguard-firewall', daemon=True).start()
        return self

    def _refresh(self):
        try:
            self.state = firewall_state()
        finally:
            self.busy = False

    def needed(self):
        """Whether setting up would help: Windows, and the rules aren't all there."""
        return compat.WINDOWS and self.state == 'missing'

    def setup(self, saves=None, games=()):
        """Ask Windows to set up online play; ``games`` (in the library's ``saves`` folder) are those
        that play online, whose own emulator copies get rules too."""
        if not compat.WINDOWS or self.busy:
            return
        self.busy = True
        self.asked = True

        def work():
            try:
                programs = game_programs(saves, games) if saves is not None else ()
                problem = setup_windows(saves=saves, programs=programs)
                self.message = '' if problem in (None, DECLINED) else problem  # A no shows in the room
                self.state = firewall_state()
            finally:
                self.busy = False
        threading.Thread(target=work, name='netguard-firewall-setup', daemon=True).start()


def shim_available():
    """Linux: whether the network helper can be had (the build's copy, or a compiler to make it)."""
    return (ROOT / 'net_shim.c').is_file() and (
        _prebuilt() is not None or any(c.is_file() and os.access(c, os.X_OK) for c in _COMPILERS))


def problem(mode, guard, firewall):
    """What the host should know about how reachable and private their room is: (text, whether
    setting Windows up would fix it), or None. Silent when all is well, and about what only a
    determined device on the same network could still do (macOS's guards, Windows's before setup)."""
    if firewall is not None and firewall.needed() and firewall.asked:
        return ("Windows didn't let Retro Pocket set up online play, so friends may not be able to "
                'join this room.', True)
    emulator = EMULATORS.get(mode)
    if emulator is None:
        return None
    state = guard.state() if guard is not None else None
    if state == 'open' or (LINUX and state is None and not shim_available()):
        return f'Other devices on your network could connect to {emulator} while you play.', False
    return None
