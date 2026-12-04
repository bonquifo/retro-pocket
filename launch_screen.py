"""Retro Pocket's launch screen and logo: a pixel-art handheld rising out of a pocket.

The logo is drawn from the pixel maps below, so it needs no image files and
stays sharp at any whole-number scale. The window icon is the same logo.
"""
from functools import lru_cache
import time

import pygame as pg

# The library's colours (app.py).
BG, SURFACE, INK, MUTED, ACCENT, HINT = '#121820', '#283546', '#f2f6fc', '#bac9da', '#a9ebad', '#7f91a6'

PALETTE = {
    'k': '#0a0e13',  # Outline, d-pad
    'B': '#dde5ee',  # Shell
    'b': '#b3c0cf',  # Shell, shaded edge
    'f': '#283546',  # Screen bezel
    's': '#a9ebad',  # Screen
    'd': '#123323',  # Screen picture
    'r': '#ff8a80',  # Buttons
    'p': '#35557d',  # Pocket
    'q': '#284466',  # Pocket hem
    't': '#a9ebad',  # Stitching
}
SCREEN_OFF = {'s': '#1d2c27', 'd': '#1d2c27'}

DEVICE = (
    '.kkkkkkkkkkkk.',
    'kBBBBBBBBBBBbk',
    'kBffffffffffbk',
    'kBfssssssssfbk',
    'kBfsssdssssfbk',
    'kBfsssddsssfbk',
    'kBfsssdddssfbk',
    'kBfsssddsssfbk',
    'kBfsssdssssfbk',
    'kBfssssssssfbk',
    'kBffffffffffbk',
    'kBBBBBBBBBBBbk',
    'kBBkBBBBBBrBbk',
    'kBkkkBBBBrBBbk',
    'kBBkBBBBBBBBbk',
    'kBBBBBBBBBBBbk',
    'kBBBBBBBBBBBbk',
    '.kkkkkkkkkkkk.',
)
POCKET = (
    'kkkkkkkkkkkkkkkkkkkkkk',
    'kqqqqqqqqqqqqqqqqqqqqk',
    'kq' + 'tq' * 9 + 'qk',
    'kqqqqqqqqqqqqqqqqqqqqk',
    'kppppppppppppppppppppk',
    'kptpppppppppppppppptpk',
    'kppppppppppppppppppppk',
    'kptpppppppppppppppptpk',
    'kppppppppppppppppppppk',
    'kptpppppppppppppppptpk',
    'kppppppppppppppppppppk',
    '.kkpt' + 'p' * 12 + 'tpkk.',
    '...kkpt' + 'p' * 8 + 'tpkk...',
    '.....kkpt' + 'p' * 4 + 'tpkk.....',
    '.......kkpttpkk.......',
    '.........kkkk.........',
)
LOGO_W = len(POCKET[0])
DEVICE_X = (LOGO_W - len(DEVICE[0])) // 2
POCKET_Y = 15                       # The device shows above this row
LOGO_H = POCKET_Y + len(POCKET)
RISE_ROWS = 11                      # How deep in the pocket the device starts

# Seconds from launch.
RISE = 0.55                         # The device rises out of the pocket; then its screen lights up
TITLE_IN = (0.3, 0.7)               # The name fades in
SHORTEST, LONGEST = 1.6, 4.0        # Shown at least this long, longer while games load, but no longer than this
FADE = 0.35                         # Cross-fade into the library


def _paint(surface, rows, x, y, colours, clip_rows=None):
    for row, line in enumerate(rows):
        if clip_rows is not None and y + row >= clip_rows:
            break
        for col, key in enumerate(line):
            if key != '.':
                surface.set_at((x + col, y + row), colours.get(key, PALETTE[key]))


@lru_cache(maxsize=64)
def logo(scale=1, rise=0, screen_on=True):
    """The logo, ``scale`` screen pixels to a logo pixel; ``rise`` rows of the device still in the pocket."""
    art = pg.Surface((LOGO_W, LOGO_H), pg.SRCALPHA)
    colours = PALETTE if screen_on else {**PALETTE, **SCREEN_OFF}
    _paint(art, DEVICE, DEVICE_X, rise, colours, clip_rows=POCKET_Y)
    _paint(art, POCKET, 0, POCKET_Y, colours)
    return pg.transform.scale(art, (LOGO_W * scale, LOGO_H * scale)) if scale != 1 else art


def window_icon(size=64):
    """The logo, centred on a transparent square, at the largest whole scale that fits."""
    icon = pg.Surface((size, size), pg.SRCALPHA)
    art = logo(max(1, size // max(LOGO_W, LOGO_H)))
    icon.blit(art, art.get_rect(center=(size // 2, size // 2)))
    return icon


def _ease_out(progress):
    progress = min(1.0, max(0.0, progress))
    return 1 - (1 - progress) ** 3


class LaunchScreen:
    """What the window shows while Retro Pocket starts, and when to cross-fade into the library."""

    def __init__(self, size, version=None, clock=time.monotonic):
        self.size, self.version, self.clock = size, version, clock
        self.started = clock()
        self.leaving = None             # When the cross-fade began
        self.frame = pg.Surface(size)
        self.title = None

    def elapsed(self):
        return self.clock() - self.started

    def skip(self):
        """A key or click: go to the library now."""
        if self.leaving is None:
            self.leaving = self.clock()

    def step(self, busy=False):
        """Start the cross-fade once shown long enough (while ``busy``, up to the longest)."""
        elapsed = self.elapsed()
        if self.leaving is None and (elapsed >= LONGEST or elapsed >= SHORTEST and not busy):
            self.leaving = self.clock()

    @property
    def done(self):
        return self.leaving is not None and self.clock() - self.leaving >= FADE

    def opacity(self):
        """255 while shown, falling to 0 over the cross-fade."""
        if self.leaving is None:
            return 255
        return max(0, min(255, round(255 * (1 - (self.clock() - self.leaving) / FADE))))

    def render(self, fonts, status=''):
        """Draw the current frame; ``fonts`` maps sizes to fonts (20 and 40 at least)."""
        frame = self.frame
        frame.fill(BG)
        width, height = self.size
        elapsed = self.elapsed()
        rise = round(RISE_ROWS * (1 - _ease_out(elapsed / RISE)))
        scale = max(1, min(6, height // (LOGO_H * 3)))
        art = logo(scale, rise, screen_on=elapsed >= RISE)
        logo_rect = art.get_rect(midbottom=(width // 2, height * 54 // 100))
        frame.blit(art, logo_rect)

        if self.title is None:
            self.title = _title(fonts[40])
        title = self.title
        title_alpha = round(255 * min(1.0, max(0.0, (elapsed - TITLE_IN[0]) / (TITLE_IN[1] - TITLE_IN[0]))))
        if title_alpha:
            title.set_alpha(title_alpha)
            frame.blit(title, title.get_rect(midtop=(width // 2, logo_rect.bottom + 26)))
            title.set_alpha(None)

        # Three blocks, lit in turn: still starting.
        dots_y = logo_rect.bottom + 26 + title.get_height() + 22
        lit = int(elapsed / 0.2) % 3
        for i in range(3):
            block = pg.Rect(0, 0, 8, 8)
            block.center = (width // 2 + (i - 1) * 18, dots_y)
            pg.draw.rect(frame, ACCENT if i == lit else SURFACE, block)
        if status:
            text = fonts[20].render(status, True, MUTED)
            frame.blit(text, text.get_rect(midtop=(width // 2, dots_y + 18)))
        if self.version:
            text = fonts[20].render(f'Version {self.version}', True, HINT)
            frame.blit(text, text.get_rect(midbottom=(width // 2, height - 24)))
        return frame


def _title(font):
    """RETRO POCKET, spaced out, the second word in the accent colour."""
    spacing = max(1, font.get_height() // 10)
    words = [(word, colour) for word, colour in (('RETRO', INK), ('POCKET', ACCENT))]
    letters = [font.render(letter, True, colour) for word, colour in words for letter in word]
    gap = font.size(' ')[0]
    width = sum(letter.get_width() for letter in letters) + spacing * (len(letters) - 2) + gap
    title = pg.Surface((width, font.get_height()), pg.SRCALPHA)
    x = 0
    for i, letter in enumerate(letters):
        title.blit(letter, (x, 0))
        x += letter.get_width() + (gap if i == len(words[0][0]) - 1 else spacing)
    return title
