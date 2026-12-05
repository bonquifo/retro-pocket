"""Start a Nintendo Switch emulator you have installed, for one game.

No Switch emulator can be downloaded for you: Ryujinx's and yuzu's official
releases were withdrawn, so Retro Pocket looks for one you installed
yourself (Ryujinx, or yuzu's successors Eden, Citron and Sudachi) in the
usual places, or at $RETRO_POCKET_SWITCH. Switch games also need keys
(prod.keys) and firmware dumped from your own console, which nothing here
can supply; the emulator keeps them in its own folder, and Retro Pocket says
so before starting a game when it can't find them.
"""
import os
from pathlib import Path
import re
import subprocess

import compat

_EXECUTABLE_ENV = 'RETRO_POCKET_SWITCH'
_ROM_SUFFIXES = {'.nsp', '.xci'}
# (program name, its user folder name): Ryujinx keeps keys in <user>/system, the others in <user>/keys.
_EMULATORS = (('Ryujinx', 'Ryujinx'), ('eden', 'eden'), ('citron', 'citron'), ('sudachi', 'sudachi'),
              ('yuzu', 'yuzu'))


def _candidates():
    for name, _ in _EMULATORS:
        title = name[0].upper() + name[1:]
        if compat.WINDOWS:
            yield compat.EMULATORS / name.lower() / f'{name}.exe'
            for root in compat.program_files():
                yield root / title / f'{name}.exe'
            appdata = os.environ.get('APPDATA')
            if appdata and name == 'Ryujinx':
                yield Path(appdata).parent / 'Local' / 'Ryujinx' / 'Ryujinx.exe'
        elif compat.MACOS:
            for folder in (compat.EMULATORS / name.lower(), *compat.applications()):
                yield folder / f'{title}.app'
        else:
            yield compat.EMULATORS / name.lower() / f'{title}.AppImage'
            yield Path.home() / 'Applications' / f'{title}.AppImage'
            yield Path.home() / 'Applications' / f'{name.lower()}.AppImage'
            for folder in (Path('/usr/bin'), Path('/usr/local/bin'), Path.home() / '.local' / 'bin'):
                yield folder / name.lower()
            for root in (Path('/var/lib/flatpak/exports/bin'), Path.home() / '.local/share/flatpak/exports/bin'):
                yield root / {'Ryujinx': 'io.github.ryubing.Ryujinx'}.get(name, f'dev.{name}_emu.{name}')


def find_executable() -> Path:
    override = os.environ.get(_EXECUTABLE_ENV)
    if override is not None:
        executable = compat.app_executable(override)
        if compat.is_executable(executable):
            return executable
        raise FileNotFoundError(f'{_EXECUTABLE_ENV} must name a trusted absolute Switch emulator')
    for candidate in _candidates():
        executable = compat.app_executable(candidate)
        if compat.is_executable(executable):
            return executable
    raise FileNotFoundError(
        'No Nintendo Switch emulator is installed. Install Ryujinx (or Eden) yourself, add the keys '
        'and firmware from your own Switch to it, then play again; or set ' + _EXECUTABLE_ENV)


def _family(executable: Path):
    text = str(executable).lower()
    for name, folder in _EMULATORS:
        if name.lower() in text:
            return name, folder
    return 'Ryujinx', 'Ryujinx'


def key_folders(executable: Path):
    """Where this emulator keeps prod.keys, most likely first."""
    name, folder = _family(executable)
    sub = 'system' if name == 'Ryujinx' else 'keys'
    base = executable.parent
    if compat.MACOS:
        bundle = compat.bundle_of(executable)
        base = bundle.parent if bundle else base
    roots = [base / 'portable', base / 'user']  # Portable installs
    if compat.WINDOWS:
        roots.append(Path(os.environ.get('APPDATA', Path.home())) / folder)
    elif compat.MACOS:
        roots.append(Path.home() / 'Library' / 'Application Support' / folder)
    else:
        config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
        data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
        roots += [config / folder, data / folder,
                  Path.home() / '.var' / 'app' / 'io.github.ryubing.Ryujinx' / 'config' / folder]
    return [root / sub for root in roots]


def launch(rom: Path, game_id: str, save_dir: Path) -> subprocess.Popen:
    if not isinstance(game_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', game_id):
        raise ValueError('Invalid Switch game ID')
    executable = find_executable()
    rom = Path(rom).resolve()
    if not rom.is_file():
        raise FileNotFoundError(f'Game is not a regular file: {rom}')
    if rom.suffix.lower() not in _ROM_SUFFIXES:
        raise ValueError('Unsupported Switch image; use an .nsp or .xci file')
    name, _ = _family(executable)
    if not any((folder / 'prod.keys').is_file() for folder in key_folders(executable)):
        raise ValueError(f'{name} has no console keys yet: dump prod.keys and the firmware from your own '
                         f'Switch and add them in {name} (File menu) before playing')
    argv = [executable, str(rom)] if name == 'Ryujinx' else [executable, '-g', str(rom)]
    env = compat.appimage_env() if executable.suffix == '.AppImage' else None
    return compat.popen(argv, cwd=Path(save_dir).resolve(), env=env)
