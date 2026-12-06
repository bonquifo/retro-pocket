"""Built-in player: one game in one libretro core, in its own window.

Plays Game Boy, Game Boy Color and Game Boy Advance (mGBA; Gambatte and gpSP
for link cable play), NES (Mesen), Super NES (Snes9x) and, online, Nintendo 64
(ParaLLEl N64). Every system takes the shared keyboard layout (controls.LAYOUT)
and can be played with the mouse on the on-screen pad.

Online play (netplay.py) runs the same core on every computer in lockstep:
each frame waits for every player's input, sent a few frames ahead. Link
cable play instead connects the cores' own link ports through the host.

The caller (emulator_worker.py) verifies the ROM and watches this process.
"""

import argparse
from dataclasses import dataclass, field
import faulthandler
import json
import os
from pathlib import Path
import signal
import sys
import time
import traceback

if __name__ == '__main__' and sys.stderr is not None:
    # Register before Pygame so its crash handler doesn't mask the original signal.
    faulthandler.enable()

os.environ.setdefault('PYGAME_HIDE_SUPPORT_PROMPT', '1')
import pygame as pg

from controls import C_KEYS, DPAD_KEYS, KEYS, LAYOUT, MOUSE, pad_rects
import savestates
from viewport import WindowFrame, draw_fullscreen_icon, fit_rect, open_window, render_text, surface_point

BG, SURFACE = '#121820', '#283546'
INK, MUTED, ACCENT, DARK, YELLOW = '#f2f6fc', '#bac9da', '#a9ebad', '#123323', '#e8c84a'
W, H = 840, 620
EXIT_RECT = (670, 12, 144, 40)
SAVE_INTERVAL = 10
NOTE_SECONDS = 3  # How long "Saved to slot 2" and the like stay on the status line
HELP = 'Arrows: D-pad  •  X/Z: A/B  •  Q/W: L/R  •  Enter: Start  •  Right Shift: Select'
HELP_NO_SHOULDERS = 'Arrows: D-pad  •  X/Z: A/B  •  Enter: Start  •  Right Shift: Select'
NO_SHOULDER_PLATFORMS = {'GB', 'GBC', 'NES'}  # No L or R button on these.
ANALOG_MAX = 0x7fff
# Triangle points for the D-pad labels, as fractions of the button's half-size.
# The default pygame font has no arrow glyphs, so the arrows are drawn.
ARROWS = {
    'up': ((0, -.45), (-.5, .3), (.5, .3)),
    'down': ((0, .45), (-.5, -.3), (.5, -.3)),
    'left': ((-.45, 0), (.3, -.5), (.3, .5)),
    'right': ((.45, 0), (-.3, -.5), (-.3, .5)),
}
DIRECTIONS = tuple(ARROWS)


@dataclass(frozen=True)
class System:
    """How one console's controls reach the keyboard, the mouse and the core."""
    keys: dict                 # pygame key name -> control
    pad: dict                  # control -> (x, y, w, h) on the 840x620 layout
    help: str
    labels: dict = field(default_factory=dict)   # control -> label on the on-screen pad
    retropad: dict = field(default_factory=dict)  # control -> RetroPad button, when not the same name
    sticks: dict = field(default_factory=dict)    # control -> (stick, axis, direction)
    core: str = 'mgba'          # The libretro core that plays it
    save_format: str = 'mgba'


def _handheld_pad(shoulders):
    pad = pad_rects(W, H)
    if not shoulders:
        del pad['l'], pad['r']
    return pad


def _snes_pad():
    pad = pad_rects(W, H)
    cx, cy = W // 2, H - 149
    pad.update({'x': (cx + 190, cy - 12, 46, 36), 'y': (cx + 140, cy + 30, 46, 36),
                'a': (cx + 240, cy + 30, 46, 36), 'b': (cx + 190, cy + 72, 46, 36)})
    return pad


def _n64_pad():
    base = pad_rects(W, H)
    cx, cy = W // 2, H - 149
    pad = {direction: base[direction] for direction in DIRECTIONS}  # The stick
    pad.update({
        'l': (cx - 111, cy, 43, 34), 'z': (cx - 24, cy, 48, 34), 'r': (cx + 40, cy, 43, 34),
        'start': (cx - 38, cy + 76, 76, 34),
        'b': (cx + 95, cy + 40, 45, 38), 'a': (cx + 145, cy + 70, 45, 38),
        'c_up': (cx + 232, cy - 10, 40, 32), 'c_left': (cx + 190, cy + 28, 40, 32),
        'c_right': (cx + 274, cy + 28, 40, 32), 'c_down': (cx + 232, cy + 66, 40, 32),
    })
    return pad


_BASE_KEYS = dict(KEYS)  # Arrows, X/Z, Q/W, Enter and Right Shift (controls.LAYOUT)
_NO_SHOULDER_KEYS = {key: control for key, control in KEYS.items() if control not in ('l', 'r')}

SYSTEMS = {
    'GB': System(_NO_SHOULDER_KEYS, _handheld_pad(False), HELP_NO_SHOULDERS),
    'GBC': System(_NO_SHOULDER_KEYS, _handheld_pad(False), HELP_NO_SHOULDERS),
    'GBA': System(_BASE_KEYS, _handheld_pad(True), HELP),
    'NES': System(_NO_SHOULDER_KEYS, _handheld_pad(False), HELP_NO_SHOULDERS, core='mesen', save_format='raw'),
    'SNES': System(
        {**_BASE_KEYS, LAYOUT['x']: 'x', LAYOUT['y']: 'y'}, _snes_pad(),
        'Arrows: D-pad  •  X/Z: A/B  •  S/A: X/Y  •  Q/W: L/R  •  Enter: Start  •  Right Shift: Select',
        core='snes9x', save_format='raw'),
    'N64': System(
        {**{LAYOUT[d]: d for d in DIRECTIONS}, LAYOUT['a']: 'a', LAYOUT['b']: 'b', LAYOUT['y']: 'z',
         LAYOUT['l']: 'l', LAYOUT['r']: 'r', LAYOUT['start']: 'start', 'd': 'half',
         **{key: f'dpad_{d}' for d, key in DPAD_KEYS.items()}, **{key: f'c_{d}' for d, key in C_KEYS.items()}},
        _n64_pad(),
        'Arrows: stick (D: gently)  •  X/Z: A/B  •  A: Z  •  Q/W: L/R  •  I J K L: C  •  T F G H: D-pad  •  Enter: Start',
        labels={'z': 'Z', 'c_up': 'C', 'c_down': 'C', 'c_left': 'C', 'c_right': 'C'},
        # ParaLLEl N64's standard layout: N64 A and B on RetroPad B and Y, Z on L2, C buttons on the right stick.
        retropad={'a': 'b', 'b': 'y', 'z': 'l2', **{f'dpad_{d}': d for d in DIRECTIONS}},
        sticks={'up': (0, 1, -1), 'down': (0, 1, 1), 'left': (0, 0, -1), 'right': (0, 0, 1),
                'c_up': (1, 1, -1), 'c_down': (1, 1, 1), 'c_left': (1, 0, -1), 'c_right': (1, 0, 1)},
        core='parallel_n64', save_format='raw'),
}
# Link cable play swaps in a core that can talk to another copy of itself.
LINK_CORES = {'GB': ('gambatte', 'gambatte'), 'GBC': ('gambatte', 'gambatte'), 'GBA': ('gpsp', 'gpsp')}
CORE_OPTIONS = {
    'parallel_n64': {
        'parallel-n64-gfxplugin': 'angrylion',  # The software renderer: this player draws no OpenGL
        'parallel-n64-angrylion-multithread': 'all threads',
        'parallel-n64-angrylion-vioverlay': 'Filtered',
        'parallel-n64-cpucore': 'dynamic_recompiler',
        'parallel-n64-pak1': 'memory', 'parallel-n64-pak2': 'memory',
        'parallel-n64-pak3': 'memory', 'parallel-n64-pak4': 'memory',
    },
    'gpsp': {'gpsp_rtc_time_source': 'system'},
}


def pad_state(system: System, controls):
    """The RetroPad buttons and analog sticks for the held ``controls``: (buttons, analog)."""
    buttons, analog = set(), {}
    tilt = ANALOG_MAX // 2 if 'half' in controls else ANALOG_MAX
    for control in controls:
        stick = system.sticks.get(control)
        if stick is not None:
            index, axis, direction = stick
            analog[(index, axis)] = analog.get((index, axis), 0) + direction * tilt
        elif control != 'half':
            buttons.add(system.retropad.get(control, control))
    return frozenset(buttons), {key: value for key, value in analog.items() if value}


def frame_surface(frame):
    """A pygame surface showing a core's frame as it is in memory (no conversion), or None."""
    from core import PIXEL_MASKS
    raw, width, height, pitch, fmt = frame
    bits, red, green, blue = PIXEL_MASKS[fmt]
    surface = pg.Surface((pitch * 8 // bits, height), 0, bits, (red, green, blue, 0))
    if surface.get_pitch() != pitch:
        return None
    surface.get_buffer().write(raw.ljust(pitch * height, b'\0'))
    return surface.subsurface((0, 0, width, height))


class Control:
    """The library's commands for this game (savestates.py): save, load, reset and focus.

    ``states`` is False during online play, where only focus is taken: a
    loaded state would leave the other players' games behind.
    """
    EVERY = 0.2  # Seconds between looks at the command file

    def __init__(self, save_dir, core_name, platform=None, states=True):
        self.folder = Path(save_dir)
        self.core_name, self.platform, self.states = core_name, platform, states
        # A command already there is from before this game started: never acted on.
        self.seq = self._seq(savestates.read_json(self.folder / savestates.CONTROL))
        self.next_check = 0.0

    @staticmethod
    def _seq(command):
        seq = command.get('seq') if command else 0
        return seq if type(seq) is int and seq >= 0 else 0

    def poll(self, now):
        """The library's next new command, or None."""
        if now < self.next_check:
            return None
        self.next_check = now + self.EVERY
        command = savestates.read_json(self.folder / savestates.CONTROL)
        seq = self._seq(command)
        if seq <= self.seq:
            return None
        self.seq = seq
        return command

    def reply(self, seq, ok=True, message=''):
        try:
            savestates.write_json(self.folder / savestates.REPLY, {
                'seq': seq, 'ok': ok, 'message': message, 'ready': True, 'states': self.states,
                'pid': os.getpid()})
        except OSError as exc:
            print(f'Could not answer the library: {exc}', file=sys.stderr)


class Player:
    def __init__(self, core, title, shoulders=True, system=None, session=None, control=None, load_slot=None):
        self.core = core
        self.title = title
        self.control = control      # Commands from the library (Control), or None
        self.load_slot = load_slot  # A save slot to load once the game has started
        self.note, self.note_until = '', 0.0  # The last command's result, shown for a moment
        if system is None:
            system = SYSTEMS['GBA'] if shoulders else SYSTEMS['GB']
        self.system = system
        self.shoulders = 'l' in system.pad
        self.help = system.help
        self.session = session  # netplay: lockstep or link play, or None
        self.held_keys = set()
        self.held_mouse = {}
        self.frame = None         # (width, height, RGB bytes), from cores that only offer run()
        self.image = None         # The last frame as a surface
        self.next_save = time.monotonic() + SAVE_INTERVAL
        pg.display.init()
        pg.font.init()
        self.window = open_window(f'{title} — Retro Pocket', (W, H))
        self.window_frame = WindowFrame(self.window)
        self.layout_size = None
        self.refresh_layout()
        self.channel = None
        self.audio_status = self.save_status = ''
        try:
            pg.mixer.init(frequency=round(core.sample_rate), size=-16, channels=2, buffer=512)
            self.channel = pg.mixer.Channel(0)
        except pg.error:
            self.audio_status = 'Audio unavailable; playing without sound.'

    def refresh_layout(self):
        self.screen = self.window.get_surface()
        width, height = self.screen.get_size()
        if self.layout_size == (width, height):
            return
        self.layout_size = (width, height)
        scale = min(width / W, height / H, 2.5)

        def scaled(value):
            return max(1, round(value * scale))

        margin = scaled(28)
        self.area = pg.Rect(margin, scaled(60), max(0, width - 2 * margin),
                            max(0, height - scaled(229)))
        self.picture = pg.Rect(0, 0, 0, 0)
        self.exit_rect = pg.Rect(width - scaled(W - EXIT_RECT[0]), scaled(12), scaled(144), scaled(40))
        self.pads = {button: pg.Rect(width // 2 + round((x - W // 2) * scale),
                                     height - scaled(H - y), scaled(w), scaled(h))
                     for button, (x, y, w, h) in self.system.pad.items()}
        self.fullscreen_rect = pg.Rect(self.exit_rect.left - scaled(50), scaled(12), scaled(40), scaled(40))
        self.title_rect = (margin, scaled(22), max(0, self.fullscreen_rect.left - 2 * margin), scaled(36))
        self.status_rect = (margin, height - scaled(30), max(0, width - 2 * margin), scaled(24))
        self.fonts = {size: pg.font.Font(None, scaled(size)) for size in (20, 23, 29)}

    def draggable(self, pos):
        """The top bar, away from its buttons, moves the window."""
        self.refresh_layout()
        point = surface_point(pos, self.screen.get_size(), self.window.size, self.screen.get_rect())
        return (point is not None and point[1] < self.area.top
                and not self.exit_rect.collidepoint(point) and not self.fullscreen_rect.collidepoint(point))

    def handle_event(self, event):
        """Return false when the window should close."""
        if event.type in (pg.QUIT, pg.WINDOWCLOSE):
            return False
        if self.window_frame.handle(event, self.draggable):
            return True
        if event.type == pg.WINDOWFOCUSLOST:
            self.held_keys.clear()
            self.held_mouse.clear()
        elif event.type == pg.KEYDOWN:
            if event.key == pg.K_ESCAPE:
                return False
            key = pg.key.name(event.key)
            if key in self.system.keys:
                self.held_keys.add(key)
        elif event.type == pg.KEYUP:
            self.held_keys.discard(pg.key.name(event.key))
        elif event.type == pg.MOUSEBUTTONDOWN:
            if event.button == 1:
                self.refresh_layout()
                point = surface_point(event.pos, self.screen.get_size(), self.window.size, self.screen.get_rect())
                if point is None:
                    return True
                if self.exit_rect.collidepoint(point):
                    return False
                if self.fullscreen_rect.collidepoint(point):
                    self.window_frame.toggle_fullscreen()
                    return True
                for button, rect in self.pads.items():
                    if rect.collidepoint(point):
                        self.held_mouse[1] = button
                        break
            elif event.button in MOUSE:
                self.held_mouse[event.button] = MOUSE[event.button]
        elif event.type == pg.MOUSEBUTTONUP:
            self.held_mouse.pop(event.button, None)
        return True

    def controls(self):
        """The controls held now, by keyboard and mouse."""
        return {self.system.keys[key] for key in self.held_keys if key in self.system.keys} | set(
            self.held_mouse.values())

    def draw(self, buttons):
        self.refresh_layout()
        self.screen.fill(BG)
        self.text(self.title, self.title_rect, 29, INK)
        self.draw_button(self.exit_rect, 'Close · Esc', False, size=23)
        pg.draw.rect(self.screen, SURFACE, self.fullscreen_rect, border_radius=10)
        draw_fullscreen_icon(self.screen, self.fullscreen_rect, INK, exit_icon=self.window_frame.fullscreen)
        pg.draw.rect(self.screen, '#080b10', self.area, border_radius=10)
        image = self.image
        if image is None and self.frame is not None:
            width, height, rgb = self.frame
            image = pg.image.frombytes(rgb, (width, height), 'RGB')
        if image is not None:
            width, height = image.get_size()
            aspect = getattr(self.core, 'geometry', (0, 0, 0))[2]
            if aspect and aspect > 0:  # The console's shape, not its pixel count (SNES, N64)
                width = round(height * aspect)
            self.picture = fit_rect((width, height), self.area.size).move(self.area.topleft)
            if self.picture.w and self.picture.h:
                self.screen.blit(pg.transform.scale(image, self.picture.size), self.picture)
        for button, rect in self.pads.items():
            pressed = button in buttons
            if button in ARROWS:
                self.draw_arrow(rect, ARROWS[button], pressed)
            elif button.startswith('c_'):
                self.draw_arrow(rect, ARROWS[button[2:]], pressed, YELLOW)
            else:
                self.draw_button(rect, self.system.labels.get(button, button.upper()), pressed)
        note = self.note if time.monotonic() < self.note_until else ''
        status = (self.save_status or note or (self.session.status if self.session else '') or self.audio_status
                  or self.help)
        self.text(status, self.status_rect, 20, MUTED)
        self.window_frame.draw_grip(self.screen)
        self.window.flip()

    def text(self, text, rect, size, color):
        label = render_text(self.fonts[size], text, color)
        self.screen.blit(label, rect[:2], (0, 0, rect[2], rect[3]))

    def draw_button(self, rect, text, pressed, size=20):
        pg.draw.rect(self.screen, ACCENT if pressed else SURFACE, rect, border_radius=10)
        label = render_text(self.fonts[size], text, DARK if pressed else INK)
        self.screen.blit(label, label.get_rect(center=rect.center))

    def draw_arrow(self, rect, points, pressed, color=INK):
        pg.draw.rect(self.screen, ACCENT if pressed else SURFACE, rect, border_radius=10)
        half = min(rect.w, rect.h) * .4
        pg.draw.polygon(self.screen, DARK if pressed else color,
                        [(rect.centerx + x * half, rect.centery + y * half) for x, y in points])

    def show_frame(self):
        raw = self.core.frame()
        if raw is not None:
            self.image = frame_surface(raw)
            if self.image is None:  # A pitch pygame can't take as it is: convert
                self.frame = self.core.frame_rgb()

    def step(self, buttons):
        """Run what is due this tick: one frame, none while online play waits, or two to catch up."""
        core = self.core
        if self.session is not None:
            for _ in range(self.session.frames_due()):
                inputs = self.session.exchange(pad_state(self.system, buttons))
                if inputs is None:
                    break
                for port, (pressed, analog) in inputs.items():
                    core.set_input(port, pressed, analog)
                core.advance()
                self.session.after_frame(core)
            self.show_frame()
        elif hasattr(core, 'set_input'):
            pressed, analog = pad_state(self.system, buttons)
            core.set_input(0, pressed, analog)
            core.advance()
            self.show_frame()
        else:  # A core with only run(): handhelds' buttons by name
            frame = core.run(buttons)
            if frame is not None:
                self.frame = frame
        if core.audio and self.channel is not None and self.channel.get_queue() is None:
            chunk = pg.mixer.Sound(buffer=bytes(core.audio))
            if self.channel.get_busy():
                self.channel.queue(chunk)
            else:
                self.channel.play(chunk)
        core.audio.clear()

        now = time.monotonic()
        if now >= self.next_save:
            self.next_save = now + SAVE_INTERVAL
            try:
                core.save()
                self.save_status = ''
            except OSError as exc:
                self.save_status = f'Could not save: {exc}'
                traceback.print_exc()

    def command(self, command):
        """Carry out one of the library's commands: (worked, what to say)."""
        name, slot = command.get('command'), command.get('slot')
        control = self.control
        try:
            if name == 'focus':
                self.window.focus()
                return True, ''
            if name not in savestates.COMMANDS:
                return False, "Retro Pocket's game window doesn't know that command"
            if not control.states:
                return False, "Save states aren't available during online play"
            if name == 'reset':
                self.core.reset()
                self.held_keys.clear()
                self.held_mouse.clear()
                return True, 'Game reset'
            path = savestates.slot_path(control.folder, slot)
            if name == 'save':
                savestates.write_file(path, savestates.pack(control.core_name, control.platform,
                                                            self.core.serialize()))
                return True, f'Saved to slot {slot + 1}'
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                return False, f'Slot {slot + 1} is empty'
            self.core.unserialize(savestates.unpack(data, control.core_name))
            self.held_keys.clear()
            self.held_mouse.clear()
            return True, f'Loaded slot {slot + 1}'
        except (OSError, ValueError, RuntimeError, pg.error) as exc:
            traceback.print_exc()
            return False, str(exc)

    def take_commands(self):
        command = self.control.poll(time.monotonic())
        if command is None:
            return
        ok, message = self.command(command)
        if message:
            self.note, self.note_until = message, time.monotonic() + NOTE_SECONDS
        self.control.reply(self.control.seq, ok, message)

    def run(self):
        clock = pg.time.Clock()
        fps = round(self.core.fps)
        started = False
        while True:
            for event in pg.event.get():
                if not self.handle_event(event):
                    return
            if self.session is not None and self.session.finished:
                return
            buttons = self.controls()
            self.step(buttons)
            if self.control is not None:
                if not started:
                    # After the first frame (ParaLLEl N64 restores states only once it has run one):
                    # load the slot asked for, then tell the library the game is up.
                    started = True
                    ok, message = True, ''
                    if self.load_slot is not None:
                        ok, message = self.command({'command': 'load', 'slot': self.load_slot})
                        self.note, self.note_until = message, time.monotonic() + NOTE_SECONDS
                    self.control.reply(self.control.seq, ok, message)
                else:
                    self.take_commands()
            self.draw(buttons)
            clock.tick(fps)


def absolute_path(value):
    path = Path(value)
    if not path.is_absolute():
        raise argparse.ArgumentTypeError('expected an absolute path')
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description='Play a staged ROM in its own window')
    parser.add_argument('rom', metavar='ABS_STAGED_ROM', type=absolute_path)
    parser.add_argument('core', metavar='ABS_CORE', type=absolute_path)
    parser.add_argument('save_dir', metavar='ABS_SAVEDIR', type=absolute_path)
    parser.add_argument('title', metavar='TITLE')
    parser.add_argument('--platform', help='catalogue platform: GB, GBC, GBA, NES, SNES or N64')
    parser.add_argument('--online', help='online play: JSON from the lobby (netplay.py)')
    parser.add_argument('--load-state', type=int, choices=range(1, savestates.SLOTS + 1), metavar='SLOT',
                        help='start from this save slot (1-4)')
    args = parser.parse_args(argv)
    try:
        online = json.loads(args.online) if args.online else None
        play(args.rom, args.core, args.save_dir, args.title, platform=args.platform, online=online,
             load_slot=None if args.load_state is None else args.load_state - 1)
    except Exception as exc:
        traceback.print_exc()
        print(f'RETRO_POCKET_ERROR: {exc}', file=sys.stderr)
        return 1
    return 0


def _exit_on_signal(signum, frame):
    raise SystemExit(128 + signum)  # Unwinds through play(), which saves.


# Logout, a hangup, a polite kill or (Windows) Ctrl+Break. Windows has no
# SIGHUP; closing the window there, even when asked by Retro Pocket, is a
# normal quit that also saves.
_STOP_SIGNALS = tuple(getattr(signal, name) for name in ('SIGTERM', 'SIGHUP', 'SIGBREAK') if hasattr(signal, name))


def open_core(rom_path, core_path, save_dir, platform, online=None, session=None):
    """The core for this game, with its save format and options."""
    from core import Core
    system = SYSTEMS.get(platform)
    name = Path(core_path).name.split('_libretro')[0]
    if platform is None or (system is not None and system.core == 'mgba' and name == 'mgba' and not online):
        return Core(rom_path.read_bytes(), str(core_path), save_dir)  # mGBA, as always
    save_format = system.save_format if system else 'raw'
    if name in ('gambatte', 'gpsp'):
        save_format = name  # The same cartridge.sav, converted for the core
    if online and online.get('mode') == 'lockstep' and online.get('slot', 0) != 0:
        save_format = None  # A guest plays the host's game: its own save stays untouched
    options = dict(CORE_OPTIONS.get(name, {}))
    if online:
        options.update(online.get('options', {}))
    if session is not None and hasattr(session, 'core_options'):
        options.update(session.core_options())  # Link cable settings
    needs_path = name in ('gpsp',)
    return Core(None if needs_path else rom_path.read_bytes(), str(core_path), save_dir,
                path=rom_path, options=options, save_format=save_format,
                username=(online or {}).get('name', 'Player'))


def play(rom_path, core_path, save_dir, title, shoulders=True, platform=None, online=None, load_slot=None):
    session = None
    if online:
        import netplay
        session = netplay.connect(online)  # Before the core: link play may need its relay running
    try:
        core = open_core(rom_path, core_path, save_dir, platform, online, session)
    except BaseException:
        if session is not None:
            session.close()
        raise
    system = SYSTEMS.get(platform) or (SYSTEMS['GBA'] if shoulders else SYSTEMS['GB'])
    # Logout, shutdown or a polite kill must not drop up to SAVE_INTERVAL
    # seconds of progress. Force close (SIGKILL, or ending the process tree on Windows) still can.
    previous = {s: signal.signal(s, _exit_on_signal) for s in _STOP_SIGNALS}
    try:
        try:
            if session is not None:
                session.start(core)
            # The library's save, load, reset and focus commands; states only when playing alone.
            control = Control(save_dir, Path(core_path).name.split('_libretro')[0], platform,
                              states=session is None)
            Player(core, title, system=system, session=session, control=control,
                   load_slot=load_slot if session is None else None).run()
        finally:
            core.save()
    finally:
        try:
            for number, handler in previous.items():
                signal.signal(number, handler)
            if session is not None:
                session.close()
            core.close()
        finally:
            render_text.cache_clear()
            pg.quit()


if __name__ == '__main__':
    raise SystemExit(main())
