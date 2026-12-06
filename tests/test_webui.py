"""The library page's server and backend (webui.py), with a stand-in library and stand-in games."""
import http.client
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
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
        self.assertEqual(webui.image_type(png(1, 1)), 'image/png')
        self.assertEqual(webui.image_type(jpeg_head(1, 1)), 'image/jpeg')
        self.assertIsNone(webui.image_type(b'<svg>'))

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
        backend.ready, backend.report = threading.Event(), None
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


class PageFilesTest(unittest.TestCase):
    """The page in frontend/ui/catalog: what the app fills in is there, and everything it loads is served."""

    def test_the_marks_the_app_fills_in(self):
        page = (webui.UI_DIR / 'index.html').read_text(encoding='utf-8')
        self.assertEqual(page.count(webui.BOOT_MARK), 1)
        self.assertEqual(page.count(webui.VERSION_MARK), 1)

    def test_everything_the_page_loads_is_there_and_served(self):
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
            self.assertTrue(relative.startswith(webui.SERVED), relative)
            self.assertIn(path.suffix, webui.TYPES, relative)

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
        self.library.own('gb-one', b'x' * 777)
        data = self.backend.library_payload()
        self.assertEqual([g['no'] for g in data['games']], ['001', '002', '003', '004', '005'])
        one, two, gone, locked, odd = data['games']
        self.assertEqual((one['owned'], two['owned'], gone['owned'], locked['owned']), (True, False, False, False))
        self.assertEqual((one['bytes'], one['approx']), (777, False))  # Your copy's size
        self.assertEqual((two['bytes'], two['approx']), (100, True))  # The catalogue's, which varies
        self.assertEqual((gone['bytes'], gone['approx']), (None, False))
        self.assertEqual((one['states'], one['saves']), (True, [None] * 4))
        self.assertEqual((two['states'], two['saves']), (False, None))  # melonDS keeps its own
        self.assertEqual(locked['unavailable'], 'Needs your console')
        self.assertFalse(locked['states'])
        self.assertEqual((one['players'], two['players']), ('1–2', '1'))
        self.assertEqual((one['dev'], one['genre'], one['release']), ('Studio', 'Puzzle', 'USA'))
        self.assertTrue(one['online'])
        self.assertFalse(gone['online'])  # Not in your collection
        self.assertIsNone(one['cover'])  # The page draws one
        systems = {s['id']: s for s in data['systems']}
        self.assertEqual([s['id'] for s in data['systems']][:3], ['GB', 'NDS', 'Wii U'])
        self.assertEqual(systems['GB']['core'], 'mGBA')
        self.assertEqual(systems['Zeebo']['core'], webui.NOT_PLAYABLE)
        self.assertEqual(systems['Zeebo']['maker'], 'Various makers')

    def test_covers_and_their_changes(self):
        covers = self.library.root / 'covers'
        covers.mkdir()
        (covers / 'gb-one.png').write_bytes(png(30, 40))
        one = self.payload('gb-one')
        self.assertTrue(one['cover'].startswith('cover/gb-one?v='))
        self.assertEqual((one['w'], one['h']), (30, 40))
        self.assertEqual(self.backend.cover_file('gb-one'), (png(30, 40), 'image/png'))
        self.assertIsNone(self.backend.cover_file('gb-gone'))
        self.assertIsNone(self.backend.cover_file('not-a-game'))
        (covers / 'gb-gone.png').write_bytes(png(10, 10))  # As box art arriving would
        self.backend.box_art.drain = lambda: ['gb-gone']
        self.backend.tick()
        changed = self.backend.covers_since(0)
        self.assertEqual(changed['covers'], 1)
        self.assertEqual([c['id'] for c in changed['changed']], ['gb-gone'])
        self.assertEqual(self.backend.covers_since(1)['changed'], [])

    def test_saved_slots_show_on_the_page(self):
        self.library.own('gb-one')
        savestates.write_file(savestates.slot_path(self.library.root / 'saves' / 'gb-one', 1), b'state')
        saves = self.payload('gb-one')['saves']
        self.assertEqual([s is None for s in saves], [True, False, True, True])
        self.assertAlmostEqual(saves[1] / 1000, time.time(), delta=60)


class StoreTest(BackendCase):
    def test_favorites_theme_and_view_are_kept(self):
        backend = self.backend
        backend.set_favorite('gb-one', True)
        backend.set_favorite('nds-two', True)
        backend.set_favorite('nds-two', False)
        backend.set_theme('dark')
        backend.set_view(True)
        with self.assertRaises(ValueError):
            backend.set_favorite('no-such-game', True)
        with self.assertRaises(ValueError):
            backend.set_theme('blue')
        again = self.make_backend()
        self.assertEqual((again.store.favorites, again.store.theme, again.show_all), ({'gb-one'}, 'dark', True))
        self.assertTrue(self.payload('gb-one')['fav'])
        again.set_theme(None)  # Follow the computer again
        self.assertIsNone(self.make_backend().store.theme)

    def test_a_damaged_file_starts_fresh(self):
        path = self.library.root / webui.STATE_FILE
        path.write_text('{"favorites": "gb-one", "played": {"gb-one": {"mins": -5, "last": "x"}, "x": 3}, '
                        '"theme": "neon", "show_all": "yes"}')
        store = webui.Store(path)
        self.assertEqual((store.favorites, store.theme, store.show_all), (set(), None, False))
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
        self.assertEqual(backend.boot_payload('t')['after'], 2)  # A reload doesn't show them again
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


class ServerTest(BackendCase):
    def setUp(self):
        super().setUp()
        self.library.own('gb-one')
        covers = self.library.root / 'covers'
        covers.mkdir()
        (covers / 'gb-one.png').write_bytes(png(4, 6))
        self.server = webui.Server(self.backend).start()
        self.addCleanup(self.server.stop)
        self.base = f'/{self.server.token}/'

    def request(self, method, path, body=None, headers=None, page=False, host=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.port, timeout=10)
        try:
            sent = {'Host': host or self.server.host_header}
            if page:
                sent[webui.TOKEN_HEADER] = self.server.token
            sent.update(headers or {})
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
                sent.setdefault('Content-Type', 'application/json')
            connection.request(method, path, body=body, headers=sent)
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def api(self, name, body=None, **options):
        status, _, data = self.request('GET' if body is None else 'POST', self.base + 'api/' + name, body,
                                       page=True, **options)
        return status, json.loads(data) if data else None

    def test_the_page_comes_with_what_the_app_knows(self):
        status, headers, body = self.request('GET', self.base)
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Security-Policy'], webui.CSP)
        self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
        page = body.decode('utf-8')
        self.assertNotIn(webui.BOOT_MARK, page)
        self.assertIn('<meta name="app-version" content="v1.0.0">', page)
        boot = json.loads(re.search(r'<script id="rp-boot" type="application/json">(.*?)</script>', page).group(1))
        self.assertEqual((boot['token'], boot['version'], boot['platform']),
                         (self.server.token, 'v1.0.0', os.sys.platform))
        self.assertEqual([g['id'] for g in boot['library']['games']][:2], ['gb-one', 'nds-two'])
        self.assertEqual(boot['state']['session'], None)
        self.assertEqual(self.request('GET', self.base + 'index.html')[0], 200)

    def test_a_title_cant_end_the_boot_script(self):
        self.library.games[0]['title'] = '</script><script>alert(1)</script> & more'
        page = self.request('GET', self.base)[2].decode('utf-8')
        boot = re.search(r'<script id="rp-boot" type="application/json">(.*?)</script>', page).group(1)
        self.assertNotIn('<', boot)
        self.assertEqual(json.loads(boot)['library']['games'][0]['title'], self.library.games[0]['title'])

    def test_only_this_window_gets_answers(self):
        for path in ('/', '/index.html', '/wrong-token/', f'/{self.server.token}'):
            self.assertEqual(self.request('GET', path)[0], 404, path)
        for host in ('localhost:%d' % self.server.port, 'evil.example', '127.0.0.1'):
            self.assertEqual(self.request('GET', self.base, host=host)[0], 404, host)
        self.assertEqual(self.request('GET', self.base + 'api/state')[0], 403)  # No header
        self.assertEqual(self.request('GET', self.base + 'api/state', headers={webui.TOKEN_HEADER: 'guess'})[0], 403)
        self.assertEqual(self.api('state', headers={'Origin': 'https://evil.example'})[0], 403)
        status, state = self.api('state', headers={'Origin': f'http://{self.server.host_header}'})
        self.assertEqual((status, state['session']), (200, None))
        self.assertEqual(self.request('POST', self.base + 'api/theme', {'theme': 'dark'})[0], 403)  # No header
        self.assertIsNone(self.backend.store.theme)

    def test_requests_must_be_modest_json_objects(self):
        post = self.base + 'api/theme'
        self.assertEqual(self.request('POST', post, b'{"theme":"dark"}', page=True,
                                      headers={'Content-Type': 'text/plain'})[0], 415)
        self.assertEqual(self.request('POST', post, b'{}', page=True, headers={
            'Content-Type': 'application/json', 'Content-Length': str(webui.MAX_BODY + 1)})[0], 413)
        status, _, body = self.request('POST', post, b'nope', page=True, headers={'Content-Type': 'application/json'})
        self.assertEqual((status, json.loads(body)['message']), (400, 'Not JSON'))
        self.assertEqual(self.api('theme', [1, 2]), (400, {'ok': False, 'message': 'Not an object'}))
        self.assertEqual(self.api('theme', {'theme': 'blue'}), (400, {'ok': False, 'message': 'Unknown theme'}))
        self.assertEqual(self.api('format-disk', {})[0], 404)
        self.assertEqual(self.api('nothing')[0], 404)
        self.assertEqual(self.request('POST', self.base + 'css/catalog.css', {}, page=True)[0], 403)

    def test_the_page_files_and_nothing_else(self):
        for path, kind in (('css/catalog.css', 'text/css; charset=utf-8'), ('js/catalog.js', 'text/javascript; charset=utf-8'),
                           ('fonts/anton-latin.woff2', 'font/woff2'), ('img/retro-pocket.png', 'image/png')):
            status, headers, body = self.request('GET', self.base + path)
            self.assertEqual((status, headers['Content-Type']), (200, kind), path)
            self.assertEqual(body, (webui.UI_DIR / path).read_bytes())
        for path in ('README.md', 'css/../index.html', 'css/..%2F..%2Fwebui.py', 'css%5Ccatalog.css', 'js/missing.js',
                     'assets/covers/credits.json', 'fonts/OFL-Anton.md', '%2Fetc/passwd', 'css/%00.css'):
            self.assertEqual(self.request('GET', self.base + path)[0], 404, path)

    def test_covers(self):
        status, headers, body = self.request('GET', self.base + 'cover/gb-one?v=1')
        self.assertEqual((status, headers['Content-Type'], body), (200, 'image/png', png(4, 6)))
        self.assertIn('immutable', headers['Cache-Control'])
        for game_id in ('nds-two', 'no-such-game', '..%2Fcovers%2Fgb-one', '-x'):
            self.assertEqual(self.request('GET', self.base + 'cover/' + game_id)[0], 404, game_id)

    def test_the_page_s_requests_reach_the_backend(self):
        self.assertEqual(self.api('favorite', {'id': 'gb-one', 'fav': True}), (200, {'ok': True}))
        self.assertEqual(self.api('theme', {'theme': 'light'}), (200, {'ok': True}))
        self.assertEqual(self.api('view', {'all': True}), (200, {'ok': True}))
        self.assertEqual((self.backend.store.favorites, self.backend.store.theme, self.backend.show_all),
                         ({'gb-one'}, 'light', True))
        status, library = self.api('library')
        self.assertEqual((status, library['show_all']), (200, True))
        self.assertEqual(self.api('covers', headers=None)[0], 200)
        self.assertEqual(self.api('play', {'id': 'gb-gone'})[1]['message'], 'This game is not in your collection.')
        self.assertEqual(self.api('stop', {})[1]['message'], 'No game is running.')
        self.assertEqual(self.api('player', {'command': 'reset'})[1]['message'], 'No game is running.')
        self.assertEqual(self.api('online', {'action': 'host'})[1]['message'], 'Online play is closed.')
        self.assertEqual(self.api('update', {'action': 'install'})[1]['message'], 'There is no update to install.')
        self.assertEqual(self.api('open', {'what': 'releases'}), (200, {'ok': True}))
        self.assertEqual(self.api('ready', {'fonts': {'Anton': True}, 'rendered': True}), (200, {'ok': True}))
        self.assertTrue(self.backend.ready.is_set())
        self.assertEqual(self.backend.report['rendered'], True)
        self.assertEqual(self.api('error', {'message': 'x is undefined', 'source': 'catalog.js'}), (200, {'ok': True}))
        state = self.api('state', headers=None)[1]
        self.assertEqual(set(state), {'rev', 'covers', 'scanning', 'scan', 'events', 'session', 'update', 'online'})

    def test_patch_notes(self):
        answer = [{'version': 'v1.0.0', 'name': 'First', 'date': '2026-01-01', 'url': '', 'notes': {}}]
        calls = []

        def fetch(repository):
            calls.append(repository)
            return answer
        self.backend.releases = patch_notes.Releases(self.library.root, 'someone/retro-pocket', fetcher=fetch)
        status, notes = self.api('notes')
        self.assertEqual(status, 200)
        self.assertTrue(wait_for(lambda: not self.backend.releases.busy))
        self.assertEqual(self.api('notes')[1]['releases'], answer)
        self.api('notes')
        self.assertEqual(len(calls), 1)  # Asked recently
        self.api('notes', {})  # Try again
        self.assertTrue(wait_for(lambda: len(calls) == 2 and not self.backend.releases.busy))
        self.assertEqual(calls, ['someone/retro-pocket'] * 2)


if __name__ == '__main__':
    unittest.main()
