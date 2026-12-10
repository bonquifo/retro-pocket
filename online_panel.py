"""The library's online play panel: host a room or join one (lobby.py), then start the game together.

It takes the place of the cover grid and details while it is open. The host
sees the room's invite code and who joined; Start game sends every player
their seat and starts the host's own game. A guest's game starts by itself
when the host starts. The panel never shows where games are kept.

Mario Kart DS and Super Smash Bros. Brawl can also play their own Nintendo
WFC modes in a room (wfc.py): the host picks the room's type before hosting.

Joining always takes the room's invite code, which holds its key: a room
listed on this network is joined at its address there, with the key from the
code typed in. Codes aren't saved. On Windows, the first time someone hosts,
Retro Pocket sets Windows Firewall up for online play (netguard.py), with one
question from Windows that the panel explains first. The room only speaks of
the network when something needs the host's attention.
"""
import json
import os
from pathlib import Path
import tempfile
import threading
import time

import pygame as pg

import compat
import lobby
import netguard
import wfc

AREA = pg.Rect(28, 112, 784, 460)
LEFT_X, LEFT_W = 48, 430
RIGHT_X, RIGHT_W = 500, 292
BOTTOM_Y = 522

DESCRIPTIONS = {
    'lockstep': 'Everyone plays in one game, each on their own computer. Each player needs this same '
                'release of the game.',
    'link': 'A link cable between two Game Boys: trade and battle with a friend. Gold, Silver and Crystal '
            'link with Red, Blue and Yellow too.',
    'netpacket': 'A link cable between two Game Boy Advance games: trade and battle in the Cable Club.',
    'dolphin': 'Dolphin NetPlay: everyone plays together. Each player needs this same release of the game.',
    'melonds': "Nintendo DS wireless play: trades, battles and the game's own wireless modes.",
    'azahar': '3DS local wireless play through an Azahar room: trades, battles and multiplayer modes.',
    'wfc': "The game's own Nintendo WFC modes, served by the host's Retro Pocket: everyone in the room "
           'finds each other there, up to four players.',
}
# The room types a host picks from, by mode.
MODE_LABELS = {'wfc': 'Nintendo WFC', 'melonds': 'DS wireless', 'dolphin': 'Dolphin NetPlay',
               'lockstep': 'Shared game', 'link': 'Link cable', 'netpacket': 'Link cable', 'azahar': 'Azahar room'}
# What to do in emulators that connect by themselves: (host, guest).
GUIDES = {
    'dolphin': ('When Dolphin opens: Tools > Start NetPlay, Host tab, pick the game, Host. Click Start '
                'there once everyone is in.',
                'When Dolphin opens: Tools > Start NetPlay, Connect tab (already filled in), Connect.'),
    'melonds': ('When melonDS opens: Multiplayer > Host LAN game, OK. Then use the wireless mode in the game.',
                "When melonDS opens: Multiplayer > Join LAN game, pick {host}'s game, Connect."),
    'azahar': ('When Azahar opens: Multiplayer > Host Room (filled in) > Host Room.',
               'When Azahar opens: Multiplayer > Direct Connect (filled in) > Connect.'),
    'wfc': ("When the game opens, go online in it (Mario Kart DS: Nintendo WFC, then Regional or Worldwide; "
            "Brawl: Wi-Fi, then With Anyone). Everyone picks the same: the room's players meet there.",
            "When the game opens, go online in it (Mario Kart DS: Nintendo WFC, then Regional or Worldwide; "
            "Brawl: Wi-Fi, then With Anyone), the same as the host: the room's players meet there."),
}
# DS games for three or more: everyone plays in the host's wireless game, the one that reaches them all.
MANY_GUIDES = {
    'melonds': ('When melonDS opens: Multiplayer > Host LAN game, OK. In the game, you host the wireless play '
                'and everyone joins you.',
                "When melonDS opens: Multiplayer > Join LAN game, pick {host}'s game, Connect. In the game, "
                "join {host}'s wireless play."),
}


# Retro Pocket's own build of the emulator (tools/patches) hosts or joins by itself: what's left is the game's.
OUR_GUIDES = {
    'melonds': ('melonDS connects the room by itself. Then use the wireless mode in the game.',
                "melonDS connects to {host}'s game by itself. Then use the wireless mode in the game."),
    'azahar': ('Azahar opens the room by itself. Then use the wireless play in the game.',
               "Azahar joins {host}'s room by itself. Then use the wireless play in the game."),
    'dolphin': ('Dolphin opens NetPlay by itself, and the game starts once everyone is in.',
                "Dolphin joins {host}'s NetPlay by itself, and the game starts once everyone is in."),
}
OUR_MANY_GUIDES = {
    'melonds': ('melonDS connects everyone by itself. In the game, you host the wireless play and everyone '
                'joins you.',
                "melonDS connects to {host}'s game by itself. In the game, join {host}'s wireless play."),
}
# The module whose _find_executable() finds the room's emulator
_EMULATOR_MODULES = {'melonds': 'ds', 'azahar': 'azahar_backend', 'dolphin': 'dolphin_backend'}


def joins_by_itself(mode):
    """Whether this computer's emulator for ``mode`` is Retro Pocket's own build, which connects by itself."""
    module = _EMULATOR_MODULES.get(mode)
    if module is None:
        return False
    try:
        import importlib
        return compat.our_build(importlib.import_module(module)._find_executable())
    except (OSError, ImportError):
        return False


def guide(mode, guest, players=2, host='the host', ours=None):
    """What to do once an emulator that connects by itself opens, for the host or a guest; '' if nothing.
    ``ours``: whether the emulator is our build (joins_by_itself) when known."""
    if joins_by_itself(mode) if ours is None else ours:
        guides = OUR_MANY_GUIDES if players > 2 and mode in OUR_MANY_GUIDES else OUR_GUIDES
        if mode in guides:
            return guides[mode][1 if guest else 0].replace('{host}', host)
    guides = MANY_GUIDES if players > 2 and mode in MANY_GUIDES else GUIDES
    return guides[mode][1 if guest else 0].replace('{host}', host) if mode in guides else ''


MACOS = compat.MACOS
# What a Mac may ask the first time (its Local Network setting, and its firewall when that's on)
MAC_HOSTING_NOTE = ('If your Mac asks whether Retro Pocket may find devices on your network or accept incoming '
                    'connections, choose Allow.')
MAC_JOINING_NOTE = 'If your Mac asks whether Retro Pocket may find devices on your network, choose Allow.'
DISCOVER_EVERY = 3.0
SETUP_PAUSE = 1.5   # Seconds to read why Windows is about to ask, before it does


class OnlinePanel:
    def __init__(self, app, game):
        self.app = app
        self.game = game
        release = getattr(app.library, 'release', lambda game: None)(game)
        self.room_game = dict(game, release=release)
        self.modes = lobby.online_modes(game, release) or [lobby.online_mode(game)]
        self.mode = self.modes[0]   # The room type to host; a joined room's own once known
        self.wfc_note = wfc.release_problem(game, release)  # Why Nintendo WFC isn't offered, if it has one
        self.settings_path = Path(app.library.root) / 'online.json'
        saved = self._load()
        self.name = lobby.clean_name(saved.get('name') or 'Player')
        self.address = ''           # The invite code typed in (never saved: it holds a room's key)
        self.picked = None          # A room on this network clicked, waiting for its code
        self.firewall = netguard.Firewall().refresh()  # Windows: is online play set up here?
        self.preparing = 0.0        # When hosting or joining started waiting for the setup
        self.after_setup = None     # Opening the room, or joining one, once Windows is set up
        self.view = 'menu'          # menu, preparing, hosting, joining or joined
        self.focus = None           # The text field being typed in: 'name' or 'address'
        self.message = ''
        self.hub = None
        self.guest = None
        self.rooms = []
        self.playing = False
        self.closed = False
        threading.Thread(target=self._discover, name='lobby-discovery', daemon=True).start()

    # ----- Settings ------------------------------------------------------------

    def _load(self):
        try:
            data = json.loads(self.settings_path.read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=self.settings_path.parent,
                                             delete=False) as output:
                json.dump({'name': self.name}, output)
            os.replace(output.name, self.settings_path)
        except OSError:
            pass  # Only a convenience

    # ----- Rooms -----------------------------------------------------------------

    def _discover(self):
        while not self.closed:
            if self.view == 'menu':
                try:
                    self.rooms = [room for room in lobby.discover(timeout=1.0)
                                  if not (self.hub and room['port'] == self.hub.port)]
                except OSError:
                    self.rooms = []
            time.sleep(DISCOVER_EVERY)

    def host(self):
        self._leave_field()
        self.name = lobby.clean_name(self.name)
        self._save()
        self._when_ready(self._open_room)

    def _when_ready(self, then):
        """Run ``then`` (hosting or joining) now, or once Windows's one-time setup for online play is done
        or turned down: update() asks Windows, after the panel says why."""
        if self.firewall.busy or (self.firewall.needed() and not self.firewall.asked):
            self.view, self.preparing, self.message, self.after_setup = 'preparing', time.monotonic(), '', then
            return
        then()

    def _setup(self):
        """Windows's one-time setup, naming the emulator copy of each game here that plays online."""
        library = self.app.library
        release = getattr(library, 'release', lambda game: None)
        try:
            games = [game for game in library.games if lobby.online_modes(game, release(game))]
        except (AttributeError, TypeError):
            games = []
        self.firewall.setup(Path(library.root) / 'saves', games)

    def _open_room(self):
        try:
            self.hub = lobby.Hub(self.name, self.room_game, version=self._version(), mode=self.mode).start()
        except (OSError, ValueError) as exc:
            self.message = f'Could not open a room: {exc}'
            return
        self.view = 'hosting'
        self.message = ''

    def join(self, room=None):
        """Join with the invite code typed in; ``room`` (found on this network), at its address there."""
        self._leave_field()
        text = self.address.strip()
        room, self.picked = room or self.picked, None
        try:
            host, port, key = lobby.parse_address(text)
        except ValueError as exc:
            host = port = key = None
            if room is None:
                self.message = str(exc)
                return
            try:
                key = lobby.parse_key(text)  # The code's key part alone will do
            except ValueError:
                pass
        if room is not None:
            host, port = room['address'], room['port']
        if key is None:
            if room is not None:
                self.picked = room
                self._focus('address')
            self.message = (f"Paste {room['name']}'s invite code to join their room." if room
                            else 'Paste the invite code the host sent you.')
            return
        self.name = lobby.clean_name(self.name)
        self._save()
        self._when_ready(lambda: self._connect((host, port), key))

    def _connect(self, address, key):
        self.guest = lobby.Guest(address, self.name, self.room_game, version=self._version(), key=key)
        self.view = 'joining'
        self.message = ''

    def join_room(self, room):
        self.join(room)

    def next_mode(self):
        """The menu's room type button: the next way this game plays online."""
        self.mode = self.modes[(self.modes.index(self.mode) + 1) % len(self.modes)]

    def toggle_visible(self):
        if self.hub is not None:
            self.hub.visible = not self.hub.visible

    def leave(self):
        """Close the room (host) or leave it (guest); back to the start."""
        if self.hub is not None:
            self.hub.close()
            self.hub = None
        if self.guest is not None:
            self.guest.leave()
            self.guest = None
        self.view = 'menu'
        self.after_setup = None
        self.playing = False

    def close(self):
        self.leave()
        self.closed = True
        self._leave_field()

    def start(self):
        """The host's Start game."""
        if self.hub is None or self.playing:
            return
        try:
            settings = self.hub.start_game()
        except ValueError as exc:
            self.message = str(exc)
            return
        problem = self.app.start_online(self.game, settings)
        if problem:
            self.hub.end_game()
            self.message = problem
            return
        self.playing = True
        self.message = ''

    def game_ended(self, message):
        """The game this panel started has closed."""
        self.playing = False
        if self.hub is not None:
            self.hub.end_game()  # The room stays open for another game
        if self.guest is not None and not self.guest.closed:
            self.guest.game_status(False, message or '')

    def update(self):
        if self.firewall.message:
            self.message, self.firewall.message = self.firewall.message, ''
        if self.view == 'preparing' and not self.firewall.busy:
            if not (self.firewall.needed() and not self.firewall.asked):
                then, self.after_setup, self.view = self.after_setup, None, 'menu'
                if then is not None:
                    then()  # Hosting or joining, which moves the panel on (or says what went wrong)
            elif time.monotonic() - self.preparing >= SETUP_PAUSE:
                self._setup()  # Windows asks now, with the panel's explanation behind it
        guest = self.guest
        if guest is None:
            return
        if self.view == 'joining' and guest.connected:
            self.view = 'joined'
        if guest.state and guest.state.get('mode') in DESCRIPTIONS:
            self.mode = guest.state['mode']
        if guest.closed:
            self.message = guest.error or 'The room closed'
            self.guest = None
            self.view = 'menu'
            return
        while guest.started:
            start = guest.started.popleft()
            if self.playing:
                continue
            try:
                problem = self.app.start_online(self.game, guest.online_settings(start))
            except OSError as exc:
                problem = (f'Could not open the Nintendo WFC ports on this computer ({exc.strerror or exc}): '
                           'another program may be using them')
            if problem:
                self.message = problem
                guest.game_status(False, problem)
            else:
                self.playing = True
                self.message = ''
                guest.game_status(True)

    @staticmethod
    def _version():
        import updater
        build = updater.installation()
        return build.version if build else ''

    # ----- Text fields -------------------------------------------------------------

    def _focus(self, field):
        self.focus = field
        pg.key.start_text_input()

    def _leave_field(self):
        if self.focus is not None:
            self.focus = None
            pg.key.stop_text_input()

    def event(self, event):
        """Handle typing and the panel's keys; True if the event was the panel's."""
        if event.type == pg.TEXTINPUT and self.focus:
            if self.focus == 'name':
                self.name = (self.name + event.text)[:24]
            else:
                self.address = (self.address + event.text)[:64]
            return True
        if event.type != pg.KEYDOWN:
            return False
        if self.focus:
            if event.key == pg.K_BACKSPACE:
                if self.focus == 'name':
                    self.name = self.name[:-1]
                else:
                    self.address = self.address[:-1]
            elif event.key == pg.K_v and event.mod & (pg.KMOD_CTRL | pg.KMOD_META):
                try:
                    pasted = ' '.join((pg.scrap.get_text() or '').split())
                except pg.error:
                    pasted = ''
                if self.focus == 'address':
                    self.address = (self.address + pasted)[:64]
                else:
                    self.name = (self.name + pasted)[:24]
            elif event.key in (pg.K_RETURN, pg.K_KP_ENTER):
                field = self.focus
                self._leave_field()
                if field == 'address' and self.address.strip():
                    self.join()
            elif event.key in (pg.K_ESCAPE, pg.K_TAB):
                self._leave_field()
            return True
        if event.key == pg.K_ESCAPE:
            if self.view == 'menu':
                self.app.close_online()
            return True
        return event.key in (pg.K_TAB, pg.K_c, pg.K_SLASH, pg.K_RETURN) or event.key in self.app._ARROWS

    # ----- Drawing ---------------------------------------------------------------------

    def field(self, name, rect, value, placeholder):
        app = self.app
        rect = pg.Rect(rect)
        active = self.focus == name
        pg.draw.rect(app.screen, '#1a2430', rect, border_radius=8)
        pg.draw.rect(app.screen, '#a9ebad' if active else '#33465a', rect, width=2 if active else 1, border_radius=8)
        font = app.fonts[23]
        shown = value
        while shown and font.size(shown)[0] > rect.w - 24:
            shown = shown[1:]
        if shown:
            app.text(shown, rect.x + 12, rect.y + 10)
        else:
            app.text(placeholder, rect.x + 12, rect.y + 10, color='#7f91a6', width=rect.w - 24)
        if active and time.monotonic() % 1 < .6:
            x = rect.x + 13 + (font.size(shown)[0] if shown else 0)
            pg.draw.line(app.screen, '#a9ebad', (x, rect.y + 9), (x, rect.bottom - 10), 2)
        app.actions[f'online:field:{name}'] = (rect, lambda: self._focus(name))

    def draw(self):
        app = self.app
        app.box(AREA, '#1c2632')
        app.text(f"Play {self.game['title']} online", LEFT_X, AREA.y + 16, size=29, width=LEFT_W + 300)
        y = app.wrapped(DESCRIPTIONS.get(self.mode, ''), LEFT_X, AREA.y + 50, width=LEFT_W, max_lines=2)
        getattr(self, f'draw_{self.view}')(y + 14)
        if self.message:
            app.wrapped(self.message, LEFT_X, BOTTOM_Y - 46, color='#f2b8b5', width=LEFT_W, max_lines=2)

    def draw_menu(self, y):
        app = self.app
        app.text('Your name', LEFT_X, y, size=20, color='#bac9da')
        self.field('name', (LEFT_X, y + 22, 300, 40), self.name, 'Player')
        if len(self.modes) > 1:  # The room type, for hosting
            app.text('Room', LEFT_X + 312, y, size=20, color='#bac9da')
            app.action(MODE_LABELS.get(self.mode, self.mode), (LEFT_X + 312, y + 22, 170, 40), self.next_mode,
                       name='online:mode')
        elif self.wfc_note:
            app.wrapped(self.wfc_note, LEFT_X + 312, y + 2, width=LEFT_W - 312 + 60, max_lines=3)
        y += 82
        app.action('Host a room', (LEFT_X, y, 200, 40), self.host, primary=True, name='online:host')
        app.wrapped('Friends join with the invite code it shows.', LEFT_X + 214, y + 2, width=LEFT_W - 214,
                    max_lines=2)
        y += 64
        app.text("Join a friend's room", LEFT_X, y, size=20, color='#bac9da')
        self.field('address', (LEFT_X, y + 22, 300, 40), self.address,
                   f"{self.picked['name']}'s invite code" if self.picked else 'Invite code')
        app.action('Join', (LEFT_X + 312, y + 22, 118, 40), self.join, name='online:join')
        app.action('Back', (RIGHT_X + RIGHT_W - 110, BOTTOM_Y, 110, 40), app.close_online, name='online:back')
        app.text('Rooms on your network', RIGHT_X, AREA.y + 20, size=20, color='#a9ebad')
        if not self.rooms:
            app.wrapped('None found yet. Rooms on your network show up here by themselves.', RIGHT_X,
                        AREA.y + 46, width=RIGHT_W)
        for i, room in enumerate(self.rooms[:7]):
            kind = ', Nintendo WFC' if room.get('mode') == 'wfc' else ''
            label = f"{room['name']}: {room['game']}{kind}  ({room['members']}/{room['players']})"
            app.action(label, (RIGHT_X, AREA.y + 46 + i * 48, RIGHT_W, 40), lambda room=room: self.join_room(room),
                       centered=False, name=f'online:room:{i}')

    def draw_hosting(self, y):
        app, hub = self.app, self.hub
        code, reach = hub.invite()
        app.text('Invite code: send it only to your friends', LEFT_X, y, size=20, color='#bac9da',
                 width=LEFT_W - 100)
        app.action('Copy', (LEFT_X + LEFT_W - 86, y - 6, 86, 34), lambda: self.copy(code), name='online:copy')
        app.text(code, LEFT_X, y + 32, size=29, width=LEFT_W)  # Whole: friends may read it out or type it
        y += 74
        status = hub.upnp_status or 'Players on your home network can join with this code.'
        checking = status.endswith('…')
        y = app.wrapped(status, LEFT_X, y, width=LEFT_W, max_lines=5,
                        color='#bac9da' if checking else '#a9ebad' if reach == 'internet' else '#f2d8a7')
        if MACOS:
            y = app.wrapped(MAC_HOSTING_NOTE, LEFT_X, y + 4, width=LEFT_W, max_lines=3)
        state = hub.state()
        if self.mode in GUIDES:
            y = app.wrapped(guide(self.mode, False, state['players']), LEFT_X, y + 8, color='#a9ebad', width=LEFT_W,
                            max_lines=3)
        self.draw_problem(y + 8)
        notes = list(hub.notes)[-2:]
        for i, note in enumerate(notes):
            app.text(note, LEFT_X, BOTTOM_Y - 96 + 22 * i, size=20, color='#bac9da', width=LEFT_W)
        ready = sum(1 for m in state['members'] if not m['host'] and not m['problem'])
        if self.playing or state['playing']:
            app.text('Playing…', LEFT_X, BOTTOM_Y + 10, color='#a9ebad')
        elif ready:
            app.action('Start game', (LEFT_X, BOTTOM_Y, 180, 40), self.start, primary=True, name='online:start')
        else:
            app.text('Waiting for players…', LEFT_X, BOTTOM_Y + 10, color='#bac9da')
        app.action('Close room', (LEFT_X + 192, BOTTOM_Y, 150, 40), self.leave, name='online:close')
        self.draw_members(state)
        # On: computers on this network see the room in their list (joining still takes the code).
        label = 'Visible on my network'
        app.pill('online:visible', label, RIGHT_X + RIGHT_W - app.fonts[20].size(label)[0] - 26, AREA.y + 14,
                 hub.visible, self.toggle_visible)

    def draw_problem(self, y):
        """Anything about the room's network the host should know, and Windows's setup to run again."""
        app, firewall = self.app, self.firewall
        issue = netguard.problem(self.mode, self.hub.guard(), firewall)
        if issue is None:
            return
        text, fixable = issue
        button = fixable and not firewall.busy
        app.wrapped(text, LEFT_X, y, color='#f2d8a7', width=LEFT_W - (118 if button else 0), max_lines=3)
        if button:  # Windows asks again
            app.action('Set up', (LEFT_X + LEFT_W - 106, y - 2, 106, 36), self._setup, name='online:setup')

    def draw_preparing(self, y):
        """Hosting or joining waits for Windows's one-time setup, and says what Windows is about to ask."""
        app = self.app
        if self.firewall.state is None and self.firewall.busy and not self.firewall.asked:
            app.text('Getting ready…', LEFT_X, y, width=LEFT_W, color='#bac9da')
        else:
            app.text('One-time setup for online play', LEFT_X, y, size=23, width=LEFT_W)
            app.wrapped('Windows will ask whether Retro Pocket may make changes to this computer. Choose Yes: '
                        'it lets friends join the rooms you host, keeps the games you play together private to '
                        'the room, and stops Windows asking about them. Windows asks only this once.',
                        LEFT_X, y + 34, width=LEFT_W, max_lines=6)
        app.action('Cancel', (LEFT_X, BOTTOM_Y, 130, 40), self.leave, name='online:cancel')

    def draw_joining(self, y):
        self.app.text('Connecting to the room…', LEFT_X, y, width=LEFT_W)
        if MACOS:
            self.app.wrapped(MAC_JOINING_NOTE, LEFT_X, y + 40, width=LEFT_W, max_lines=3)
        self.app.action('Cancel', (LEFT_X, BOTTOM_Y, 130, 40), self.leave, name='online:cancel')

    def draw_joined(self, y):
        app, guest = self.app, self.guest
        state = guest.state or {}
        app.text(f"{state.get('host', 'The host')}'s room: {state.get('game', '')}", LEFT_X, y, width=LEFT_W)
        y += 30
        mine = next((m for m in state.get('members', ()) if m['id'] == guest.member), None)
        color = '#a9ebad'
        if guest.rejoining:
            text, color = lobby.REJOINING, '#f2d27a'
        elif self.playing:
            text = 'Playing…'
        elif mine and mine.get('problem'):
            text, color = mine['problem'], '#f2b8b5'
        elif state.get('playing'):
            text = 'The others are playing; the next game will include you.'
        else:
            text = f"Waiting for {state.get('host', 'the host')} to start the game…"
        y = app.wrapped(text, LEFT_X, y, color=color, width=LEFT_W, max_lines=3)
        if self.mode in GUIDES:
            app.wrapped(guide(self.mode, True, state.get('players', 2), state.get('host', 'the host')),
                        LEFT_X, y + 8, width=LEFT_W, max_lines=3)
        if guest.error:
            app.wrapped(guest.error, LEFT_X, BOTTOM_Y - 46, color='#f2b8b5', width=LEFT_W, max_lines=2)
        app.action('Leave room', (LEFT_X, BOTTOM_Y, 150, 40), self.leave, name='online:leave')
        self.draw_members(state)

    def draw_members(self, state):
        app = self.app
        members = state.get('members', [])
        app.text(f"Players  {len(members)}/{state.get('players', 2)}", RIGHT_X, AREA.y + 20, size=20,
                 color='#a9ebad')
        y = AREA.y + 46
        for member in members[:8]:
            app.box((RIGHT_X, y, RIGHT_W, 46), '#283546', radius=8)
            role = 'host' if member['host'] else f"{member['rtt']} ms"
            app.text(member['name'], RIGHT_X + 10, y + 4, size=23, width=RIGHT_W - 90)
            app.text(role, RIGHT_X + RIGHT_W - 74, y + 6, size=20, color='#bac9da', width=66)
            detail = member['problem'] or member['game']
            app.text(detail, RIGHT_X + 10, y + 26, size=20, color='#f2b8b5' if member['problem'] else '#bac9da',
                     width=RIGHT_W - 20)
            y += 52

    def copy(self, text):
        try:
            pg.scrap.put_text(text)
            self.message = ''
            self.app.status = 'Invite code copied.'
        except pg.error:
            self.app.status = f'Invite code: {text}'
