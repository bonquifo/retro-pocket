"""Start Cemu (the Wii U emulator) for one game, with its own settings and storage.

emulator_worker.py verifies and stages the game (a .wua archive, which holds
the game with its update and needs no console keys), then calls launch().

Cemu keeps its settings, its Wii U storage (mlc01, with the game's saves) and
its controller profiles in a "portable" folder beside its program (beside
Cemu.app on macOS, beside the AppImage on Linux), else in one folder for
every game. Each game therefore runs its own copy of Cemu, made of hard
links, inside its save folder:

    saves/<game>/cemu/Cemu.exe                    the game's linked copy of Cemu
    saves/<game>/cemu/portable/settings.xml       its settings (no first-run wizard)
    saves/<game>/cemu/portable/controllerProfiles/controller0.xml
                                                  the Wii U GamePad on the keyboard
    saves/<game>/cemu/portable/mlc01/usr/save/    the game's saves

Cemu reads keys itself, as numbers that differ by system: Windows virtual-key
codes, GTK key values on Linux and macOS virtual key codes.
"""
import os
from pathlib import Path
import re
import subprocess

import compat
from controls import C_KEYS, DPAD_KEYS, LAYOUT

_EXECUTABLE_ENV = 'RETRO_POCKET_CEMU'
_ROM_SUFFIXES = {'.wua', '.wux', '.wud', '.rpx'}
if compat.MACOS:
    _INSTALLED = tuple(folder / 'Cemu.app' for folder in (compat.EMULATORS / 'cemu', *compat.applications()))
    _INSTALL_HINT = 'run setup.command'
elif compat.WINDOWS:
    _INSTALLED = (compat.EMULATORS / 'cemu' / 'Cemu.exe',
                  *(root / 'Cemu' / 'Cemu.exe' for root in compat.program_files()))
    _INSTALL_HINT = 'run setup.cmd'
else:
    _INSTALLED = (compat.EMULATORS / 'cemu' / 'Cemu.AppImage', Path.home() / 'Applications' / 'Cemu.AppImage')
    _INSTALL_HINT = 'run ./setup.sh'

# The Wii U GamePad's controls, as Cemu numbers them (VPADController.h).
_GAMEPAD = {'a': 1, 'b': 2, 'x': 3, 'y': 4, 'l': 5, 'r': 6, 'zl': 7, 'zr': 8, 'start': 9, 'select': 10}
_DPAD = {'up': 11, 'down': 12, 'left': 13, 'right': 14}
_LEFT_STICK = {'up': 17, 'down': 18, 'left': 19, 'right': 20}
_RIGHT_STICK = {'up': 21, 'down': 22, 'left': 23, 'right': 24}

_WINDOWS_KEYS = {'up': 0x26, 'down': 0x28, 'left': 0x25, 'right': 0x27, 'return': 0x0D, 'right shift': 0xA1}
_LINUX_KEYS = {'up': 0xFF52, 'down': 0xFF54, 'left': 0xFF51, 'right': 0xFF53, 'return': 0xFF0D,
               'right shift': 0xFFE2}
_MACOS_KEYS = {  # Carbon's kVK_* codes
    'a': 0x00, 's': 0x01, 'd': 0x02, 'f': 0x03, 'h': 0x04, 'g': 0x05, 'z': 0x06, 'x': 0x07, 'c': 0x08,
    'v': 0x09, 'b': 0x0B, 'q': 0x0C, 'w': 0x0D, 'e': 0x0E, 'r': 0x0F, 'y': 0x10, 't': 0x11, '1': 0x12,
    '2': 0x13, '3': 0x14, '4': 0x15, '6': 0x16, '5': 0x17, '9': 0x19, '7': 0x1A, '8': 0x1C, '0': 0x1D,
    'o': 0x1F, 'u': 0x20, 'i': 0x22, 'p': 0x23, 'return': 0x24, 'l': 0x25, 'j': 0x26, 'k': 0x28,
    'n': 0x2D, 'm': 0x2E, 'right shift': 0x3C, 'left': 0x7B, 'right': 0x7C, 'down': 0x7D, 'up': 0x7E,
}


def key_code(key, system=None):
    """Cemu's number for a controls.LAYOUT key name on ``system`` (windows, linux or macos)."""
    system = system or ('windows' if compat.WINDOWS else 'macos' if compat.MACOS else 'linux')
    if system == 'macos':
        return _MACOS_KEYS[key]
    special = (_WINDOWS_KEYS if system == 'windows' else _LINUX_KEYS).get(key)
    if special is not None:
        return special
    return ord(key.upper()) if system == 'windows' else ord(key)


def gamepad_mapping():
    """GamePad control number -> controls.LAYOUT key: the shared layout, with the
    left stick on the arrows (as on the other consoles with sticks), the D-pad
    on T/F/G/H and the right stick on I/J/K/L."""
    mapping = {number: LAYOUT[button] for button, number in _GAMEPAD.items()}
    mapping.update({number: LAYOUT[direction] for direction, number in _LEFT_STICK.items()})
    mapping.update({number: DPAD_KEYS[direction] for direction, number in _DPAD.items()})
    mapping.update({number: C_KEYS[direction] for direction, number in _RIGHT_STICK.items()})
    return mapping


def controller_profile(system=None):
    entries = ''.join(f'\t\t\t<entry>\n\t\t\t\t<mapping>{number}</mapping>\n'
                      f'\t\t\t\t<button>{key_code(key, system)}</button>\n\t\t\t</entry>\n'
                      for number, key in sorted(gamepad_mapping().items()))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<emulated_controller>\n\t<type>Wii U GamePad</type>\n'
            '\t<controller>\n\t\t<api>Keyboard</api>\n\t\t<uuid>keyboard</uuid>\n'
            '\t\t<display_name>Keyboard</display_name>\n\t\t<mappings>\n'
            f'{entries}\t\t</mappings>\n\t</controller>\n</emulated_controller>\n')


def settings_text(macos=None):
    """A first settings.xml: Cemu then skips its first-run wizard, update checks and notices."""
    macos = compat.MACOS if macos is None else macos
    graphics = '\t<Graphic>\n\t\t<api>1</api>\n\t</Graphic>\n' if macos else ''  # Vulkan (MoltenVK) on a Mac
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<content>\n'
            '\t<check_update>false</check_update>\n\t<receive_untested_updates>false</receive_untested_updates>\n'
            '\t<use_discord_presence>false</use_discord_presence>\n\t<vk_warning>true</vk_warning>\n'
            '\t<gp_download>true</gp_download>\n\t<macos_disclaimer>true</macos_disclaimer>\n'
            f'{graphics}</content>\n')


def _find_executable() -> Path:
    override = os.environ.get(_EXECUTABLE_ENV)
    if override is not None:
        executable = compat.app_executable(override)
        if compat.is_executable(executable):
            return executable
        raise FileNotFoundError(f'{_EXECUTABLE_ENV} must name a trusted absolute Cemu executable')
    for candidate in _INSTALLED:
        executable = compat.app_executable(candidate)
        if compat.is_executable(executable):
            return executable
    raise FileNotFoundError(f'Cemu (the Wii U emulator) is not installed; {_INSTALL_HINT}')


def _program_files(executable: Path):
    """The files making up Cemu, as (name in the copy, path), and the program's name in the copy."""
    bundle = compat.bundle_of(executable)
    if bundle is not None:  # macOS: the whole app; portable/ goes beside it
        files = [(path.relative_to(bundle.parent).as_posix(), path) for path in bundle.rglob('*')
                 if path.is_file() and not path.is_symlink()]
        return files, executable.relative_to(bundle.parent)
    folder = executable.parent
    if executable.suffix == '.AppImage':  # Linux: one file; Cemu reads its data from inside it
        return [(executable.name, executable)], Path(executable.name)
    files = [(path.relative_to(folder).as_posix(), path) for path in folder.rglob('*')
             if path.is_file() and not path.is_symlink() and 'portable' not in path.relative_to(folder).parts
             and not path.name.startswith('.')]
    return files, Path(executable.name)


def _write_once(path: Path, text: str):
    try:
        with path.open('x', encoding='utf-8', newline='\n') as output:
            output.write(text)
    except FileExistsError:
        pass  # Keep the player's own changes.


def launch(rom: Path, game_id: str, save_dir: Path) -> subprocess.Popen:
    if not isinstance(game_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', game_id):
        raise ValueError('Invalid Wii U game ID')
    executable = _find_executable()
    rom = Path(rom).resolve()
    if not rom.is_file():
        raise FileNotFoundError(f'Game is not a regular file: {rom}')
    if rom.suffix.lower() not in _ROM_SUFFIXES:
        raise ValueError('Unsupported Wii U image; use a .wua archive')
    profile = Path(save_dir).resolve() / 'cemu'
    portable = profile / 'portable'
    if any(compat.is_link(path) for path in (profile, portable, portable / 'controllerProfiles')):
        raise ValueError('Cemu profile folders must not be symlinks')
    files, program = _program_files(executable)
    compat.private_install(files, profile, limit=4000)
    (portable / 'controllerProfiles').mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_once(portable / 'settings.xml', settings_text())
    _write_once(portable / 'controllerProfiles' / 'controller0.xml', controller_profile())
    env = compat.appimage_env() if program.suffix == '.AppImage' else None
    return compat.popen([profile / program, '-g', str(rom)], cwd=profile, env=env)
