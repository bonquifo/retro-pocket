"""Retro Pocket's logo, a handheld in a pocket, as pixel art.

Plain Python, without pygame: the launch screen and window icon
(launch_screen.py) and the Mac app icon (tools/app_icon.py) are all drawn
from these pixel maps.
"""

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
WIDTH = len(POCKET[0])
DEVICE_X = (WIDTH - len(DEVICE[0])) // 2
POCKET_Y = 15                       # The device shows above this row
HEIGHT = POCKET_Y + len(POCKET)


def pixels(rise=0, screen_on=True):
    """The logo as rows of colours ('#rrggbb', or None where clear).

    ``rise`` is how many rows of the device are still down in the pocket.
    """
    colours = PALETTE if screen_on else {**PALETTE, **SCREEN_OFF}
    grid = [[None] * WIDTH for _ in range(HEIGHT)]
    for row, line in enumerate(DEVICE):
        y = rise + row
        if y >= POCKET_Y:  # Behind the pocket
            break
        for col, key in enumerate(line):
            if key != '.':
                grid[y][DEVICE_X + col] = colours[key]
    for row, line in enumerate(POCKET):
        for col, key in enumerate(line):
            if key != '.':
                grid[POCKET_Y + row][col] = colours[key]
    return grid
