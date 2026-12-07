"""Launch the Azahar Qt frontend (Linux, macOS or Windows) on a verified, staged 3DS image."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata

import compat
from controls import C_KEYS, DPAD_KEYS, LAYOUT, qt_keycode


_EXECUTABLE_ENV = 'RETRO_POCKET_AZAHAR'
_ROM_SUFFIXES = {'.cci', '.3ds', '.3dsx'}
# Fixed install locations only; never search PATH (a ROM folder may be on it).
if compat.MACOS:
    _INSTALLED_EXECUTABLES = tuple(folder / 'Azahar.app'
                                   for folder in (compat.EMULATORS / 'azahar', *compat.applications()))
    _INSTALL_HINT = 'run setup.command'
elif compat.WINDOWS:
    _INSTALLED_EXECUTABLES = (
        compat.EMULATORS / 'azahar' / 'azahar.exe',
        *(root / 'Azahar' / 'azahar.exe' for root in compat.program_files()),
    )
    _INSTALL_HINT = 'run setup.cmd'
else:
    _INSTALLED_EXECUTABLES = (
        compat.EMULATORS / 'azahar' / 'azahar.AppImage',  # setup.sh
        Path('/usr/bin/azahar'),
        Path('/usr/games/azahar'),
        Path('/usr/local/bin/azahar'),
        Path.home() / 'Applications' / 'azahar.AppImage',
        Path.home() / '.local' / 'bin' / 'azahar',
    )
    _INSTALL_HINT = 'save azahar.AppImage to ~/Applications'


_CONTROLS_MARKER = '.retro-pocket-controls'
# Gen 6-7 games walk with the circle pad (Sun/Moon ignore the D-pad), so the
# arrows drive it; the D-pad keeps Azahar's T/F/G/H and the C-stick I/J/K/L.
_BUTTONS = {'a': 'a', 'b': 'b', 'x': 'x', 'y': 'y', 'l': 'l', 'r': 'r', 'zl': 'zl', 'zr': 'zr',
            'start': 'start', 'select': 'select'}
_EXTRA_KEYS = DPAD_KEYS
# What the per-game Windows copy needs from an Azahar folder: the program, its
# libraries, Qt's path file and Qt's plugins.
_PROGRAM_FILES = ('*.exe', '*.dll', 'qt.conf', 'plugins/**/*.dll')


def _param(**values):
    """Encode a Citra/Azahar ParamPackage (':' -> $0, ',' -> $1, '$' -> $2)."""
    def escape(text):
        return str(text).replace('$', '$2').replace(':', '$0').replace(',', '$1')
    return ','.join(f'{escape(k)}:{escape(v)}' for k, v in sorted(values.items()))


def _key(key):
    return _param(code=qt_keycode(key), engine='keyboard')


def _stick(up, down, left, right):
    return _param(engine='analog_from_button', up=_key(up), down=_key(down), left=_key(left),
                  right=_key(right), modifier=_key('d'), modifier_scale='0.500000')


def _control_settings():
    settings = {f'button_{name}': _key(LAYOUT[button]) for name, button in _BUTTONS.items()}
    settings.update({f'button_{name}': _key(key) for name, key in _EXTRA_KEYS.items()})
    settings['circle_pad'] = _stick(*(LAYOUT[d] for d in ('up', 'down', 'left', 'right')))
    settings['c_stick'] = _stick(*(C_KEYS[d] for d in ('up', 'down', 'left', 'right')))
    return {f'profiles\\1\\{name}': value for name, value in settings.items()}


def _set_section(text, header, settings, keep=None):
    """Set ``settings`` in one section of a Qt ini, marked as chosen (not defaults), leaving every other line alone.

    ``keep`` may add lines to the section's remaining ones.
    """
    lines = text.splitlines()
    try:
        start = lines.index(f'[{header}]') + 1
    except ValueError:
        if lines and lines[-1]:
            lines.append('')
        lines.append(f'[{header}]')
        start = len(lines)
    end = next((i for i in range(start, len(lines)) if lines[i].startswith('[')), len(lines))
    while end > start and not lines[end - 1].strip():
        end -= 1
    names = set(settings) | {f'{name}\\default' for name in settings}
    section = [line for line in lines[start:end] if line.partition('=')[0] not in names]
    if keep is not None:
        section = keep(section)
    for name, value in settings.items():
        section += [f'{name}="{value}"', f'{name}\\default=false']
    return '\n'.join(lines[:start] + section + lines[end:]) + '\n'


def _apply_controls(text):
    """Set the first input profile in a Qt ini, leaving every other line alone."""
    def one_profile(section):
        if not any(line.startswith('profiles\\size=') for line in section):
            section.append('profiles\\size=1')
        return section
    return _set_section(text, 'Controls', _control_settings(), one_profile)


ROOM_PORT = 24872  # Azahar's multiplayer rooms (UDP); lobby.TUNNEL_PORTS
ROOM_NAME = 'Retro Pocket room'  # Azahar refuses to host under another name than 4 to 20 of A-Z, 0-9, ._- and spaces


def multiplayer_settings(online):
    """Azahar's Multiplayer dialogs, filled in from the lobby: the host's Host Room, a guest's Direct Connect.
    Azahar keeps them in its [UI] section, as Multiplayer\\ keys (its QtConfig::ReadMultiplayerValues).
    It has no setting for the player's name: Retro Pocket's build takes it from room_environment."""
    return {f'Multiplayer\\{key}': value for key, value in (
        ('ip', online.get('connect_address', '127.0.0.1')), ('port', str(online.get('tunnel_port', ROOM_PORT))),
        ('room_name', ROOM_NAME), ('room_port', str(ROOM_PORT)),
        ('host_type', '1'),  # Unlisted: friends join with the address, not the public room list
        ('max_player', str(max(2, min(16, int(online.get('players', 2)))))))}


def _drop_section(text, header):
    """``text`` (a Qt ini) without the section ``header``."""
    lines = text.splitlines()
    try:
        start = lines.index(f'[{header}]')
    except ValueError:
        return text
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith('[')), len(lines))
    return '\n'.join(lines[:start] + lines[end:]) + '\n'


def room_nickname(online) -> str:
    """The player's name in an Azahar room: one Azahar's rooms take (4 to 20 letters, digits, spaces,
    '.', '_' or '-') and no one else in the room has, as it starts with the player's seat."""
    plain = unicodedata.normalize('NFKD', str(online.get('name') or ''))  # Zoë: Zoe
    name = ' '.join(re.sub(r'[^A-Za-z0-9._ -]', '', plain).split()) or 'Player'
    return f"P{int(online.get('slot', 0)) + 1} {name}"[:20].rstrip()


_ROOM_VARIABLES = ('RETRO_POCKET_ROOM', 'RETRO_POCKET_NICKNAME')


def room_environment(online) -> dict:
    """What tells Retro Pocket's build of Azahar (tools/patches/azahar-2127.0.1.patch) to host or join
    the room by itself, instead of the player using its Multiplayer menu: the host hosts the room its
    settings describe, a guest joins it. Azahar's official builds ignore it."""
    if not online or online.get('mode') != 'azahar':
        return {}
    return {'RETRO_POCKET_ROOM': 'host' if int(online.get('slot', 0)) == 0 else 'join',
            'RETRO_POCKET_NICKNAME': room_nickname(online)}


def _environment(base, online):
    """``base`` (an environment) for this launch: a room only when it asks for one. RETRO_POCKET tells
    Retro Pocket's build of Azahar for macOS that Retro Pocket started it, not a terminal, so it doesn't
    first wait for a click on its warning about that."""
    env = {key: value for key, value in base.items() if key not in _ROOM_VARIABLES}
    env.update(room_environment(online), RETRO_POCKET='1')
    return env


def _apply_online(profile: Path, online) -> None:
    ini = config_file(profile)
    if ini.is_symlink():
        raise ValueError('Azahar config must not be a symlink')
    try:
        text = ini.read_text(encoding='utf-8')
    except FileNotFoundError:
        text = ''
    ini.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=ini.parent, delete=False) as output:
        # Earlier versions wrote a [Multiplayer] section of their own, which Azahar never read
        output.write(_set_section(_drop_section(text, 'Multiplayer'), 'UI', multiplayer_settings(online)))
    os.replace(output.name, ini)


def _portable():
    """Whether Azahar runs in portable mode: a ``user`` folder holds everything.

    Windows: beside the per-game copy of azahar.exe. macOS: in its working
    directory, the profile, which holds the per-game copy of Azahar.app.
    Linux uses the XDG directories set at launch.
    """
    return compat.WINDOWS or compat.MACOS


def user_directory(profile: Path) -> Path:
    """Where Azahar keeps a profile's settings, saves and extra data."""
    return profile / 'user' if _portable() else profile


def config_file(profile: Path) -> Path:
    if _portable():
        return user_directory(profile) / 'config' / 'qt-config.ini'
    return profile / 'config' / 'azahar-emu' / 'qt-config.ini'


def _seed_controls(profile: Path) -> None:
    """Apply the shared layout once per profile; later remaps in Azahar are kept."""
    marker = profile / _CONTROLS_MARKER
    if os.path.lexists(marker):
        return
    ini = config_file(profile)
    config = ini.parent
    config.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ini.is_symlink():
        raise ValueError('Azahar config must not be a symlink')
    try:
        text = ini.read_text(encoding='utf-8')
    except FileNotFoundError:
        text = ''
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=config, delete=False) as output:
        output.write(_apply_controls(text))
    os.replace(output.name, ini)
    marker.touch(mode=0o600)


# Where Azahar for macOS kept every game's saves before Retro Pocket gave each game its own copy
_MAC_SHARED = Path.home() / 'Library' / 'Application Support' / 'Azahar'
_SAVE_FOLDERS = ('sdmc', 'nand', 'sysdata')  # Game saves and extra data; the system's; its extra files


def _carry_over_saves(user: Path, shared: Path) -> None:
    """Copy the saves Azahar kept in ``shared`` for every game into a game's ``user`` folder, the
    first time it starts with one of its own (no sdmc or nand in it yet). ``shared`` is only read."""
    if any(os.path.lexists(user / name) for name in ('sdmc', 'nand')):
        return
    for name in _SAVE_FOLDERS:
        source, target = shared / name, user / name
        if not source.is_dir() or os.path.lexists(target):
            continue
        temporary = user / f'.{name}.{os.getpid()}.copy'
        shutil.rmtree(temporary, ignore_errors=True)
        try:
            shutil.copytree(source, temporary, symlinks=True)
            os.replace(temporary, target)
        finally:
            shutil.rmtree(temporary, ignore_errors=True)


def _find_executable() -> Path:
    override = os.environ.get(_EXECUTABLE_ENV)
    if override is not None:
        executable = compat.app_executable(override)
        if compat.is_executable(executable):
            return executable
        raise FileNotFoundError(f'{_EXECUTABLE_ENV} must name a trusted absolute Azahar executable')
    for candidate in _INSTALLED_EXECUTABLES:
        executable = compat.app_executable(candidate)
        if compat.is_executable(executable):
            return executable
    raise FileNotFoundError(f'Azahar not found; {_INSTALL_HINT} or set {_EXECUTABLE_ENV}')


def _program_files(executable: Path):
    """The Azahar program files to link into a per-game copy, as (relative name, path)."""
    folder = executable.parent
    found = {executable.name: executable}
    for pattern in _PROGRAM_FILES:
        for path in folder.glob(pattern):
            if path.is_file() and not path.is_symlink():
                found.setdefault(path.relative_to(folder).as_posix(), path)
    return sorted(found.items())


def windows_program(save_dir: Path, game_id: str) -> Path:
    """The program a 3DS game runs as on Windows: its own copy of Azahar (launch)."""
    return save_dir.resolve() / 'azahar' / game_id / _find_executable().name


def launch(rom: Path, game_id: str, save_dir: Path, online=None) -> subprocess.Popen:
    """Launch an already verified local image and return the emulator process.

    The caller keeps the ROM available while it is running and reaps the
    child. Reuse the same save root and game ID to retain the profile (system
    save data, extdata and settings) across launches. ``online`` (from the
    lobby) fills in Azahar's Host Room and Direct Connect dialogs.
    """
    if not isinstance(game_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', game_id):
        raise ValueError('Invalid Nintendo 3DS game ID')

    executable = _find_executable()

    rom = rom.resolve()
    if not rom.is_file():
        raise FileNotFoundError(f'ROM is not a regular file: {rom}')
    if rom.suffix.lower() not in _ROM_SUFFIXES:
        raise ValueError('Unsupported ROM format; use a supported .cci, .3ds or .3dsx image')

    namespace = save_dir.resolve() / 'azahar'
    profile = namespace / game_id
    if compat.MACOS:
        # Azahar for macOS uses a "user" folder in its working directory
        # (portable mode), else ~/Library/Application Support/Azahar for every
        # game. It starts by going to the folder its Azahar.app is in, so each
        # game runs a linked copy of Azahar.app inside its profile.
        user = user_directory(profile)
        if any(compat.is_link(path) for path in (namespace, profile, user, user / 'config')):
            raise ValueError('Azahar profile roots must not be symlinks')
        user.mkdir(mode=0o700, parents=True, exist_ok=True)
        bundle = compat.bundle_of(executable)
        if bundle is not None:
            files, links = compat.bundle_files(bundle)
            compat.private_install(files, profile, links=links)
            executable = profile / executable.relative_to(bundle.parent)
        _carry_over_saves(user, _MAC_SHARED)
        _seed_controls(profile)
        if online:
            _apply_online(profile, online)
        return compat.popen([executable, rom], cwd=profile, env=_environment(os.environ, online))
    if compat.WINDOWS:
        # Azahar for Windows has no option for its user folder: it uses a "user"
        # folder beside azahar.exe (portable mode), else %APPDATA%\Azahar for
        # every game. Each game runs a linked copy of Azahar inside its profile.
        user = user_directory(profile)
        roots = [namespace, profile, user, user / 'config']
        if any(compat.is_link(path) for path in roots):
            raise ValueError('Azahar profile roots must not be symlinks')
        user.mkdir(mode=0o700, parents=True, exist_ok=True)
        compat.private_install(_program_files(executable), profile)
        _seed_controls(profile)
        if online:
            _apply_online(profile, online)
        return compat.popen([profile / executable.name, rom], cwd=profile, env=_environment(os.environ, online))

    env = _environment(os.environ, online)
    roots = [namespace, profile, profile / 'user']  # Linux portable mode precedes XDG.
    for kind in ('DATA', 'CONFIG', 'CACHE'):
        directory = profile / kind.lower()
        env[f'XDG_{kind}_HOME'] = str(directory)
        roots.extend((directory, directory / 'azahar-emu'))
    if any(path.is_symlink() for path in roots):
        raise ValueError('Azahar profile roots must not be symlinks')
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    _seed_controls(profile)
    if online:
        _apply_online(profile, online)
    if executable.suffix == '.AppImage':
        env = compat.appimage_env(env)
    return subprocess.Popen([executable, rom], cwd=profile, env=env)
