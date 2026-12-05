#!/bin/sh
# Retro Pocket for Linux: create the Python environment, install pygame-ce and
# the emulators that work on any distribution (libretro cores, melonDS, Azahar
# and Cemu, into emulators/). Dolphin, Mupen64Plus and DeSmuME come from your
# distribution's packages (see README.md); this says which are missing.
# Run it again at any time to repair or update.
set -eu
cd "$(dirname "$0")"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  echo "Python 3.11 or newer is needed as python3."
  exit 1
fi
if [ ! -x .venv/bin/python ]; then
  echo "Creating the Python environment..."
  python3 -m venv .venv || { echo "Install your distribution's python3-venv package and run this again."; exit 1; }
fi
.venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt

if [ "$(uname -m)" = x86_64 ]; then
  .venv/bin/python tools/install_emulators.py || echo "Some emulators could not be installed; run ./setup.sh again later."
fi

missing=""
[ -x /usr/games/dolphin-emu ] || [ -x /usr/bin/dolphin-emu ] || missing="$missing dolphin-emu"
[ -x /usr/games/mupen64plus ] || [ -x /usr/bin/mupen64plus ] || missing="$missing mupen64plus-ui-console"
if [ -n "$missing" ]; then
  echo "Optional, from your distribution:$missing (on Ubuntu: sudo apt install$missing)."
  echo "Without them, GameCube and Wii games can't start, and Nintendo 64 games use the built-in player."
fi
echo "Setup complete. Put your game dumps in the roms folder and run ./RetroPocket.sh"
