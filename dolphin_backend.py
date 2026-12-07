"""Launch Dolphin on a raw image already verified and staged by the worker."""

import os
from pathlib import Path
import re
import subprocess

import compat


if compat.MACOS:
    _INSTALLED_EXECUTABLES = tuple(folder / 'Dolphin.app'
                                   for folder in (compat.EMULATORS / 'dolphin', *compat.applications()))
    _X11_EXECUTABLES = ()
    _INSTALL_HINT = 'copy Dolphin.app into emulators/dolphin or /Applications'
    _POINTER_DEVICE = 'Quartz/0/Keyboard & Mouse'
elif compat.WINDOWS:
    # Dolphin's Windows builds are portable folders (Dolphin-x64); keep one in
    # emulators\dolphin, or install it under Program Files.
    _INSTALLED_EXECUTABLES = tuple(
        directory / 'Dolphin.exe'
        for directory in (compat.EMULATORS / 'dolphin', compat.EMULATORS / 'Dolphin-x64',
                          *(root / 'Dolphin' for root in compat.program_files()),
                          *(root / 'Dolphin-x64' for root in compat.program_files())))
    _X11_EXECUTABLES = ()
    _INSTALL_HINT = 'extract Dolphin into emulators\\dolphin'
    _POINTER_DEVICE = 'DInput/0/Keyboard Mouse'
else:
    _INSTALLED_EXECUTABLES = (Path('/usr/games/dolphin-emu'), Path('/usr/bin/dolphin-emu'))
    _X11_EXECUTABLES = (Path('/usr/games/dolphin-emu-nogui'), Path('/usr/bin/dolphin-emu-nogui'))
    _INSTALL_HINT = 'install dolphin-emu'
    _POINTER_DEVICE = 'XInput2/0/Virtual core pointer'


# Upright Wii Remote for local Battle Revolution. Dolphin's built-in first
# GameCube pad profile already supplies a complete keyboard mapping.
_WII_REMOTE = f"""[Wiimote1]
Device = {_POINTER_DEVICE}
Source = 1
Extension = None
Buttons/A = X | `Click 1`
Buttons/B = Z | `Click 3`
Buttons/1 = `1`
Buttons/2 = `2`
Buttons/- = Q
Buttons/+ = E
Buttons/Home = Return
D-Pad/Up = Up
D-Pad/Down = Down
D-Pad/Left = Left
D-Pad/Right = Right
IR/Up = `Cursor Y-`
IR/Down = `Cursor Y+`
IR/Left = `Cursor X-`
IR/Right = `Cursor X+`
Shake/X = `Click 2`
Shake/Y = `Click 2`
Shake/Z = `Click 2`
"""


# Wii games that play best with the GameCube pad (Dolphin's keyboard default):
# no Wii Remote, so one key press is one player.
GAMECUBE_PAD_WII_GAMES = {'wii-smash-brawl'}
_NO_WII_REMOTE = '[Wiimote1]\nSource = 0\n'


def _seed_wii_remote(directory: Path, text=_WII_REMOTE) -> None:
    config = directory / 'Config'
    config.mkdir(mode=0o700, exist_ok=True)
    try:
        with (config / 'WiimoteNew.ini').open('x', encoding='utf-8') as output:
            output.write(text)
    except FileExistsError:
        pass  # Keep the player's controller changes across launches.


update_ini = compat.update_ini  # Kept here for callers of the earlier name


# Dolphin's NetPlay listens here on the host (UDP); guests reach it through
# Retro Pocket's lobby connection (lobby.py), at a port on their own computer.
NETPLAY_PORT = 2626


def settings(online=None, game_folder=None) -> dict:
    """The Dolphin.ini values Retro Pocket sets for a launch."""
    # The catalogued GameCube dumps include NKit images, which Dolphin plays;
    # its warning about them would stop every start.
    values = {'Interface': {'SkipNKitWarning': 'True', 'ConfirmStop': 'False'},
              'Analytics': {'PermissionAsked': 'True', 'Enabled': 'False'},
              'AutoUpdate': {'UpdateTrack': ''}}
    if online:
        values['NetPlay'] = {
            'Nickname': room_nickname(online),
            'TraversalChoice': 'direct', 'UseUPNP': 'False', 'HostPort': str(NETPLAY_PORT),
            'Address': '127.0.0.1', 'ConnectPort': str(online.get('tunnel_port', NETPLAY_PORT)),
        }
        if game_folder is not None:  # NetPlay picks the game from Dolphin's game list
            values['General'] = {'ISOPaths': '1', 'ISOPath0': str(game_folder), 'RecursiveISOPaths': 'False'}
    return values


def room_nickname(online) -> str:
    """The player's name in a NetPlay session, at most 30 characters as Dolphin's are: it starts with
    their seat ("P2 Bo"), which Retro Pocket's build of Dolphin gives them as their player number and
    controller whoever connects first, so player 1, the one Dolphin takes for the host, is the host's."""
    name = ' '.join(str(online.get('name') or '').split()) or 'Player'
    return f"P{int(online.get('slot', 0)) + 1} {name}"[:30].rstrip()


_NETPLAY_VARIABLES = ('RETRO_POCKET_NETPLAY','RETRO_POCKET_NETPLAY_GAME', 'RETRO_POCKET_NETPLAY_PLAYERS')


def netplay_environment(online, rom: Path) -> dict:
    """What tells Retro Pocket's build of Dolphin (tools/patches/dolphin-2609b.patch) to host or join
    the room's NetPlay session by itself, with ``rom`` from its game list; the host's starts the game
    once the room's players are all in. Dolphin's official builds ignore it."""
    if not online or online.get('mode') != 'dolphin':
        return {}
    return {'RETRO_POCKET_NETPLAY': 'host' if int(online.get('slot', 0)) == 0 else 'join',
            'RETRO_POCKET_NETPLAY_GAME': str(rom),
            'RETRO_POCKET_NETPLAY_PLAYERS': str(max(2, int(online.get('players', 2))))}


def _environment(base, online, rom: Path) -> dict:
    """``base`` (an environment) for this launch: a NetPlay session only when the room asks for one."""
    env = {key: value for key, value in base.items() if key not in _NETPLAY_VARIABLES}
    env.update(netplay_environment(online, rom))
    return env


def _find_executable() -> Path:
    override = os.environ.get('RETRO_POCKET_DOLPHIN')
    if override is not None:
        path = compat.app_executable(override)
        if compat.is_executable(path):
            return path
        raise FileNotFoundError('RETRO_POCKET_DOLPHIN must be an absolute path to an executable file')
    for candidate in _INSTALLED_EXECUTABLES:
        path = compat.app_executable(candidate)
        if compat.is_executable(path):
            return path
    raise FileNotFoundError(f'Dolphin not found; {_INSTALL_HINT} or set RETRO_POCKET_DOLPHIN')


def wfc_patches(directory: Path, game_id: str, on: bool) -> None:
    """In a Nintendo WFC room, the patches that point the game's online play at Retro Pocket (wfc.py),
    in a game settings file of their own for the one disc revision they fit; otherwise none."""
    import wfc
    patches = wfc.dolphin_patches(game_id)
    if patches is None:
        if on:
            raise ValueError('This game has no Nintendo WFC play here')
        return
    name, text = patches
    path = directory / 'GameSettings' / name
    if on:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return
    try:
        ours = path.read_text(encoding='utf-8', errors='replace').startswith(wfc.PATCH_MARK)
    except OSError:
        return
    if ours:
        path.unlink(missing_ok=True)


def launch(rom: Path, game_id: str, save_dir: Path, online=None) -> subprocess.Popen:
    """Start Dolphin; the caller owns the process and the staged image lifetime.

    Online, Dolphin opens its main window instead of the game, with NetPlay's
    address, port and nickname already filled in. Retro Pocket's own build
    hosts or joins the session there by itself; with Dolphin's official
    builds, the players start it (the lobby says how).
    """
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', game_id):
        raise ValueError('Invalid Dolphin game ID')
    x11_override = os.environ.get('RETRO_POCKET_DOLPHIN_NOGUI')
    x11 = None
    if compat.WINDOWS or compat.MACOS:
        pass  # No X11 frontend: the regular program in batch mode.
    elif x11_override is not None:
        x11 = Path(x11_override)
        if not compat.is_executable(x11):
            raise FileNotFoundError('RETRO_POCKET_DOLPHIN_NOGUI must point to an absolute executable')
        if not os.environ.get('DISPLAY'):
            raise OSError('Dolphin’s native X11 frontend requires a graphical X11 or XWayland session')
    elif os.environ.get('DISPLAY') and 'RETRO_POCKET_DOLPHIN' not in os.environ:
        x11 = next((p for p in _X11_EXECUTABLES if compat.is_executable(p)), None)
    executable = x11 or _find_executable()
    directory = save_dir.resolve() / game_id
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if game_id in GAMECUBE_PAD_WII_GAMES:
        _seed_wii_remote(directory, _NO_WII_REMOTE)
    elif game_id.startswith('wii-'):
        _seed_wii_remote(directory)
    rom = rom.resolve()
    nintendo_wfc = bool(online) and online.get('mode') == 'wfc'
    wfc_patches(directory, game_id, nintendo_wfc)
    if nintendo_wfc:
        online = None  # The game itself goes online: no NetPlay
    compat.update_ini(directory / 'Config' / 'Dolphin.ini', settings(online, rom.parent))
    if online:  # NetPlay needs Dolphin's main window
        return compat.popen([_find_executable(), '--user', str(directory)],
                            env=_environment(os.environ, online, rom))
    frontend = '--platform=x11' if x11 else '--batch'
    return compat.popen([executable, frontend, '--user', str(directory), '--exec', str(rom)],
                        env=_environment(os.environ, None, rom))
