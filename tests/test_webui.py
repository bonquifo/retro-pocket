"""The library window (webui.py): its bridge to the app, its backend and how it opens, with a stand-in
library and stand-in games."""
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import url2pathname
import zlib

import patch_notes
import savestates
import updater
import webui


def png(width, height):
    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    rows = b''.join(b'\0' + b'\x80\x40\x20\xff' * width for _ in range(height))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def jpeg_head(width, height):
    app0 = b'\xff\xe0' + struct.pack('>H', 16) + b'JFIF\0\x01\x01\x00\x00\x01\x00\x01\x00\x00'
    sof = b'\xff\xc0' + struct.pack('>HBHH', 17, 8, height, width) + b'\x03' + b'\x01\x11\x00' * 3
    return b'\xff\xd8' + app0 + sof + b'\xff\xd9' + b'\0' * 16


def games():
    return [
        {'id': 'gb-one', 'title': 'Game One', 'platform': 'GB', 'year': 1990, 'developer': 'Studio',
         'genre': 'Puzzle', 'players': 2, 'variants': [{'size': 1024, 'label': 'USA'}]},
        {'id': 'nds-two', 'title': 'Game Two', 'platform': 'NDS', 'year': 2005,
         'variants': [{'size': 100}, {'size': 200}]},
        {'id': 'gb-gone', 'title': 'Not Here', 'platform': 'GB', 'year': 1991},
        {'id': 'wiiu-x', 'title': 'Locked', 'platform': 'Wii U', 'year': 2013, 'unavailable': 'Needs your console'},
        {'id': 'odd-sys', 'title': 'Odd', 'platform': 'Zeebo', 'year': 2009},
    ]


class FakeLibrary:
    """What webui.Backend uses of library.Library."""

    def __init__(self, root, rom_dir=None):
        self.root = Path(root)
        self.rom_dir = rom_dir
        self.games = games()
        self.files = {}
        self.scan_hook = None

    def own(self, game_id, data=b'rom data'):
        folder = Path(self.rom_dir or self.root / 'roms')
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'{game_id}.bin'
        path.write_bytes(data)
        self.files[game_id] = path
        return path

    def path(self, game):
        return self.root / 'imported' / f"{game['id']}.bin"

    def found(self, game):
        return self.files.get(game['id'])

    def source(self, game):
        stored = self.path(game)
        return stored if stored.is_file() else self.found(game) or stored

    def release(self, game):
        return 'USA' if game['id'] in self.files else None

    def scan(self, progress=None):
        if self.scan_hook is not None:
            self.scan_hook(progress)


class FakeProcess:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code


class FakeSession:
    def __init__(self, log=None):
        self.process, self.log, self.stops = FakeProcess(), log, []

    def request_stop(self, force=False):
        self.stops.append(force)


class FakeUpdates:
    def __init__(self, root):
        self.state, self.release, self.progress, self.stage, self.message = 'idle', None, 0.0, 'download', ''
        self.data_dir, self.log_file = root, root / 'logs' / 'update.log'
        self.installable, self.installs, self.cancels, self.finishes = True, 0, 0, []
        self.previous, self.finish_error = None, None

    def start(self):
        pass

    def can_install(self):
        return self.installable

    def install(self):
        self.installs += 1
        self.state = 'downloading'

    def cancel(self):
        self.cancels += 1
        if self.state == 'downloading':
            self.state = 'available'
            return True
        return False

    def finish(self, relaunch=True):
        self.finishes.append(relaunch)
        if self.finish_error:
            raise self.finish_error


def wait_for(check, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return False


class BackendCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = [1000.0]
        self.library = FakeLibrary(self.tmp / 'data')
        self.library.root.mkdir()
        self.opened = []
        self.enterContext(patch('webui.open_with_system', side_effect=self.opened.append))
        self.enterContext(patch('webui.print', create=True))  # What it logs on purpose
        self.backend = self.make_backend()

    def make_backend(self, **options):
        options.setdefault('build', updater.Installation('1.0.0', 'windows', 'Retro-Pocket-Windows.zip',
                                                         'someone/retro-pocket', self.tmp / 'app'))
        backend = webui.Backend(self.library, download_covers=False, check_updates=False,
                                clock=lambda: self.now[0], **options)
        self.addCleanup(backend.quit.set)
        return backend

    def payload(self, game_id):
        return next(g for g in self.backend.library_payload()['games'] if g['id'] == game_id)


class OnlineStateTest(BackendCase):
    def test_a_guest_getting_back_into_the_room_says_so(self):
        import importlib.util
        if importlib.util.find_spec('pygame') is None:  # The room's status comes from online_panel, which needs it
            self.skipTest('pygame-ce not installed')
        import lobby
        guest = SimpleNamespace(state={'host': 'Ana', 'game': 'Test Kart', 'members': [], 'players': 2},
                                member=1, error='', rejoining=True)
        self.backend.online = SimpleNamespace(
            game={'id': 'snes-x', 'title': 'Test Kart'}, view='joined', mode='lockstep', modes=['lockstep'],
            wfc_note='', name='Me', message='', playing=True, picked=None, rooms=[], hub=None, guest=guest)
        state = self.backend.online_state()
        self.assertEqual((state['status'], state['tone']), (lobby.REJOINING, 'wait'))
        guest.rejoining = False
        self.assertEqual(self.backend.online_state()['status'], 'Playing…')


class HelpersTest(unittest.TestCase):
    def test_image_sizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'a.png').write_bytes(png(3, 5))
            (folder / 'b.jpg').write_bytes(jpeg_head(160, 120))
            (folder / 'c.gif').write_bytes(b'GIF89a')
            self.assertEqual(webui.image_size(folder / 'a.png'), (3, 5))
            self.assertEqual(webui.image_size(folder / 'b.jpg'), (160, 120))
            self.assertIsNone(webui.image_size(folder / 'c.gif'))
            self.assertIsNone(webui.image_size(folder / 'missing.png'))

    def test_addresses_of_files_on_this_computer(self):
        # Covers are loaded straight from disk, wherever they are: any name must survive the trip
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'Box art é #1' / 'cover 50%.png'
            url = webui.file_url(path, 123)
            parts = urlsplit(url)
            self.assertEqual((parts.scheme, parts.query, parts.fragment), ('file', 'v=123', ''))
            self.assertNotIn(' ', url)
            self.assertEqual(Path(url2pathname(parts.path)), path)
            self.assertEqual(webui.file_url(path), url.split('?')[0])

    def test_the_window_opens_the_app_s_own_files(self):
        url = webui.page_url()
        parts = urlsplit(url)
        # After a #, not a ?: .NET's Uri (pywebview's way to WebView2) takes a ? as part of the file's name
        self.assertEqual((parts.scheme, parts.query, parts.fragment), ('file', '', 'app=1'))
        self.assertEqual(Path(url2pathname(parts.path)), (webui.UI_DIR / 'index.html').absolute())
        self.assertEqual(urlsplit(webui.page_url('dark')).fragment, 'app=1&theme=dark')
        self.assertEqual(urlsplit(webui.page_url('light')).fragment, 'app=1&theme=light')
        self.assertEqual(urlsplit(webui.page_url('blue')).fragment, 'app=1')

    def test_words_for_the_page(self):
        self.assertEqual([webui.playtime(m) for m in (0, 59, 60, 61, 125)],
                         ['0 min', '59 min', '1 h', '1 h 1 min', '2 h 5 min'])
        self.assertEqual([webui.version_tag(v) for v in ('1.2.3', 'v1.2.3', None)], ['v1.2.3', 'v1.2.3', None])

    def test_exit_details_leave_out_file_paths(self):
        self.assertIsNone(webui.exit_detail(0, None))
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'launch.log'
            log.write_text('noise\nRETRO_POCKET_ERROR: The game file is damaged\n')
            self.assertEqual(webui.exit_detail(1, log), 'The game file is damaged')
            log.write_text('nothing useful\n')
            detail = webui.exit_detail(1, log)
            self.assertTrue(detail.startswith('The emulator stopped ('), detail)
            self.assertNotIn(tmp, detail)

    def test_the_ui_check_needs_fonts_a_library_and_no_errors(self):
        backend = type('B', (), {})()
        backend.ready, backend.report, backend.probe = threading.Event(), None, None
        with patch('webui.print', create=True):
            self.assertEqual(webui.check_result(backend), 1)
            backend.ready.set()
            good = {'fonts': {'Anton': True, 'Azeret Mono': True}, 'rendered': True, 'errors': []}
            backend.report = good
            self.assertEqual(webui.check_result(backend), 0)
            for bad in ({**good, 'fonts': {'Anton': False}}, {**good, 'fonts': {}}, {**good, 'rendered': False},
                        {**good, 'errors': ['TypeError: x is undefined']}):
                backend.report = bad
                self.assertEqual(webui.check_result(backend), 1, bad)
            # The start-up check's picture, loaded the way covers are
            backend.probe = {'cover': 'file:///check/cover.png'}
            for cover, result in ((True, 0), (False, 1), (None, 1)):
                backend.report = {**good, 'cover': cover}
                self.assertEqual(webui.check_result(backend), result, cover)
            backend.report = good
            self.assertEqual(webui.check_result(backend), 1)


class PageFilesTest(unittest.TestCase):
    """The page in frontend/ui/catalog: it loads only its own files, and runs no inline script."""

    def test_the_page_loads_only_its_own_files(self):
        page = (webui.UI_DIR / 'index.html').read_text(encoding='utf-8')
        scripts = re.findall(r'<script\b([^>]*)>(.*?)</script>', page, re.S)
        self.assertEqual([re.search(r'src="([^"]+)"', a).group(1) for a, _ in scripts],
                         ['js/theme.js', 'js/backend.js', 'js/retro-pocket-data.js', 'js/catalog.js'])
        self.assertEqual([body.strip() for _, body in scripts], [''] * 4)  # The policy allows no inline script
        self.assertNotIn('rp-boot', page)  # What the app knows comes through the bridge
        for name in ('index.html', 'css/catalog.css', 'css/fonts.css'):
            text = (webui.UI_DIR / name).read_text(encoding='utf-8')
            # Nothing from the internet
            self.assertIsNone(re.search(r'(?:src|href)="(?:https?:)?//|url\(["\']?(?:https?:)?//|@import', text), name)

    def test_the_page_s_security_policy(self):
        theme = (webui.UI_DIR / 'js' / 'theme.js').read_text(encoding='utf-8')
        policy = ''.join(re.findall(r'"([^"]*)"', theme.split('csp.content =')[1].split(';\n')[0]))
        directives = dict(d.strip().split(' ', 1) for d in policy.split(';') if d.strip())
        self.assertEqual(directives['default-src'], "'none'")
        self.assertEqual(directives['script-src'], "file: 'unsafe-eval'")  # eval: pywebview's bridge needs it
        self.assertEqual((directives['img-src'], directives['font-src']), ('file: data:', 'file:'))
        self.assertEqual((directives['connect-src'], directives['base-uri']), ("'none'", "'none'"))
        self.assertNotIn('http', policy)

    def test_everything_the_page_loads_is_there(self):
        page = (webui.UI_DIR / 'index.html').read_text(encoding='utf-8')
        wanted = re.findall(r'(?:src|href)="([^"#:]+)"', page)
        self.assertIn('js/catalog.js', wanted)
        css = (webui.UI_DIR / 'css' / 'fonts.css').read_text(encoding='utf-8')
        fonts = [str(Path('css', url)) for url in re.findall(r'url\("([^"]+)"\)', css)]
        self.assertTrue(fonts)
        for name in wanted + [os.path.normpath(f) for f in fonts]:
            path = Path(os.path.normpath(webui.UI_DIR / name))
            relative = path.relative_to(webui.UI_DIR).as_posix()
            self.assertTrue(path.is_file(), name)
            self.assertTrue(relative.startswith(webui.PAGE_FOLDERS), relative)  # The builds carry these

    def test_the_window_icon(self):
        self.assertTrue(webui.ICON.is_file())
        self.assertEqual(webui.ICON.read_bytes()[:4], b'\0\0\1\0')

    def test_each_system_gets_an_icon_it_can_read(self):
        # GTK can't read the .ico's compressed images: a PNG there, or the window never appears
        self.assertEqual(webui.ICON_PNG.read_bytes()[:8], b'\x89PNG\r\n\x1a\n')
        cases = ((True, False, 'C:/Retro Pocket/python/pythonw.exe', str(webui.ICON)),
                 (False, False, '/opt/retro-pocket/.venv/bin/python', str(webui.ICON_PNG)),
                 (False, True, '/Applications/Retro Pocket.app/Contents/MacOS/python3.12', None),
                 (False, True, '/Users/someone/retro-pocket/.venv/bin/python', str(webui.ICON_PNG)))
        for windows, mac, executable, expected in cases:
            with self.subTest(executable=executable), patch.object(webui.compat, 'WINDOWS', windows), \
                    patch.object(webui.compat, 'MACOS', mac), patch.object(webui.sys, 'executable', executable):
                self.assertEqual(webui.window_icon(), expected)


class CatalogueDetailsTest(unittest.TestCase):
    """The game page's facts: every game you can play here names its developer and genre."""

    def test_playable_games_have_a_developer_and_genre(self):
        root = Path(__file__).resolve().parents[1]
        for path in sorted(root.glob('catalog*.json')):
            for game in json.loads(path.read_text(encoding='utf-8')):
                for key in ('developer', 'genre'):
                    value = game.get(key)
                    if path.name == 'catalog-unavailable.json' and value is None:
                        continue
                    with self.subTest(game=game['id'], key=key):
                        self.assertIsInstance(value, str)
                        self.assertEqual(value, value.strip())
                        self.assertTrue(value)


class LibraryPayloadTest(BackendCase):
    def test_games_systems_and_what_you_have(self):
        self.assertEqual(self.backend.library_payload()['games'], [])  # Nothing in the ROM folder yet
        self.library.own('gb-one', b'x' * 777)
        self.library.own('nds-two', b'x' * 50)
        self.library.own('odd-sys')
        self.library.own('wiiu-x')  # A dump of a game that can't be played here
        data = self.backend.library_payload()
        # Only the games in the ROM folder, each with its number in the catalogue
        self.assertEqual([(g['id'], g['no']) for g in data['games']],
                         [('gb-one', '001'), ('nds-two', '002'), ('odd-sys', '005')])
        self.assertNotIn('show_all', data)
        one, two, odd = data['games']
        self.assertTrue(all(g['owned'] and not g['unavailable'] for g in data['games']))
        self.assertEqual((one['bytes'], one['approx']), (777, False))  # Your copy's size
        self.assertEqual((two['bytes'], two['approx']), (50, False))
        self.assertEqual((one['states'], one['saves']), (True, [None] * 4))
        self.assertEqual((two['states'], two['saves']), (False, None))  # melonDS keeps its own
        self.assertEqual((one['players'], two['players']), ('1–2', '1'))
        self.assertEqual((one['dev'], one['genre'], one['release']), ('Studio', 'Puzzle', 'USA'))
        self.assertTrue(one['online'])
        self.assertIsNone(one['cover'])  # The page draws one
        systems = {s['id']: s for s in data['systems']}
        self.assertEqual([s['id'] for s in data['systems']][:3], ['GB', 'NDS', 'Wii U'])
        self.assertEqual(systems['GB']['core'], 'mGBA')
        self.assertEqual(systems['Zeebo']['core'], webui.NOT_PLAYABLE)
        self.assertEqual(systems['Zeebo']['maker'], 'Various makers')

    def test_covers_and_their_changes(self):
        for game_id in ('gb-one', 'nds-two', 'gb-gone'):
            self.library.own(game_id)
        covers = self.library.root / 'covers'
        covers.mkdir()
        (covers / 'gb-one.png').write_bytes(png(30, 40))
        one = self.payload('gb-one')
        parts = urlsplit(one['cover'])  # The window loads it straight from its file
        self.assertEqual(parts.scheme, 'file')
        self.assertEqual(Path(url2pathname(parts.path)), (covers / 'gb-one.png').absolute())
        self.assertRegex(parts.query, r'^v=\d+$')
        self.assertEqual((one['w'], one['h']), (30, 40))
        self.assertIsNone(self.payload('gb-gone')['cover'])
        (covers / 'nds-two.png').write_bytes(b'<svg onload="x()">')  # Not a picture: the page draws one
        self.assertIsNone(self.payload('nds-two')['cover'])
        (covers / 'gb-gone.png').write_bytes(png(10, 10))  # As box art arriving would
        self.backend.box_art.drain = lambda: ['gb-gone']
        self.backend.tick()
        changed = self.backend.covers_since(0)
        self.assertEqual(changed['covers'], 1)
        self.assertEqual([c['id'] for c in changed['changed']], ['gb-gone'])
        self.assertEqual(Path(url2pathname(urlsplit(changed['changed'][0]['cover']).path)),
                         (covers / 'gb-gone.png').absolute())
        self.assertEqual(self.backend.covers_since(1)['changed'], [])

    def test_a_picture_too_big_to_be_a_cover(self):
        self.library.own('gb-one')
        covers = self.library.root / 'covers'
        covers.mkdir()
        (covers / 'gb-one.png').write_bytes(png(30, 40))
        with patch('covers.MAX_IMAGE_BYTES', 100):
            self.assertIsNone(self.payload('gb-one')['cover'])

    def test_saved_slots_show_on_the_page(self):
        self.library.own('gb-one')
        savestates.write_file(savestates.slot_path(self.library.root / 'saves' / 'gb-one', 1), b'state')
        saves = self.payload('gb-one')['saves']
        self.assertEqual([s is None for s in saves], [True, False, True, True])
        self.assertAlmostEqual(saves[1] / 1000, time.time(), delta=60)


class StoreTest(BackendCase):
    def test_favorites_and_theme_are_kept(self):
        self.library.own('gb-one')
        backend = self.backend
        backend.set_favorite('gb-one', True)
        backend.set_favorite('nds-two', True)
        backend.set_favorite('nds-two', False)
        backend.set_theme('dark')
        with self.assertRaises(ValueError):
            backend.set_favorite('no-such-game', True)
        with self.assertRaises(ValueError):
            backend.set_theme('blue')
        again = self.make_backend()
        self.assertEqual((again.store.favorites, again.store.theme), ({'gb-one'}, 'dark'))
        self.assertTrue(self.payload('gb-one')['fav'])
        again.set_theme(None)  # Follow the computer again
        self.assertIsNone(self.make_backend().store.theme)
        saved = json.loads((self.library.root / webui.STATE_FILE).read_text(encoding='utf-8'))
        self.assertEqual(set(saved), {'favorites', 'played', 'theme'})

    def test_a_file_from_when_there_was_a_full_catalogue(self):
        path = self.library.root / webui.STATE_FILE
        path.write_text('{"favorites": ["gb-one"], "played": {}, "theme": "light", "show_all": true}')
        self.library.own('gb-one')
        backend = self.make_backend()
        self.assertEqual((backend.store.favorites, backend.store.theme), ({'gb-one'}, 'light'))
        self.assertEqual([g['id'] for g in backend.library_payload()['games']], ['gb-one'])
        backend.set_theme('dark')
        self.assertNotIn('show_all', json.loads(path.read_text(encoding='utf-8')))

    def test_a_damaged_file_starts_fresh(self):
        path = self.library.root / webui.STATE_FILE
        path.write_text('{"favorites": "gb-one", "played": {"gb-one": {"mins": -5, "last": "x"}, "x": 3}, '
                        '"theme": "neon"}')
        store = webui.Store(path)
        self.assertEqual((store.favorites, store.theme), (set(), None))
        self.assertEqual(store.played, {'gb-one': {'mins': 0, 'last': None}})
        path.write_text('not json')
        self.assertEqual(webui.Store(path).played, {})


class PlayTest(BackendCase):
    def setUp(self):
        super().setUp()
        self.sessions = []
        self.starts = []

        def for_game(library, game, core_path=None, online=None, load_slot=None):
            self.starts.append((game['id'], online, load_slot))
            session = FakeSession(self.log)
            self.sessions.append(session)
            return session
        self.log = None
        self.enterContext(patch.object(webui.EmulatorSession, 'for_game', side_effect=for_game))
        self.library.own('gb-one')
        self.library.own('nds-two')
        self.save_dir = self.library.root / 'saves' / 'gb-one'

    def reply(self, seq=0, ok=True, message='', states=True):
        savestates.write_json(self.save_dir / savestates.REPLY, {
            'seq': seq, 'ok': ok, 'message': message, 'ready': True, 'states': states, 'pid': 4321})

    def test_what_cant_be_played(self):
        backend = self.backend
        self.assertEqual(backend.play('wiiu-x'), {'ok': False, 'message': 'Needs your console'})
        self.assertEqual(backend.play('gb-gone')['message'], 'This game is not in your collection.')
        backend.scanning = True
        self.assertEqual(backend.play('gb-gone')['message'], 'Still loading your games: try again in a moment.')
        backend.scanning = False
        with self.assertRaises(ValueError):
            backend.play('no-such-game')
        for slot in (-1, 4, '1', 1.0):
            with self.assertRaises(ValueError):
                backend.play('gb-one', slot)
        self.assertEqual(backend.play('nds-two', 0)['message'], "This game's emulator keeps its own save states.")
        self.assertEqual(backend.play('gb-one', 0)['message'], 'Slot 1 is empty.')
        self.assertEqual(self.starts, [])

    def test_a_built_in_game_from_start_to_close(self):
        backend = self.backend
        savestates.write_json(self.save_dir / savestates.REPLY, {'seq': 9, 'ready': True})  # From an earlier game
        savestates.write_file(savestates.slot_path(self.save_dir, 2), b'state')
        result = backend.play('gb-one', 2)
        self.assertTrue(result['ok'])
        self.assertEqual(self.starts, [('gb-one', None, 2)])
        self.assertFalse((self.save_dir / savestates.REPLY).exists())
        state = result['session']
        self.assertEqual((state['phase'], state['built_in'], state['states'], state['slot']), ('starting', True, None, 2))
        self.assertEqual(backend.play('nds-two')['message'], 'Close the game that is running first.')
        self.reply(0, True, 'Loaded slot 3')
        state = backend.session_state()
        self.assertEqual((state['phase'], state['states'], state['note'], state['note_ok']),
                         ('playing', True, 'Loaded slot 3', True))
        self.assertEqual(state['emulator'], 'mGBA')
        stopped = backend.stop()
        self.assertEqual((stopped['ok'], stopped['session']['phase'], stopped['session']['force']),
                         (True, 'stopping', False))
        self.now[0] += webui.FORCE_AFTER
        self.assertTrue(backend.session_state()['force'])  # Force close is offered
        backend.stop(force=True)
        self.assertEqual(self.sessions[0].stops, [False, True])
        rev = backend.rev
        self.sessions[0].process.code = 1  # Ended by force: not a problem to report
        backend.tick()
        self.assertIsNone(backend.running)
        self.assertGreater(backend.rev, rev)
        events = backend.state_payload()['events']
        self.assertEqual((events[-1]['kind'], events[-1]['message']), ('toast', 'Closed Game One'))
        self.assertEqual(backend.stop(), {'ok': False, 'message': 'No game is running.'})

    def test_time_played_is_added_and_kept(self):
        backend = self.backend
        backend.play('gb-one')
        backend.running.wall -= 125
        self.sessions[0].process.code = 0
        backend.tick()
        self.assertEqual(backend.state_payload()['events'][-1]['message'], 'Added 2 min to Game One')
        one = self.payload('gb-one')
        self.assertEqual(one['mins'], 2)
        self.assertAlmostEqual(one['last'] / 1000, time.time(), delta=60)
        self.assertEqual(self.make_backend().store.played['gb-one']['mins'], 2)

    def test_a_game_that_stops_with_a_problem(self):
        self.log = self.tmp / 'launch.log'
        self.log.write_text('RETRO_POCKET_ERROR: The core could not load the game\n')
        backend = self.backend
        backend.play('gb-one')
        self.sessions[0].process.code = 1
        backend.tick()
        event = backend.state_payload()['events'][-1]
        self.assertEqual((event['kind'], event['title'], event['message']),
                         ('error', 'Game One stopped with a problem', 'The core could not load the game'))
        self.assertEqual(event['action'], {'label': 'Show log', 'open': 'log'})
        self.assertEqual(backend.open('log'), {'ok': True})
        self.assertEqual(self.opened, [self.log])

    def test_another_emulator_runs_on_its_own(self):
        backend = self.backend
        backend.play('nds-two')
        state = backend.session_state()
        self.assertEqual((state['phase'], state['built_in'], state['states']), ('starting', False, False))
        self.now[0] += webui.PLAYING_AFTER
        self.assertEqual(backend.session_state()['phase'], 'playing')
        self.assertEqual(backend.player_command('save', 0),
                         {'ok': False, 'message': "Use melonDS's own menu for that."})

    def test_save_load_and_reset_reach_the_player(self):
        backend = self.backend
        backend.play('gb-one')
        stop = threading.Event()
        self.addCleanup(stop.set)

        def player():  # The built-in player's side (handheld_player.Control), in short
            seen = 0
            self.reply(0)
            while not stop.is_set():
                command = savestates.read_json(self.save_dir / savestates.CONTROL)
                if command and command['seq'] > seen:
                    seen = command['seq']
                    if command['command'] == 'save':
                        savestates.write_file(savestates.slot_path(self.save_dir, command['slot']), b'state')
                    self.reply(seen, True, f"{command['command']} {command['slot']}")
                time.sleep(0.01)
        threading.Thread(target=player, daemon=True).start()
        self.assertTrue(wait_for(lambda: backend.session_state()['phase'] == 'playing'))
        rev = backend.rev
        saved = backend.player_command('save', 1)
        self.assertEqual((saved['ok'], saved['message']), (True, 'save 1'))
        self.assertEqual([s is None for s in saved['saves']], [True, False, True, True])
        self.assertGreater(backend.rev, rev)  # The game's page shows the new slot
        self.assertEqual(backend.player_command('load', 1)['message'], 'load 1')
        self.assertEqual(backend.player_command('reset')['message'], 'reset None')
        with patch('webui.allow_foreground') as allow:
            self.assertTrue(backend.player_command('focus')['ok'])
        allow.assert_called_once_with(4321)
        for command, slot in (('eject', None), ('save', None), ('load', 4), ('save', True)):
            with self.assertRaises(ValueError):
                backend.player_command(command, slot)

    def test_a_player_that_doesnt_answer(self):
        backend = self.backend
        backend.play('gb-one')
        with patch('webui.COMMAND_TIMEOUT', 0.3):
            self.assertEqual(backend.player_command('reset')['message'], "The game didn't answer. Try again in a moment.")
        self.sessions[0].process.code = 0
        self.assertEqual(backend.player_command('reset')['message'], 'The game has closed.')
        backend.tick()
        self.assertEqual(backend.player_command('reset')['message'], 'No game is running.')


class ScanTest(BackendCase):
    def make_backend(self, **options):
        self.library.rom_dir = self.tmp / 'roms'
        return super().make_backend(**options)

    def test_games_show_up_while_the_folder_is_checked(self):
        backend = self.backend
        self.assertTrue(backend.scanning)
        revs = []

        def scan(progress):
            self.library.own('gb-one')
            self.now[0] += webui.SCAN_REFRESH / 2
            progress(1, 3)  # Too soon after the start
            revs.append(backend.rev)
            self.now[0] += webui.SCAN_REFRESH / 2
            progress(2, 3)  # One game found: the page reloads
            revs.append(backend.rev)
            self.now[0] += webui.SCAN_REFRESH
            progress(2, 3)  # Nothing new
            revs.append(backend.rev)
            self.library.own('nds-two')
            self.now[0] += webui.SCAN_REFRESH / 4
            progress(3, 3)  # New, but too soon
            revs.append(backend.rev)
            self.assertEqual(backend.state_payload()['scan'], [3, 3])
        self.library.scan_hook = scan
        backend._scan()
        self.assertEqual(revs, [1, 2, 2, 2])
        self.assertEqual(backend.rev, 3)
        self.assertFalse(backend.scanning)
        self.assertTrue(self.payload('nds-two')['owned'])

    def test_a_folder_that_cant_be_read(self):
        def scan(progress):
            raise OSError('gone')
        self.library.scan_hook = scan
        self.backend._scan()
        event = self.backend.state_payload()['events'][-1]
        self.assertEqual((event['kind'], event['title']), ('error', "Couldn't load your games"))
        self.assertFalse(self.backend.scanning)

    def test_look_again(self):
        backend = self.backend
        backend.rescan()  # Already checking: nothing more
        backend.scanning = False
        started = threading.Event()
        self.library.scan_hook = lambda progress: started.set()
        backend.rescan()
        self.assertTrue(started.wait(10))
        self.assertTrue(wait_for(lambda: not backend.scanning))


class EventsTest(BackendCase):
    def test_the_page_gets_each_event_once(self):
        backend = self.backend
        for n in range(3):
            backend.add_event('toast', '', f'event {n}')
        self.assertEqual(len(backend.state_payload()['events']), 3)
        self.assertEqual([e['message'] for e in backend.state_payload(after=2)['events']], ['event 2'])
        self.assertEqual(backend.boot_payload()['after'], 2)  # A reload doesn't show them again
        self.assertEqual(backend.state_payload(after=99)['events'], [])
        self.assertEqual(backend.shown_events, 3)

    def test_how_the_last_update_went(self):
        for previous, kind, title in ((('1.1.0', True), 'success', 'Updated to v1.1.0'),
                                      (('1.2.0', False), 'error', "The update didn't install")):
            backend = self.make_backend()
            backend.updates = FakeUpdates(self.tmp)
            backend.updates.previous = previous
            backend.start()
            event = backend.state_payload()['events'][-1]
            backend.close()
            self.assertEqual((event['kind'], event['title']), (kind, title))
        self.assertEqual(event['action'], {'label': 'Show log', 'open': 'update-log'})
        self.assertIn('still v1.0.0', event['message'])

    def test_the_page_has_a_while_to_report_in(self):
        class Window:
            def __init__(self, shown):
                self.events = type('Events', (), {'shown': threading.Event()})()
                if shown:
                    self.events.shown.set()
        ended = []
        self.enterContext(patch('webui.end_gui', ended.append))
        self.enterContext(patch('webui.READY_TIMEOUT', 0.05))

        # It reports in: the window stays (the start-up check closes it)
        for check, closed in ((False, []), (True, ['closed'])):
            backend, calls = self.make_backend(), []
            backend.close_window = lambda: calls.append('closed')
            backend.ready.set()
            webui.watch_start(backend, Window(True), 'gtk', check)
            self.assertEqual((calls, backend.timed_out), (closed, False))

        # It doesn't: its window closes, and the classic window opens
        backend, calls = self.make_backend(), []
        backend.close_window = lambda: calls.append('closed')
        webui.watch_start(backend, Window(True), 'gtk')
        self.assertEqual((calls, backend.timed_out, ended), (['closed'], True, []))

        # Its window never appeared (nothing to close): the web view's loop is ended instead
        backend, calls = self.make_backend(), []
        backend.close_window = lambda: calls.append('closed')
        webui.watch_start(backend, Window(False), 'gtk')
        self.assertEqual((calls, backend.timed_out, ended), ([], True, ['gtk']))
        self.assertTrue(backend.quit.is_set())

        # The window was closed meanwhile: nothing to do
        backend = self.make_backend()
        backend.quit.set()
        webui.watch_start(backend, Window(True), 'gtk')
        self.assertFalse(backend.timed_out)

    def test_pywebview_s_bridge_threads_don_t_hold_the_program_up(self):
        import webview.util
        self.addCleanup(setattr, webview.util, 'Thread', webview.util.Thread)
        webui.quiet_bridge_threads()
        webui.quiet_bridge_threads()  # Once is enough; a second call changes nothing
        self.assertIs(webview.util.Thread, webui._BridgeThread)
        self.assertTrue(webview.util.Thread(target=lambda: None).daemon)
        self.assertFalse(webview.util.Thread(target=lambda: None, daemon=False).daemon)

    def test_closing_the_window_from_the_app(self):
        # On a Mac the event loop is woken after the close, or the program stays running with no window
        calls = []

        class Window:
            def destroy(self):
                calls.append('destroy')
        for mac, expected in ((True, ['destroy', 'wake']), (False, ['destroy'])):
            calls.clear()
            backend = self.make_backend()
            backend.window = Window()
            with patch.object(webui.compat, 'MACOS', mac), \
                    patch('webui.wake_mac_app', lambda: calls.append('wake')):
                backend.close_window()
            self.assertTrue(backend.quit.is_set())
            self.assertEqual(calls, expected)


class UpdateTest(BackendCase):
    def setUp(self):
        super().setUp()
        self.updates = self.backend.updates = FakeUpdates(self.tmp)
        self.updates.state = 'available'
        self.updates.release = updater.Release('1.1.0', 'v1.1.0', 'Retro-Pocket-Windows.zip', 'https://x', 5,
                                               '0' * 64, 'https://github.com/someone/retro-pocket/releases/tag/v1.1.0')

    def test_install_and_cancel(self):
        backend = self.backend
        state = backend.update_state()
        self.assertEqual((state['state'], state['current'], state['latest'], state['wanted']),
                         ('available', 'v1.0.0', 'v1.1.0', False))
        result = backend.update_action('install')
        self.assertEqual((result['ok'], result['update']['state'], result['update']['wanted']),
                         (True, 'downloading', True))
        self.assertTrue(backend.update_action('install')['ok'])  # Already on its way
        self.assertEqual(self.updates.installs, 1)
        result = backend.update_action('cancel')
        self.assertEqual((result['ok'], result['update']['wanted']), (True, False))
        self.assertFalse(backend.update_action('cancel')['ok'])
        self.updates.state = 'idle'
        self.assertEqual(backend.update_action('install')['message'], 'There is no update to install.')
        with self.assertRaises(ValueError):
            backend.update_action('downgrade')

    def test_a_copy_that_cant_update_itself_opens_the_download_page(self):
        self.updates.installable = False
        result = self.backend.update_action('install')
        self.assertEqual((result['ok'], result['page']), (False, True))
        self.assertIn('v1.1.0', result['message'])
        self.assertEqual(self.opened, ['https://github.com/someone/retro-pocket/releases/tag/v1.1.0'])
        self.assertEqual(self.updates.installs, 0)

    def test_installs_once_nothing_is_running_then_quits(self):
        backend = self.backend
        backend.update_action('install')
        self.updates.state = 'ready'
        backend.running = object()  # A game is running
        backend.tick = lambda: backend._follow_updates()
        backend.tick()
        self.assertEqual((backend.update_state()['holding'], backend.restarting), ('game', False))
        backend.running = None
        closed = threading.Event()
        backend.close_window = closed.set
        with patch('webui.RESTART_PAUSE', 0):
            backend.tick()
            self.assertTrue(backend.update_state()['restarting'])
            self.assertTrue(closed.wait(10))
        self.assertEqual(self.updates.finishes, [True])
        self.assertFalse(backend.install_when_ready)

    def test_an_install_that_fails_says_so(self):
        backend = self.backend
        self.updates.finish_error = OSError('disk full')
        backend.update_action('install')
        self.updates.state = 'ready'
        with patch('webui.RESTART_PAUSE', 0):
            backend._follow_updates()
            self.assertTrue(wait_for(lambda: not backend.restarting))
        event = backend.state_payload()['events'][-1]
        self.assertEqual((event['kind'], event['title'], event['message']),
                         ('error', "The update didn't install", 'disk full'))


class OpenTest(BackendCase):
    def test_folders_logs_and_pages(self):
        backend = self.backend
        self.assertEqual(backend.open('roms')['message'], 'This copy has no games folder.')
        self.library.rom_dir = self.tmp / 'roms'
        self.assertEqual(backend.open('roms'), {'ok': True})
        self.assertTrue(self.library.rom_dir.is_dir())
        self.assertEqual(backend.open('log')['message'], 'There is no log to show.')
        self.assertEqual(backend.open('update-log')['message'], 'There is no log to show.')
        self.assertEqual(backend.open('releases'), {'ok': True})
        self.assertEqual(self.opened, [self.tmp / 'roms', 'https://github.com/someone/retro-pocket/releases'])
        with self.assertRaises(ValueError):
            backend.open('C:/Windows')


class BridgeTest(BackendCase):
    """The screens' requests, as pywebview hands them over (window.pywebview.api.get and .post)."""

    def setUp(self):
        super().setUp()
        self.library.own('gb-one')
        covers = self.library.root / 'covers'
        covers.mkdir()
        (covers / 'gb-one.png').write_bytes(png(4, 6))
        self.bridge = webui.Bridge(self.backend)

    def test_pywebview_offers_the_screens_only_get_and_post(self):
        # pywebview hands the screens every public method, and looks inside every public attribute
        self.assertEqual([name for name in dir(self.bridge) if not name.startswith('_')], ['get', 'post'])

    def test_what_the_screens_get_at_start(self):
        boot = self.bridge.get('boot')['data']
        self.assertEqual((boot['version'], boot['platform'], boot['theme'], boot['probe']),
                         ('v1.0.0', sys.platform, None, None))
        self.assertEqual([g['id'] for g in boot['library']['games']], ['gb-one'])  # Only what's in the ROM folder
        self.assertEqual(boot['state']['session'], None)
        self.assertEqual(boot['after'], 0)
        self.backend.set_theme('dark')
        self.assertEqual(self.bridge.get('boot', {})['data']['theme'], 'dark')

    def test_answers_travel_as_json(self):
        # pywebview sends each answer to the screens as JSON: titles with quotes, slashes and more arrive whole
        self.library.games[0]['title'] = '</script><script>alert(1)</script> "Quotes" \\ \'single\' é 🎮\n'
        answer = self.bridge.get('library')
        self.assertEqual(json.loads(json.dumps(answer))['data']['games'][0]['title'], self.library.games[0]['title'])

    def test_requests_the_app_cant_take(self):
        self.assertEqual(self.bridge.post('theme', [1, 2]), {'error': 'Not an object', 'status': 400})
        self.assertEqual(self.bridge.post('theme', {'theme': 'blue'}), {'error': 'Unknown theme', 'status': 400})
        self.assertEqual(self.bridge.post('play', {'id': 42}), {'error': 'That game is not in the catalogue',
                                                                'status': 400})
        self.assertEqual(self.bridge.post('format-disk', {}), {'error': 'Unknown request', 'status': 404})
        self.assertEqual(self.bridge.get('nothing'), {'error': 'Unknown request', 'status': 404})
        self.assertEqual(self.bridge.get(None), {'error': 'Unknown request', 'status': 404})
        self.assertIsNone(self.backend.store.theme)
        with patch.object(self.backend, 'library_payload', side_effect=RuntimeError('a bug')), \
                patch('webui.traceback.print_exc') as printed:
            self.assertEqual(self.bridge.get('library'), {'error': "Retro Pocket couldn't do that", 'status': 500})
        printed.assert_called_once()  # In the log

    def test_the_screens_requests_reach_the_backend(self):
        ok = {'data': {'ok': True}}
        self.assertEqual(self.bridge.post('favorite', {'id': 'gb-one', 'fav': True}), ok)
        self.assertEqual(self.bridge.post('theme', {'theme': 'light'}), ok)
        self.assertEqual((self.backend.store.favorites, self.backend.store.theme), ({'gb-one'}, 'light'))
        # There is no full catalogue to switch to
        self.assertEqual(self.bridge.post('view', {'all': True}), {'error': 'Unknown request', 'status': 404})
        self.assertEqual(set(self.bridge.get('library')['data']), {'rev', 'covers', 'systems', 'games'})
        covers = self.bridge.get('covers', {'since': 0})['data']
        self.assertEqual((covers['covers'], covers['changed']), (0, []))

        def message(name, body):
            return self.bridge.post(name, body)['data']['message']
        self.assertEqual(message('play', {'id': 'gb-gone'}), 'This game is not in your collection.')
        self.assertEqual(message('stop', {}), 'No game is running.')
        self.assertEqual(message('player', {'command': 'reset'}), 'No game is running.')
        self.assertEqual(message('online', {'action': 'host'}), 'Online play is closed.')
        self.assertEqual(message('update', {'action': 'install'}), 'There is no update to install.')
        self.assertEqual(self.bridge.post('open', {'what': 'releases'}), ok)
        self.assertEqual(self.bridge.post('rescan'), ok)
        self.assertEqual(self.bridge.post('ready', {'fonts': {'Anton': True}, 'rendered': True}), ok)
        self.assertTrue(self.backend.ready.is_set())
        self.assertEqual(self.backend.report['rendered'], True)
        self.assertEqual(self.bridge.post('error', {'message': 'x is undefined', 'source': 'catalog.js'}), ok)
        self.backend.add_event('toast', '', 'hello')
        state = self.bridge.get('state', {'after': 0})['data']
        self.assertEqual(set(state), {'rev', 'covers', 'scanning', 'scan', 'events', 'session', 'update', 'online'})
        self.assertEqual([e['message'] for e in state['events']], ['hello'])
        self.assertEqual(self.bridge.get('state', {'after': state['events'][-1]['id']})['data']['events'], [])
        self.assertEqual(len(self.bridge.get('state', {'after': 'soon'})['data']['events']), 1)  # Not a number

    def test_patch_notes(self):
        answer = [{'version': 'v1.0.0', 'name': 'First', 'date': '2026-01-01', 'url': '', 'notes': {}}]
        calls = []

        def fetch(repository):
            calls.append(repository)
            return answer
        self.backend.releases = patch_notes.Releases(self.library.root, 'someone/retro-pocket', fetcher=fetch)
        self.assertIn('data', self.bridge.get('notes'))
        self.assertTrue(wait_for(lambda: not self.backend.releases.busy))
        self.assertEqual(self.bridge.get('notes')['data']['releases'], answer)
        self.bridge.get('notes')
        self.assertEqual(len(calls), 1)  # Asked recently
        self.bridge.post('notes')  # Try again
        self.assertTrue(wait_for(lambda: len(calls) == 2 and not self.backend.releases.busy))
        self.assertEqual(calls, ['someone/retro-pocket'] * 2)


class RunTest(BackendCase):
    """run(): the window opens the library's own files and hands the screens the bridge; nothing is served."""

    def open_window(self, check, theme=None):
        seen = {}
        backend = self.backend

        class Window:
            def __init__(self):
                self.events = type('Events', (), {'shown': threading.Event()})()
                self.events.shown.set()

            def destroy(self):
                seen['destroyed'] = True

        class FakeWebview:
            screens = []

            @staticmethod
            def create_window(title, url, **options):
                seen.update(title=title, url=url, options=options)
                return Window()

            @staticmethod
            def start(**options):
                # The screens start: they ask for what the app knows, load the check's picture and report in
                seen['start'] = options
                bridge = seen['options']['js_api']
                boot = bridge.get('boot')['data']
                seen['probe'] = boot['probe']
                if boot['probe']:
                    picture = Path(url2pathname(urlsplit(boot['probe']['cover']).path))
                    seen['picture'] = picture
                    seen['loaded'] = picture.read_bytes()[:8] == b'\x89PNG\r\n\x1a\n'
                bridge.post('ready', {'fonts': {'Anton': True}, 'rendered': True, 'errors': [],
                                      'cover': seen.get('loaded')})
        if theme:
            backend.set_theme(theme)
        with patch('webui.load_webview', return_value=(FakeWebview, None)), \
                patch('webui.Backend', return_value=backend), \
                patch('webui.wake_mac_app'), patch('faulthandler.dump_traceback_later') as watchdog:
            seen['result'] = webui.run(self.library, check=check)
        seen['watchdog'] = watchdog.called
        return seen

    def test_the_library_window(self):
        seen = self.open_window(check=False, theme='dark')
        self.assertEqual((seen['title'], seen['url'], seen['result']), ('Retro Pocket', webui.page_url('dark'), 0))
        self.assertTrue(seen['url'].startswith('file:'))
        options = seen['options']
        self.assertIsInstance(options['js_api'], webui.Bridge)
        self.assertEqual((options['hidden'], options['text_select'], options['background_color']),
                         (False, False, '#111215'))
        self.assertEqual(seen['start'], {'gui': None, 'private_mode': True, 'icon': webui.window_icon()})
        self.assertIsNone(seen['probe'])
        self.assertFalse(seen['watchdog'])

    def test_the_start_up_check(self):
        seen = self.open_window(check=True)
        self.assertEqual((seen['url'], seen['options']['hidden'], seen['result']), (webui.page_url(), True, 0))
        self.assertTrue(seen['watchdog'])  # It can't hang
        picture = seen['picture']
        self.assertTrue(seen['loaded'])
        self.assertIn(' ', picture.parent.name)  # A cover's address must survive spaces and accents
        self.assertIn('é', picture.parent.name)
        self.assertFalse(picture.parent.parent.exists())  # Deleted afterwards
        self.assertTrue(wait_for(lambda: seen.get('destroyed')))  # The check closes its window


if __name__ == '__main__':
    unittest.main()
