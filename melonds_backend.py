"""Start melonDS (the Nintendo DS emulator) for one game, with its own settings.

ds.py verifies and stages the ROM, then calls start(). melonDS keeps its
settings (melonDS.toml) in a "portable" folder beside its program, or beside
melonDS.app on macOS, else in one folder for every game. Each game therefore
runs its own copy of melonDS, made of hard links, inside its save folder:

    saves/<game>/<game>.nds           the verified ROM (placed by the worker)
    saves/<game>/<game>.sav           the cartridge save, written by melonDS
    saves/<game>/melonds/melonDS.app  the game's linked copy of melonDS
    saves/<game>/melonds/portable/    its settings
    saves/<game>/<game>.mch           in a Nintendo WFC room: the cheat pointing
                                      the game's online play at Retro Pocket (wfc.py)
"""
import os
from pathlib import Path
import subprocess

import compat
from controls import LAYOUT, qt_keycode
import wfc

# melonDS 1.1 ships with no keyboard mapping at all. Its buttons, in its own
# names, take the shared layout (controls.LAYOUT).
_BUTTONS = {'A': 'a', 'B': 'b', 'X': 'x', 'Y': 'y', 'L': 'l', 'R': 'r', 'Start': 'start', 'Select': 'select',
            'Up': 'up', 'Down': 'down', 'Left': 'left', 'Right': 'right'}
_ARROWS = {'up', 'down', 'left', 'right'}
_KEYPAD_MODIFIER = 0x20000000  # Qt sets it on arrow keys on macOS, and melonDS keeps it in the key
_RIGHT_MODIFIER = 1 << 31       # melonDS's mark for the right-hand Shift, Ctrl or Alt key
_SETTINGS = 'melonDS.toml'


def key_value(key, macos=None):
    """The number melonDS stores for a controls.LAYOUT key name."""
    macos = compat.MACOS if macos is None else macos
    value = qt_keycode(key)
    if key == 'right shift':
        value |= _RIGHT_MODIFIER
    elif key in _ARROWS and macos:
        value |= _KEYPAD_MODIFIER
    return value - (1 << 32) if value >= 1 << 31 else value  # A signed 32-bit int, as melonDS writes it


def settings_text(macos=None):
    """A first melonDS.toml: the keyboard layout for the first emulator instance.

    [Instance0] comes first: melonDS can't write its settings back (and stops
    when it opens a game) if that table only exists through [Instance0.Keyboard].
    """
    lines = ['[Instance0]', '[Instance0.Keyboard]']
    lines += [f'{name} = {key_value(LAYOUT[button], macos)}' for name, button in _BUTTONS.items()]
    return '\n'.join(lines) + '\n'


def _program_files(executable: Path):
    """The files making up melonDS: its app bundle on macOS, else the program alone."""
    bundle = compat.bundle_of(executable)
    if bundle is None:
        return [(executable.name, executable)], Path(executable.name)
    files = sorted((path.relative_to(bundle.parent).as_posix(), path) for path in bundle.rglob('*')
                   if path.is_file() and not path.is_symlink())
    return files, executable.relative_to(bundle.parent)


def profile_folder(directory: Path) -> Path:
    return directory / 'melonds'


def program_copy(executable: Path, directory: Path) -> Path:
    """The game's own copy of melonDS that start() runs on Windows and macOS (Windows Firewall knows
    each copy as a program of its own)."""
    return profile_folder(directory) / _program_files(executable)[1]


def _toml_string(text):
    return '"' + ''.join(c for c in text if c.isprintable() and c not in '"\\')[:20] + '"'


def online_settings(online) -> dict:
    """melonDS.toml values for local wireless play: the player's name and the room size."""
    return {'LAN': {'PlayerName': _toml_string(online.get('name', 'Player') or 'Player'),
                    'HostNumPlayers': str(max(2, min(16, int(online.get('players', 2)))))}}


def lan_environment(online) -> dict:
    """What tells Retro Pocket's build of melonDS (tools/patches/melonds-1.1.patch) to host or join the
    room's local wireless play by itself, instead of the player using its Multiplayer menu: the host
    hosts, a guest joins through its connection to the room. melonDS's own builds ignore it."""
    if not online or online.get('mode') != 'melonds':
        return {}
    if int(online.get('slot', 0)) == 0:
        return {'RETRO_POCKET_LAN': 'host'}
    return {'RETRO_POCKET_LAN': 'join', 'RETRO_POCKET_LAN_HOST': str(online.get('connect_address') or '127.0.0.1')}


def _environment(base, online):
    """``base`` (an environment) for this launch: wireless play only when the room asks for it."""
    env = {key: value for key, value in base.items() if not key.startswith('RETRO_POCKET_LAN')}
    env.update(lan_environment(online))
    return env


def wfc_cheats(staged: Path, online) -> dict:
    """In a Nintendo WFC room, write the cheat that points the game at Retro Pocket where melonDS
    reads it (beside the ROM); otherwise remove ours. Returns the melonDS.toml values to set."""
    path = staged.with_suffix('.mch')
    if online and online.get('mode') == 'wfc':
        with staged.open('rb') as rom:
            rom.seek(12)
            text = wfc.ds_cheats(rom.read(4).decode('ascii', 'replace'))
        if text is None:
            raise ValueError("This release has no Nintendo WFC play here")
        path.write_text(text, encoding='ascii')
        return {'Instance0': {'EnableCheats': 'true'}}
    try:
        ours = path.read_text(encoding='ascii', errors='replace').startswith(wfc.CHEAT_MARK)
    except OSError:
        return {}  # None there, or the player's own
    if not ours:
        return {}
    path.unlink(missing_ok=True)
    return {'Instance0': {'EnableCheats': 'false'}}


def _write_settings(folder: Path, online=None, extra=None):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with (folder / _SETTINGS).open('x', encoding='utf-8') as output:
            output.write(settings_text())
    except FileExistsError:
        # Keep the player's settings, controls included, across launches; repair a
        # first file from before [Instance0] was written (see settings_text).
        path = folder / _SETTINGS
        text = path.read_text(encoding='utf-8', errors='replace')
        if '[Instance0]' not in text.splitlines():
            path.write_text('[Instance0]\n' + text, encoding='utf-8')
    if online and online.get('mode') != 'wfc':
        compat.update_ini(folder / _SETTINGS, online_settings(online))
    if extra:
        compat.update_ini(folder / _SETTINGS, extra)


def start(executable: Path, staged: Path, directory: Path, online=None) -> subprocess.Popen:
    """Run this game's own copy of melonDS on the verified ROM ``staged``."""
    profile = profile_folder(directory)
    portable = profile / 'portable'
    if compat.is_link(profile) or compat.is_link(portable):
        raise ValueError('melonDS profile must not be a symlink')
    executable = Path(executable)
    cheats = wfc_cheats(staged, online)
    if not (compat.WINDOWS or compat.MACOS) and (executable.suffix == '.AppImage'
                                                 or executable.parts[1:2] in (('usr',), ('app',))):
        # Linux: an AppImage (or a distribution's melonDS) can't have a folder beside its
        # program, so melonDS's settings folder ($XDG_CONFIG_HOME/melonDS) is the game's own.
        _write_settings(profile / 'melonDS', online, cheats)
        env = _environment(compat.appimage_env() if executable.suffix == '.AppImage' else os.environ, online)
        env['XDG_CONFIG_HOME'] = str(profile)
        return compat.popen([executable, str(staged)], cwd=profile, env=env)
    files, program = _program_files(executable)
    compat.private_install(files, profile)
    _write_settings(portable, online, cheats)
    return compat.popen([profile / program, str(staged)], cwd=profile,
                        env=_environment(os.environ, online))  # program_copy()
