"""Retro Pocket's library window: the catalogue in frontend/ui/catalog, built into the app's own window.

The library's screens are plain HTML, CSS and JavaScript, drawn inside Retro
Pocket's window by the system's own web view through pywebview: Microsoft Edge
WebView2 on Windows, WebKit on macOS and WebKitGTK on Linux. No web browser is
involved and nothing is served: the window opens the files in the app's folder
(index.html#app=1) and the screens talk to this module in-process, through the
web view's bridge to Python (Bridge below: window.pywebview.api.get and .post).
Where no web view can be had (Windows without WebView2, Linux without
WebKitGTK), app.py opens the classic window (app.App) instead.

The screens keep no state of their own: favourites, time played and the light or
dark choice are kept in <data dir>/library-state.json.
"""
import json
import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback

os.environ.setdefault('PYGAME_HIDE_SUPPORT_PROMPT', '1')

import compat  # noqa: E402
import covers  # noqa: E402
import lobby  # noqa: E402
import patch_notes  # noqa: E402
import savestates  # noqa: E402
import updater  # noqa: E402
from library import DEFAULT_SERIES  # noqa: E402
from session import EmulatorSession, exit_message  # noqa: E402

UI_DIR = compat.APP_DIR / 'frontend' / 'ui' / 'catalog'
PAGE_FOLDERS = ('css/', 'js/', 'fonts/', 'img/')  # What index.html loads, and what the builds carry
ICON = UI_DIR / 'img' / 'retro-pocket.ico'
ICON_PNG = UI_DIR / 'img' / 'retro-pocket.png'
STATE_FILE = 'library-state.json'
PLAYING_AFTER = 4      # Seconds before an emulator that doesn't report in counts as playing
BUILT_IN_WAIT = 30     # The built-in player says when its first frame is up; at most this long (online waits)
FORCE_AFTER = 5        # Seconds after asking a game to close before Force close is offered
COMMAND_TIMEOUT = 6    # Seconds to wait for the built-in player to answer a command
COUNTS_AFTER = 10      # A game that ran at least this long adds to its time played
READY_TIMEOUT = 45     # Seconds for the page to start before the classic window takes over
RESTART_PAUSE = 1.2    # Seconds the page shows its restart screen before the update takes over
SCAN_REFRESH = 1.0     # While the games folder is checked, the page gets the games found so far this often
EVENTS_KEPT = 40

# The page's systems, in the library's order: (short name, full name, maker, year, plate colour, ink on it).
SYSTEMS = {
    'GB': ('Game Boy', 'Game Boy', 'Nintendo', 1989, '#B5CC3E', '#121604'),
    'GBC': ('GB Color', 'Game Boy Color', 'Nintendo', 1998, '#C084FC', '#160624'),
    'GBA': ('GBA', 'Game Boy Advance', 'Nintendo', 2001, '#6E8BFF', '#050A1F'),
    'Mini': ('Pokémon mini', 'Pokémon mini', 'Nintendo', 2001, '#4FC3E8', '#03161C'),
    'NDS': ('DS', 'Nintendo DS', 'Nintendo', 2004, '#B8C0CC', '#0E1116'),
    '3DS': ('3DS', 'Nintendo 3DS', 'Nintendo', 2011, '#FF6B8B', '#1F0509'),
    'NES': ('NES', 'Nintendo Entertainment System', 'Nintendo', 1985, '#F2555A', '#140405'),
    'SNES': ('SNES', 'Super Nintendo', 'Nintendo', 1991, '#9B8AFB', '#0E0A24'),
    'N64': ('N64', 'Nintendo 64', 'Nintendo', 1996, '#3DD68C', '#04140C'),
    'GCN': ('GameCube', 'Nintendo GameCube', 'Nintendo', 2001, '#22C3D6', '#031417'),
    'Wii': ('Wii', 'Wii', 'Nintendo', 2006, '#A5D8FF', '#06131C'),
    'Wii U': ('Wii U', 'Wii U', 'Nintendo', 2012, '#2B9FE0', '#02121A'),
    'Switch': ('Switch', 'Nintendo Switch', 'Nintendo', 2017, '#FF7A45', '#1C0A02'),
    'Switch 2': ('Switch 2', 'Nintendo Switch 2', 'Nintendo', 2025, '#F5C518', '#1A1400'),
    'Arcade': ('Arcade', 'Arcade', 'Various makers', None, '#F5A524', '#1A0F00'),
    'PC': ('PC', 'PC', 'Various makers', None, '#94A3B8', '#0B0F14'),
    'Mobile': ('Mobile', 'Phones and tablets', 'Various makers', None, '#FDA4AF', '#2A0A10'),
    'Web': ('Web', 'Web browsers', 'Various makers', None, '#7DD3C0', '#04201A'),
}
NOT_PLAYABLE = 'Not playable here'


class Unavailable(Exception):
    """No web view here (or the page didn't start): the classic window is used instead."""


# ----- Small helpers ---------------------------------------------------------------

def image_size(path):
    """(width, height) of a PNG or JPEG file, or None."""
    try:
        with open(path, 'rb') as file:
            head = file.read(512 * 1024)
    except OSError:
        return None
    if head[:8] == b'\x89PNG\r\n\x1a\n' and head[12:16] == b'IHDR':
        width, height = struct.unpack('>II', head[16:24])
        return (width, height) if width and height else None
    if head[:2] != b'\xff\xd8':
        return None
    i = 2
    while i + 9 < len(head):
        if head[i] != 0xFF:
            i += 1
            continue
        marker = head[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack('>H', head[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack('>HH', head[i + 5:i + 9])
            return (width, height) if width and height else None
        i += 2 + length
    return None


def file_url(path, version=None):
    """The file: address of a file on this computer: the window loads it straight from disk. With a version
    (the file's modification time), a changed picture gets a new address and isn't shown from memory."""
    url = Path(path).absolute().as_uri()
    return url if version is None else f'{url}?v={version}'


def playtime(minutes):
    """'5 min', '2 h', '1 h 20 min': the page's way of saying it."""
    if minutes < 60:
        return f'{minutes} min'
    hours, rest = divmod(minutes, 60)
    return f'{hours} h {rest} min' if rest else f'{hours} h'


def version_tag(version):
    return f'v{version}' if version and not str(version).startswith('v') else version


def exit_detail(code, log):
    """What went wrong when a game stopped with an error, in words for the page (no file paths)."""
    message = exit_message(code, log)
    if not message:
        return None
    match = re.match(r'Emulator exited \((.*?)\)(?: — (.*?))?\. Log: ', message, re.S)
    if match is None:
        return message.split('. Log: ')[0]
    return match.group(2) or f'The emulator stopped ({match.group(1)}).'


def open_with_system(target):
    """Open a folder, file or web address the way double-clicking it would."""
    target = str(target)
    if compat.WINDOWS:
        os.startfile(target)  # noqa: S606 - a folder, log file or https address we chose
    elif compat.MACOS:
        subprocess.Popen(['/usr/bin/open', target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        subprocess.Popen(['xdg-open', target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def allow_foreground(pid):
    """Windows: let the game's window come to the front when the library asks it to."""
    if not compat.WINDOWS:
        return
    import ctypes
    try:
        user32 = ctypes.windll.user32
        user32.AllowSetForegroundWindow.argtypes = [ctypes.c_uint32]
        user32.AllowSetForegroundWindow(pid if type(pid) is int and pid > 0 else 0xFFFFFFFF)
    except (OSError, AttributeError):
        pass


def system_dark():
    """Whether the computer is set to dark mode (only for the window's colour before the page paints)."""
    try:
        if compat.WINDOWS:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
                return winreg.QueryValueEx(key, 'AppsUseLightTheme')[0] == 0
        if compat.MACOS:
            result = subprocess.run(['/usr/bin/defaults', 'read', '-g', 'AppleInterfaceStyle'],
                                    capture_output=True, text=True, timeout=2)
            return result.stdout.strip() == 'Dark'
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return False


def emulator_names(n64_built_in):
    """The emulator each system plays in here, as the page names it."""
    names = {'GB': 'mGBA', 'GBC': 'mGBA', 'GBA': 'mGBA', 'NES': 'Mesen', 'SNES': 'Snes9x', 'Mini': 'PokeMini',
             'NDS': 'melonDS', '3DS': 'Azahar', 'GCN': 'Dolphin', 'Wii': 'Dolphin', 'Wii U': 'Cemu',
             'Switch': 'Installed by you'}
    try:
        import n64
        names['N64'] = 'ParaLLEl N64' if n64_built_in else n64.EMULATOR
    except Exception:  # Not every system's backend loads everywhere
        names['N64'] = 'Nintendo 64 emulator'
    return names


def n64_built_in():
    """Whether N64 games play in the built-in player here (no N64 emulator installed)."""
    try:
        from emulator_worker import _n64_built_in
        return _n64_built_in(None)
    except Exception:
        return False


# ----- What the page remembers ------------------------------------------------------

class Store:
    """Favourites, time played, last played, the theme and the view: <data dir>/library-state.json."""

    def __init__(self, path):
        self.path = Path(path)
        data = savestates.read_json(self.path) or {}
        favorites = data.get('favorites')
        self.favorites = {f for f in favorites if isinstance(f, str)} if isinstance(favorites, list) else set()
        self.played = {}
        played = data.get('played')
        for game_id, entry in (played.items() if isinstance(played, dict) else ()):
            if isinstance(game_id, str) and isinstance(entry, dict):
                minutes, last = entry.get('mins', 0), entry.get('last')
                self.played[game_id] = {
                    'mins': minutes if type(minutes) is int and minutes >= 0 else 0,
                    'last': float(last) if isinstance(last, (int, float)) and last > 0 else None}
        theme = data.get('theme')
        self.theme = theme if theme in ('light', 'dark') else None
        self.show_all = data.get('show_all') is True

    def add_play(self, game_id, minutes, when):
        entry = self.played.setdefault(game_id, {'mins': 0, 'last': None})
        entry['mins'] += max(0, int(minutes))
        entry['last'] = when

    def save(self):
        try:
            savestates.write_json(self.path, {'favorites': sorted(self.favorites), 'played': self.played,
                                              'theme': self.theme, 'show_all': self.show_all})
        except OSError as exc:
            print(f'Could not save the library settings: {exc}', file=sys.stderr)


@dataclass
class Running:
    """The game being played."""
    session: EmulatorSession
    game: dict
    started: float          # Monotonic
    wall: float             # time.time()
    slot: int = None        # The save slot it started from
    online: bool = False
    built_in: bool = False  # The built-in player, which takes the library's commands
    save_dir: Path = None
    seq: int = 0            # The last command number sent
    stopping: float = None  # When the page asked it to close
    forced: bool = False


# ----- Online play, without the classic window's drawing ------------------------------

def _online_panel():
    from online_panel import OnlinePanel

    class WebOnline(OnlinePanel):
        """online_panel.OnlinePanel for the page: the page's fields take the typing."""

        def _focus(self, field):
            self.focus = field

        def _leave_field(self):
            self.focus = None

    return WebOnline


# ----- The library, for the page ----------------------------------------------------------

class Backend:
    """Everything the page asks for. One lock guards it: the page's requests come on the server's
    threads, and tick() follows games, online play, box art and updates on its own."""

    def __init__(self, library, core_path=None, *, show_all=False, download_covers=True, check_updates=True,
                 build=..., clock=time.monotonic):
        self.library = library
        self.core_path = core_path
        self.root = Path(library.root)
        self.clock = clock
        self.lock = threading.RLock()
        self.command_lock = threading.Lock()
        self.store = Store(self.root / STATE_FILE)
        self.show_all = bool(show_all or self.store.show_all)
        self.box_art = covers.BoxArt(self.root / 'covers' / 'downloaded', enabled=download_covers)
        self.build = updater.installation() if build is ... else build
        self.updates = updater.Updates(self.root, self.build, enabled=check_updates)
        repository = self.build.repository if self.build else updater.DEFAULT_REPOSITORY
        self.releases = patch_notes.Releases(self.root, repository,
                                             enabled=check_updates and not os.environ.get(updater.DISABLE_ENV))
        self.n64_built_in = n64_built_in()
        self.emulators = emulator_names(self.n64_built_in)
        self.running = None
        self.last_log = None
        self.events = deque(maxlen=EVENTS_KEPT)
        self.event_id = 0
        self.shown_events = 0       # The newest event the page has shown
        self.rev = 1                # Bumped when the games' details change (the page reloads them)
        self.cover_seq = 0          # Bumped as box art arrives (the page swaps those covers in)
        self.cover_changes = deque(maxlen=1000)
        self._covers = {}
        self.scanning = getattr(library, 'rom_dir', None) is not None
        self.scan_progress = (0, 0)
        self.online = None
        self.install_when_ready = False
        self.restarting = False
        self.ready = threading.Event()  # The page has started
        self.report = None              # What it said when it did
        self.probe = None               # --check-ui: {'cover': address} of a picture the screens must load
        self.timed_out = False
        self.window = None
        self.quit = threading.Event()

    # ----- Lifetime ---------------------------------------------------------------------

    def start(self):
        self.updates.start()
        previous = getattr(self.updates, 'previous', None)
        if previous:
            target, installed = previous
            if installed:
                self.add_event('success', f'Updated to {version_tag(target)}',
                               f'Retro-Pocket restarted and is now running {version_tag(target)}.')
            else:
                current = version_tag(self.build.version) if self.build else 'the version you had'
                self.add_event('error', "The update didn't install",
                               f"Retro Pocket {version_tag(target)} couldn't be installed, so this is still "
                               f'{current}.', {'label': 'Show log', 'open': 'update-log'})
        elif self.updates.message:
            print(self.updates.message, file=sys.stderr)
        if self.scanning:
            threading.Thread(target=self._scan, name='rom-scan', daemon=True).start()
        else:
            self._request_art()
        threading.Thread(target=self._ticks, name='library-tick', daemon=True).start()
        return self

    def close(self):
        """The window has closed: leave online play (a running game carries on, as it always has)."""
        self.quit.set()
        with self.lock:
            self.close_online()

    def close_window(self):
        self.quit.set()
        window = self.window
        if window is not None:
            try:
                window.destroy()
                if compat.MACOS:
                    wake_mac_app()
            except Exception:
                traceback.print_exc()

    def _ticks(self):
        while not self.quit.is_set():
            try:
                with self.lock:
                    self.tick()
            except Exception:
                traceback.print_exc()
            self.quit.wait(0.25)

    def tick(self):
        """Follow the running game, online play, box art and updates (four times a second)."""
        self._follow_session()
        if self.online is not None:
            self.online.update()
        for game_id in self.box_art.drain():
            self._covers.pop(game_id, None)
            self.cover_seq += 1
            self.cover_changes.append((self.cover_seq, game_id))
        self._follow_updates()

    def add_event(self, kind, title, message='', action=None):
        """Something for the page to say: kind is toast, success or error."""
        with self.lock:
            self.event_id += 1
            self.events.append({'id': self.event_id, 'kind': kind, 'title': title, 'message': message,
                                'action': action})

    # ----- The ROM folder ---------------------------------------------------------------

    def _scan(self):
        shown = [self.clock(), 0]  # When the page last reloaded the games, and how many were found then

        def progress(done, total):
            self.scan_progress = (done, total)
            now = self.clock()
            if now - shown[0] < SCAN_REFRESH:
                return
            shown[0] = now
            found = sum(1 for game in self.library.games if self.library.found(game))
            if found != shown[1]:
                shown[1] = found
                with self.lock:  # The games found so far show up while the rest are checked
                    self._covers.clear()
                    self.rev += 1
        try:
            self.library.scan(progress=progress)
        except (OSError, ValueError) as exc:
            print(f'Could not scan the ROM folder: {exc}', file=sys.stderr)
            self.add_event('error', "Couldn't load your games",
                           "Retro-Pocket couldn't read your games folder. Check that it's there, then look again.")
        finally:
            with self.lock:
                self.scanning = False
                self._covers.clear()
                self.rev += 1
            self._request_art()

    def rescan(self):
        with self.lock:
            if self.scanning or getattr(self.library, 'rom_dir', None) is None:
                return
            self.scanning, self.scan_progress = True, (0, 0)
        threading.Thread(target=self._scan, name='rom-scan', daemon=True).start()

    def _request_art(self):
        """Box art for the collection first, then (in the full catalogue) the rest."""
        if not self.box_art.enabled:
            return
        games = self.library.games
        for game in games:
            if self.is_owned(game):
                self.box_art.request(game)
        if self.show_all:
            for game in games:
                self.box_art.request(game)

    # ----- Games ---------------------------------------------------------------------------

    def game(self, game_id):
        game = next((g for g in self.library.games if g['id'] == game_id), None) if isinstance(game_id, str) else None
        if game is None:
            raise ValueError('That game is not in the catalogue')
        return game

    def is_owned(self, game):
        """In the ROM folder (or imported): playable now."""
        if game.get('unavailable'):
            return False
        try:
            if self.library.path(game).is_file():
                return True
            return bool(self.library.found(game))
        except (OSError, ValueError):
            return False

    def states_possible(self, platform):
        from emulator_worker import BUILT_IN
        return platform in BUILT_IN or (platform == 'N64' and self.n64_built_in)

    def cover_info(self, game):
        """(path, width, height, version) of the game's picture or box art, or None (the page draws one)."""
        game_id = game['id']
        if game_id in self._covers:
            return self._covers[game_id]
        try:
            rom = self.library.found(game)
        except (OSError, ValueError):
            rom = None
        path = covers.find_cover(game, self.root, rom) or self.box_art.path(game)
        info = None
        if path is not None:
            size = image_size(path)
            try:
                stat = path.stat()
                if size is not None and stat.st_size <= covers.MAX_IMAGE_BYTES:
                    info = (Path(path), size[0], size[1], stat.st_mtime_ns)
            except OSError:
                info = None
        self._covers[game_id] = info
        return info

    def storage(self, game, owned):
        """(bytes, approximate): the copy's size, or the catalogue's for one you don't have."""
        if owned:
            try:
                return self.library.source(game).stat().st_size, False
            except (OSError, ValueError):
                pass
        sizes = [v['size'] for v in game.get('variants') or ()
                 if isinstance(v, dict) and type(v.get('size')) is int and v['size'] > 0]
        if not sizes:
            return None, False
        return sizes[0], len(set(sizes)) > 1

    def game_payload(self, game, number):
        game_id, platform = game['id'], game['platform']
        unavailable = game.get('unavailable') or None
        owned = not unavailable and self.is_owned(game)
        info = self.cover_info(game)
        if info is None and (owned or self.show_all):
            self.box_art.request(game)
        played = self.store.played.get(game_id, {})
        states = not unavailable and self.states_possible(platform)
        saves = None
        if states:
            saves = [None if t is None else int(t * 1000)
                     for t in savestates.slots(self.root / 'saves' / game_id)]
        players = game.get('players')
        size, approx = self.storage(game, owned)
        release = None
        if owned:
            try:
                release = self.library.release(game)
            except (AttributeError, ValueError):
                release = None
        last = played.get('last')
        return {
            'id': game_id, 'no': f'{number:03d}', 'title': game['title'], 'sys': platform, 'year': game['year'],
            'dev': game.get('developer'), 'genre': game.get('genre'),
            'players': f'1–{players}' if type(players) is int and players > 1 else '1',
            'series': game.get('series', DEFAULT_SERIES), 'owned': owned, 'unavailable': unavailable,
            'release': release, 'bytes': size, 'approx': approx, 'fav': game_id in self.store.favorites,
            'mins': int(played.get('mins', 0)), 'last': int(last * 1000) if last else None,
            'states': states, 'saves': saves, 'online': bool(owned and lobby.online_mode(game)),
            'cover': file_url(info[0], info[3]) if info else None,
            'w': info[1] if info else None, 'h': info[2] if info else None,
        }

    def systems_payload(self):
        platforms = list(dict.fromkeys(g['platform'] for g in self.library.games))
        platforms.sort(key=covers.platform_rank)
        systems = []
        for platform in platforms:
            short, name, maker, year, color, ink = SYSTEMS.get(
                platform, (platform, covers.platform_name(platform), 'Various makers', None, '#94A3B8', '#0B0F14'))
            systems.append({'id': platform, 'short': short, 'name': name, 'maker': maker, 'year': year,
                            'color': color, 'ink': ink, 'core': self.emulators.get(platform, NOT_PLAYABLE)})
        return systems

    def library_payload(self):
        with self.lock:
            return {'rev': self.rev, 'covers': self.cover_seq, 'show_all': self.show_all,
                    'systems': self.systems_payload(),
                    'games': [self.game_payload(g, i + 1) for i, g in enumerate(self.library.games)]}

    def covers_since(self, seq):
        with self.lock:
            changed = list(dict.fromkeys(game_id for n, game_id in self.cover_changes if n > seq))
            result = []
            for game_id in changed:
                info = self.cover_info(self.game(game_id))
                if info is not None:
                    result.append({'id': game_id, 'cover': file_url(info[0], info[3]), 'w': info[1],
                                   'h': info[2]})
            return {'covers': self.cover_seq, 'changed': result}

    # ----- Choices the page remembers -------------------------------------------------------

    def set_favorite(self, game_id, favorite):
        with self.lock:
            self.game(game_id)
            (self.store.favorites.add if favorite else self.store.favorites.discard)(game_id)
            self.store.save()

    def set_theme(self, theme):
        if theme not in ('light', 'dark', None):
            raise ValueError('Unknown theme')
        with self.lock:
            self.store.theme = theme
            self.store.save()

    def set_view(self, show_all):
        with self.lock:
            self.show_all = self.store.show_all = bool(show_all)
            self.store.save()
        if show_all:
            self._request_art()

    # ----- Playing ------------------------------------------------------------------------------

    def _built_in(self, platform, online):
        from emulator_worker import BUILT_IN
        if platform in BUILT_IN:
            return True
        if platform == 'N64':
            from emulator_worker import _n64_built_in
            return _n64_built_in(online)
        return False

    def _start(self, game, online=None, slot=None):
        """Start a game; None, or why it couldn't start."""
        save_dir = self.root / 'saves' / game['id']
        built_in = self._built_in(game['platform'], online)
        try:
            if built_in:
                save_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                savestates.clear(save_dir)  # Nothing from an earlier game is taken for this one's
            session = EmulatorSession.for_game(self.library, game, self.core_path, online=online, load_slot=slot)
        except (OSError, ValueError) as exc:
            return f"Couldn't start the game: {exc}"
        self.running = Running(session, game, self.clock(), time.time(), slot, bool(online), built_in, save_dir)
        return None

    def play(self, game_id, slot=None):
        with self.lock:
            game = self.game(game_id)
            if game.get('unavailable'):
                return {'ok': False, 'message': game['unavailable']}
            if self.running is not None:
                return {'ok': False, 'message': 'Close the game that is running first.'}
            try:
                present = self.library.source(game).is_file()
            except (OSError, ValueError):
                present = False
            if not present:
                return {'ok': False, 'message': 'Still loading your games: try again in a moment.' if self.scanning
                        else 'This game is not in your collection.'}
            if slot is not None:
                if type(slot) is not int or not 0 <= slot < savestates.SLOTS:
                    raise ValueError('There is no such save slot')
                if not self.states_possible(game['platform']):
                    return {'ok': False, 'message': "This game's emulator keeps its own save states."}
                if not savestates.slot_path(self.root / 'saves' / game_id, slot).is_file():
                    return {'ok': False, 'message': f'Slot {slot + 1} is empty.'}
            problem = self._start(game, slot=slot)
            return {'ok': problem is None, 'message': problem or '', 'session': self.session_state()}

    def start_online(self, game, settings):
        """Start ``game`` for online play (online_panel.OnlinePanel asks); None, or why it couldn't start."""
        if self.running is not None:
            return 'Close the game that is running first.'
        try:
            if not self.library.source(game).is_file():
                return 'This game is not in your collection.'
        except (OSError, ValueError):
            return 'This game is not in your collection.'
        return self._start(game, online=settings)

    def _reply(self, running):
        return savestates.read_json(running.save_dir / savestates.REPLY) if running.built_in else None

    def session_state(self):
        running = self.running
        if running is None:
            return None
        elapsed = self.clock() - running.started
        reply = self._reply(running)
        ready = bool(reply and reply.get('ready'))
        if running.stopping is not None:
            phase = 'stopping'
        elif ready or elapsed >= (BUILT_IN_WAIT if running.built_in else PLAYING_AFTER):
            phase = 'playing'
        else:
            phase = 'starting'
        first = reply if ready and reply.get('seq') == 0 else None
        return {
            'id': running.game['id'], 'title': running.game['title'], 'phase': phase,
            'elapsed': max(0, int(time.time() - running.wall)), 'built_in': running.built_in,
            'states': bool(reply.get('states')) if ready else (None if running.built_in else False),
            'online': running.online, 'slot': running.slot,
            'note': str(first.get('message') or '') if first else '', 'note_ok': bool(first.get('ok')) if first else True,
            'force': running.stopping is not None and self.clock() - running.stopping >= FORCE_AFTER,
            'emulator': self.emulators.get(running.game['platform'], 'the emulator'),
        }

    def stop(self, force=False):
        """Close the running game (its window's close button), or end it at once."""
        with self.lock:
            running = self.running
            if running is None:
                return {'ok': False, 'message': 'No game is running.'}
            if running.stopping is None:
                running.stopping = self.clock()
            running.forced = running.forced or bool(force)
            try:
                running.session.request_stop(force=bool(force))
            except OSError as exc:
                return {'ok': False, 'message': f"Couldn't close the game: {exc}"}
            return {'ok': True, 'session': self.session_state()}

    def player_command(self, command, slot=None):
        """Save, load, reset or bring forward the built-in player's game: {'ok', 'message'}."""
        if command not in savestates.COMMANDS:
            raise ValueError('Unknown command')
        if command in ('save', 'load') and (type(slot) is not int or not 0 <= slot < savestates.SLOTS):
            raise ValueError('There is no such save slot')
        with self.command_lock:  # One at a time: the player takes the newest command it finds
            with self.lock:
                running = self.running
                if running is None:
                    return {'ok': False, 'message': 'No game is running.'}
                if not running.built_in:
                    return {'ok': False, 'message': f"Use {self.emulators.get(running.game['platform'], 'the emulator')}"
                                                    "'s own menu for that."}
                running.seq += 1
                seq = running.seq
                if command == 'focus':
                    reply = self._reply(running) or {}
                    allow_foreground(reply.get('pid'))
                try:
                    savestates.write_json(running.save_dir / savestates.CONTROL,
                                          {'seq': seq, 'command': command, 'slot': slot})
                except OSError as exc:
                    return {'ok': False, 'message': f"Couldn't reach the game: {exc}"}
            deadline = time.monotonic() + COMMAND_TIMEOUT
            result = {'ok': False, 'message': "The game didn't answer. Try again in a moment."}
            while time.monotonic() < deadline:
                reply = savestates.read_json(running.save_dir / savestates.REPLY)
                if reply and type(reply.get('seq')) is int and reply['seq'] >= seq:
                    result = {'ok': bool(reply.get('ok')), 'message': str(reply.get('message') or '')}
                    break
                if self.running is not running or running.session.process.poll() is not None:
                    result = {'ok': False, 'message': 'The game has closed.'}
                    break
                time.sleep(0.05)
        if command == 'save' and result['ok']:
            with self.lock:
                self.rev += 1
        result['saves'] = [None if t is None else int(t * 1000) for t in savestates.slots(running.save_dir)]
        return result

    def _follow_session(self):
        running = self.running
        if running is None:
            return
        code = running.session.process.poll()
        if code is None:
            return
        self.running = None
        title = running.game['title']
        seconds = time.time() - running.wall
        detail = None if running.forced else exit_detail(code, running.session.log)
        if seconds >= COUNTS_AFTER:
            minutes = max(1, round(seconds / 60))
            self.store.add_play(running.game['id'], minutes, time.time())
            self.store.save()
        if detail:
            self.last_log = running.session.log
            self.add_event('error', f'{title} stopped with a problem', detail, {'label': 'Show log', 'open': 'log'})
        elif seconds >= COUNTS_AFTER:
            self.add_event('toast', '', f'Added {playtime(max(1, round(seconds / 60)))} to {title}')
        else:
            self.add_event('toast', '', f'Closed {title}')
        self.rev += 1  # Time played, last played and save slots
        if self.online is not None and self.online.playing:
            self.online.game_ended(detail)

    # ----- Online play -------------------------------------------------------------------------

    def close_online(self):
        if self.online is not None:
            self.online.close()
            self.online = None

    def online_action(self, action, data):
        with self.lock:
            if action == 'open':
                game = self.game(data.get('id'))
                if not lobby.online_mode(game):
                    return {'ok': False, 'message': f"{game['title']} has no online play here."}
                if game.get('unavailable') or not self.is_owned(game):
                    return {'ok': False, 'message': 'Still loading your games: try again in a moment.'
                            if self.scanning else 'This game is not in your collection.'}
                if self.online is not None and self.online.game['id'] != game['id']:
                    self.close_online()
                if self.online is None:
                    self.online = _online_panel()(self, game)
                return {'ok': True, 'online': self.online_state()}
            panel = self.online
            if panel is None:
                return {'ok': False, 'message': 'Online play is closed.'}
            if isinstance(data.get('name'), str):
                panel.name = lobby.clean_name(data['name'])
            if isinstance(data.get('mode'), str) and data['mode'] in panel.modes and panel.hub is None \
                    and panel.guest is None:
                panel.mode = data['mode']
            if isinstance(data.get('code'), str):
                panel.address = ' '.join(data['code'].split())[:64]
            if action == 'close':
                self.close_online()
            elif action == 'host':
                panel.host()
            elif action == 'join':
                panel.join()
            elif action == 'room':
                index = data.get('index')
                if type(index) is not int or not 0 <= index < len(panel.rooms):
                    return {'ok': False, 'message': 'That room has gone.', 'online': self.online_state()}
                panel.join_room(panel.rooms[index])
            elif action == 'visible':
                if panel.hub is not None:
                    panel.hub.visible = bool(data.get('visible'))
            elif action == 'start':
                panel.start()
            elif action in ('leave', 'cancel'):
                panel.leave()
            elif action == 'setup':
                panel._setup()
            elif action not in ('mode', 'name'):
                raise ValueError('Unknown online action')
            return {'ok': True, 'online': self.online_state()}

    def online_state(self):
        panel = self.online
        if panel is None:
            return None
        import netguard
        from online_panel import DESCRIPTIONS, GUIDES, MODE_LABELS
        state = {
            'id': panel.game['id'], 'title': panel.game['title'], 'view': panel.view, 'mode': panel.mode,
            'modes': [{'key': m, 'label': MODE_LABELS.get(m, m)} for m in panel.modes],
            'description': DESCRIPTIONS.get(panel.mode, ''), 'wfc_note': panel.wfc_note or '',
            'name': panel.name, 'message': panel.message, 'playing': panel.playing, 'macos': compat.MACOS,
            'picked': panel.picked['name'] if panel.picked else None,
            'rooms': [{'name': room.get('name', ''), 'game': room.get('game', ''), 'wfc': room.get('mode') == 'wfc',
                       'members': room.get('members', 0), 'players': room.get('players', 2)}
                      for room in panel.rooms[:8]],
        }
        if panel.view == 'preparing':
            firewall = panel.firewall
            state['getting_ready'] = firewall.state is None and firewall.busy and not firewall.asked
        hub = panel.hub
        if hub is not None and panel.view == 'hosting':
            code, reach = hub.invite()
            status = hub.upnp_status or 'Players on your home network can join with this code.'
            room = hub.state()
            issue = netguard.problem(panel.mode, hub.guard(), panel.firewall)
            state.update({
                'code': code, 'status': status,
                'tone': 'wait' if status.endswith('…') else 'ok' if reach == 'internet' else 'warn',
                'guide': GUIDES[panel.mode][0] if panel.mode in GUIDES else '',
                'problem': {'text': issue[0], 'fixable': bool(issue[1]) and not panel.firewall.busy} if issue else None,
                'members': room['members'], 'capacity': room['players'], 'notes': list(hub.notes)[-2:],
                'ready': sum(1 for m in room['members'] if not m['host'] and not m['problem']),
                'room_playing': room['playing'], 'visible': bool(hub.visible),
            })
        guest = panel.guest
        if guest is not None and panel.view == 'joined':
            room = guest.state or {}
            host = room.get('host', 'The host')
            mine = next((m for m in room.get('members', ()) if m.get('id') == guest.member), None)
            tone = 'ok'
            if panel.playing:
                status = 'Playing…'
            elif mine and mine.get('problem'):
                status, tone = mine['problem'], 'error'
            elif room.get('playing'):
                status = 'The others are playing; the next game will include you.'
            else:
                status = f'Waiting for {room.get("host", "the host")} to start the game…'
            state.update({
                'host': host, 'game': room.get('game', ''), 'status': status, 'tone': tone,
                'guide': GUIDES[panel.mode][1].replace('{host}', room.get('host', 'the host'))
                if panel.mode in GUIDES else '',
                'error': guest.error or '', 'members': room.get('members', []), 'capacity': room.get('players', 2),
            })
        return state

    # ----- Updates ---------------------------------------------------------------------------------

    def update_state(self):
        updates = self.updates
        release = updates.release
        holding = None
        if updates.state == 'ready' and self.install_when_ready and not self.restarting:
            holding = 'game' if self.running is not None else 'online' if self.online is not None else None
        return {'state': updates.state, 'current': version_tag(self.build.version) if self.build else None,
                'latest': version_tag(release.version) if release else None, 'progress': updates.progress,
                'stage': updates.stage, 'message': updates.message if updates.state == 'failed' else '',
                'wanted': self.install_when_ready, 'holding': holding, 'restarting': self.restarting}

    def update_action(self, action):
        with self.lock:
            updates = self.updates
            if action == 'install':
                if updates.state in ('available', 'failed') and updates.release is not None:
                    if not updates.can_install():
                        page = updates.release.page
                        if page.startswith('https://github.com/'):
                            open_with_system(page)
                        return {'ok': False, 'page': True,
                                'message': f"This copy can't update itself where it is, so the download page for "
                                           f'{version_tag(updates.release.version)} is open in your browser.'}
                    self.install_when_ready = True
                    updates.install()
                    return {'ok': True, 'update': self.update_state()}
                if updates.state in ('downloading', 'ready'):
                    self.install_when_ready = True
                    return {'ok': True, 'update': self.update_state()}
                return {'ok': False, 'message': 'There is no update to install.'}
            if action == 'cancel':
                stopped = updates.cancel()
                if stopped:
                    self.install_when_ready = False
                return {'ok': stopped, 'update': self.update_state()}
            raise ValueError('Unknown update action')

    def _follow_updates(self):
        if (self.updates.state == 'ready' and self.install_when_ready and not self.restarting
                and self.running is None and self.online is None):
            self.restarting = True
            self.install_when_ready = False
            threading.Thread(target=self._install, name='update-install', daemon=True).start()

    def _install(self):
        time.sleep(RESTART_PAUSE)  # The page shows its restart screen
        try:
            self.updates.finish(relaunch=True)
        except OSError as exc:
            with self.lock:
                self.restarting = False
            self.add_event('error', "The update didn't install", str(exc))
            return
        self.close_window()  # The helper puts the new version in place once this has quit, then starts it

    # ----- Everything else the page asks ---------------------------------------------------------

    def open(self, what):
        if what == 'roms':
            folder = getattr(self.library, 'rom_dir', None)
            if folder is None:
                return {'ok': False, 'message': 'This copy has no games folder.'}
            try:
                Path(folder).mkdir(parents=True, exist_ok=True)
                open_with_system(folder)
            except OSError as exc:
                return {'ok': False, 'message': f"Couldn't open the games folder: {exc}"}
            return {'ok': True}
        targets = {'log': self.last_log, 'update-log': self.updates.log_file if self.updates.data_dir else None}
        if what in targets:
            target = targets[what]
            if target is None or not Path(target).is_file():
                return {'ok': False, 'message': 'There is no log to show.'}
            try:
                open_with_system(target)
            except OSError as exc:
                return {'ok': False, 'message': f"Couldn't open the log: {exc}"}
            return {'ok': True}
        if what == 'releases':
            repository = self.build.repository if self.build else updater.DEFAULT_REPOSITORY
            open_with_system(f'https://github.com/{repository}/releases')
            return {'ok': True}
        raise ValueError('Unknown thing to open')

    def notes(self, force=False):
        self.releases.refresh(force=force)
        return self.releases.snapshot()

    def page_ready(self, report):
        self.report = report if isinstance(report, dict) else {}
        self.ready.set()

    def state_payload(self, after=None):
        with self.lock:
            if type(after) is int and after > self.shown_events:
                self.shown_events = min(after, self.event_id)
            return {
                'rev': self.rev, 'covers': self.cover_seq, 'scanning': self.scanning,
                'scan': list(self.scan_progress),
                'events': [e for e in self.events if type(after) is not int or e['id'] > after],
                'session': self.session_state(), 'update': self.update_state(), 'online': self.online_state(),
            }

    def boot_payload(self):
        """What the screens need to draw the library the moment they start."""
        with self.lock:
            return {'version': version_tag(self.build.version) if self.build else None,
                    'theme': self.store.theme, 'platform': sys.platform, 'library': self.library_payload(),
                    'state': self.state_payload(), 'after': self.shown_events, 'probe': self.probe}


# ----- The bridge between the screens and the app --------------------------------------------------

class UnknownRequest(Exception):
    pass


def _number(value):
    """A whole number from the screens, or -1."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return -1


class Bridge:
    """What the library's screens can ask of the app.

    pywebview gives the screens this object's public methods, get and post, as window.pywebview.api.get and
    .post (the page's RPApp.get and RPApp.post), and runs each call on a thread of its own. Its own
    attributes start with _ so that pywebview offers the screens nothing else. Every answer is
    {'data': ...}, or {'error': message, 'status': code} for a request the app can't take."""

    def __init__(self, backend):
        self._backend = backend

    def get(self, name, query=None):
        return self._answer(self._get, name, query)

    def post(self, name, data=None):
        return self._answer(self._post, name, data)

    @staticmethod
    def _answer(handler, name, data):
        if data is None:
            data = {}
        if not isinstance(name, str):
            return {'error': 'Unknown request', 'status': 404}
        if not isinstance(data, dict):
            return {'error': 'Not an object', 'status': 400}
        try:
            return {'data': handler(name, data)}
        except UnknownRequest:
            return {'error': 'Unknown request', 'status': 404}
        except ValueError as exc:
            return {'error': str(exc), 'status': 400}
        except Exception:
            traceback.print_exc()
            return {'error': "Retro Pocket couldn't do that", 'status': 500}

    def _get(self, name, query):
        backend = self._backend
        if name == 'boot':
            return backend.boot_payload()
        if name == 'state':
            after = _number(query.get('after'))
            return backend.state_payload(after if after >= 0 else None)
        if name == 'library':
            return backend.library_payload()
        if name == 'covers':
            return backend.covers_since(_number(query.get('since')))
        if name == 'notes':
            return backend.notes()
        raise UnknownRequest(name)

    def _post(self, name, data):
        backend = self._backend
        if name == 'ready':
            backend.page_ready(data)
            return {'ok': True}
        if name == 'error':
            text = ' '.join(str(data.get(key, ''))[:600] for key in ('message', 'source', 'line', 'stack'))
            print(f'Page error: {text}', file=sys.stderr)
            return {'ok': True}
        if name == 'favorite':
            backend.set_favorite(data.get('id'), bool(data.get('fav')))
            return {'ok': True}
        if name == 'theme':
            backend.set_theme(data.get('theme'))
            return {'ok': True}
        if name == 'view':
            backend.set_view(bool(data.get('all')))
            return {'ok': True}
        if name == 'play':
            slot = data.get('slot')
            return backend.play(data.get('id'), slot)
        if name == 'stop':
            return backend.stop(bool(data.get('force')))
        if name == 'player':
            return backend.player_command(data.get('command'), data.get('slot'))
        if name == 'update':
            return backend.update_action(data.get('action'))
        if name == 'online':
            return backend.online_action(data.get('action'), data)
        if name == 'open':
            return backend.open(data.get('what'))
        if name == 'rescan':
            backend.rescan()
            return {'ok': True}
        if name == 'notes':
            return backend.notes(force=True)
        raise UnknownRequest(name)


def page_url(theme=None):
    """The address the window opens: index.html in the app's folder, marked as the app's (#app=1), with the
    light or dark choice when there is one, so the very first paint is in the right colours. (After a #, not
    a ?: on Windows, pywebview hands the address over as a .NET Uri, which reads a ? in a file: address as
    part of the file's name.)"""
    url = file_url(UI_DIR / 'index.html') + '#app=1'
    return url + f'&theme={theme}' if theme in ('light', 'dark') else url


# ----- The window ---------------------------------------------------------------------------------

def load_webview():
    """(webview module, GUI name) for this computer; Unavailable where there is no usable web view."""
    if not (UI_DIR / 'index.html').is_file():
        raise Unavailable('the library page is missing')
    linux = sys.platform.startswith('linux')
    if linux and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        raise Unavailable('there is no display')
    if linux:
        # WebKitGTK's DMA-BUF drawing leaves the window blank with some graphics drivers and in virtual
        # machines, while the page itself runs (so it reports in, and the classic window never takes over).
        os.environ.setdefault('WEBKIT_DISABLE_DMABUF_RENDERER', '1')
    try:
        import logging
        import webview
        from webview.guilib import initialize  # (webview.guilib itself is None until the window starts)
        if not os.environ.get('PYWEBVIEW_LOG'):
            logging.getLogger('pywebview').setLevel(logging.ERROR)
        gui = 'gtk' if linux else None
        lib = initialize(gui)  # Picks the platform's web view; webview.start() reuses it
        quiet_bridge_threads()
    except Exception as exc:
        raise Unavailable(f'no web view ({exc})') from exc
    if getattr(lib, 'renderer', None) not in ('edgechromium', 'wkwebview', 'gtkwebkit2', 'qtwebengine'):
        raise Unavailable(f"the web view ({getattr(lib, 'renderer', 'unknown')}) can't show the page")
    return webview, gui


class _BridgeThread(threading.Thread):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('daemon', True)
        super().__init__(*args, **kwargs)


def quiet_bridge_threads():
    """pywebview sets up its JavaScript bridge, and answers each of the screens' calls, from threads that wait
    for the web view with no time limit. If the window closes first (on a Mac: right after the page
    reported in), the answer never comes and that thread kept the program from ending. Its threads are
    now daemons, which don't hold the program up."""
    import webview.util
    if webview.util.Thread is threading.Thread:
        webview.util.Thread = _BridgeThread


def window_icon():
    """The icon file for pywebview: the .ico on Windows, a PNG on Linux (GTK can't read the .ico's
    compressed images, and the window it can't make never appears). None in the Mac app, whose bundle
    has its own; from source on a Mac, the PNG."""
    if compat.WINDOWS:
        path = ICON
    elif compat.MACOS and compat.bundle_of(sys.executable) is not None:
        return None
    else:
        path = ICON_PNG
    return str(path) if path.is_file() else None


def end_gui(gui):
    """End the web view's event loop when its window never appeared, so there is no window to close."""
    if gui == 'gtk':
        from gi.repository import GLib
        from webview.platforms import gtk as gtk_platform
        app = getattr(gtk_platform, '_app', None)
        if app is not None:
            GLib.idle_add(app.quit)
    elif compat.MACOS:
        import AppKit
        from PyObjCTools import AppHelper
        AppHelper.callAfter(AppKit.NSApplication.sharedApplication().stop_, None)
        wake_mac_app()


def watch_start(backend, window, gui, check=False):
    """The page reports in within READY_TIMEOUT; if not, its window goes and the classic window opens."""
    if backend.ready.wait(READY_TIMEOUT):
        if check:
            print('UI check: the page reported in; closing the window', file=sys.stderr)
            backend.close_window()
        return
    if backend.quit.is_set():
        return
    backend.timed_out = True
    print(f"The library page didn't start within {READY_TIMEOUT} seconds", file=sys.stderr)
    if window.events.shown.is_set():
        backend.close_window()
        return
    print('Its window never appeared', file=sys.stderr)
    backend.quit.set()
    try:
        end_gui(gui)
    except Exception:
        traceback.print_exc()


def wake_mac_app():
    """After the page closes its own window on a Mac: let the app's event loop end.

    pywebview ends it with -[NSApplication stop:] once the last window has closed, from a queued call.
    Apple's documentation for stop: says the app checks for it only after it dispatches an actual event,
    and a window closed without a click (to update, or after the start-up check) brings none: the
    program would stay running with no window. So, queued behind the close, post an event."""
    import AppKit
    from PyObjCTools import AppHelper

    def post():
        event = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            getattr(AppKit, 'NSEventTypeApplicationDefined', 15), (0.0, 0.0), 0, 0.0, 0, None, 0, 0, 0)
        AppKit.NSApplication.sharedApplication().postEvent_atStart_(event, False)
    AppHelper.callAfter(post)


def window_size(webview):
    try:
        screen = webview.screens[0]
        width, height = screen.width, screen.height
    except Exception:
        width, height = 1440, 900
    return max(800, min(1320, int(width * 0.86))), max(600, min(880, int(height * 0.86)))


def run(library, core_path=None, *, show_all=False, download_covers=True, check_updates=True, check=False):
    """Show the library in its window until it closes; the exit status. Unavailable: use the classic window."""
    if check:
        # The start-up check must end by itself: should it ever hang, say where, and stop
        import faulthandler
        faulthandler.dump_traceback_later(READY_TIMEOUT + 90, exit=True)
    webview, gui = load_webview()
    if check:
        print(f'UI check: opening the library in a hidden window ({gui or sys.platform})', file=sys.stderr)
    backend = Backend(library, core_path, show_all=show_all, download_covers=download_covers,
                      check_updates=check_updates)
    probe_dir = None
    try:
        if check:
            probe_dir, backend.probe = cover_probe()
        backend.start()
        theme = backend.store.theme
        dark = theme == 'dark' or (theme is None and system_dark())
        width, height = window_size(webview)
        window = webview.create_window(
            'Retro Pocket', page_url(theme), js_api=Bridge(backend), width=width, height=height,
            min_size=(800, 600), hidden=check, background_color='#111215' if dark else '#F2F3F5',
            text_select=False)
        backend.window = window
        threading.Thread(target=watch_start, args=(backend, window, gui, check), name='page-watch',
                         daemon=True).start()
        try:
            webview.start(gui=gui, private_mode=True, icon=window_icon())
        except Exception as exc:
            if backend.ready.is_set():
                raise
            traceback.print_exc()
            raise Unavailable(f"the window couldn't open ({exc})") from exc
    finally:
        backend.close()
        if probe_dir is not None:
            shutil.rmtree(probe_dir, ignore_errors=True)
    if check:
        print('UI check: the window closed', file=sys.stderr)
        return check_result(backend)
    if backend.timed_out:
        raise Unavailable("the library didn't start")
    return 0


def cover_probe():
    """--check-ui: (folder, probe) for a picture loaded the way covers are, from its own place on disk (a
    copy of the app icon, in a folder whose name has a space and an accent). The folder is deleted after."""
    folder = Path(tempfile.mkdtemp(prefix='retro-pocket-cover-check-'))
    picture = folder / 'Box art é' / 'cover.png'
    picture.parent.mkdir()
    shutil.copyfile(ICON_PNG, picture)
    return folder, {'cover': file_url(picture, picture.stat().st_mtime_ns)}


def check_result(backend):
    """--check-ui: whether the library started, with its fonts and pictures, and without errors."""
    report = backend.report
    if not backend.ready.is_set() or report is None:
        print('UI check: the page did not start', file=sys.stderr)
        return 1
    print('UI check:', json.dumps(report, ensure_ascii=False))
    fonts = report.get('fonts') or {}
    problems = [f'font {name} did not load' for name, ok in fonts.items() if not ok]
    if not fonts:
        problems.append('the page reported no fonts')
    problems += [f'page error: {error}' for error in report.get('errors') or ()]
    if not report.get('rendered'):
        problems.append('the library did not render')
    if backend.probe and report.get('cover') is not True:
        problems.append('a cover picture did not load')
    for problem in problems:
        print(f'UI check: {problem}', file=sys.stderr)
    return 1 if problems else 0
