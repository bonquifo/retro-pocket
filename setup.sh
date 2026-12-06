#!/bin/sh
# Retro Pocket for Linux: create the Python environment, install pygame-ce,
# pywebview and the emulators that work on any distribution (libretro cores,
# melonDS, Azahar and Cemu, into emulators/). Dolphin, Mupen64Plus and DeSmuME
# come from your distribution's packages (see README.md), and so does the
# library window's web view; this says which are missing.
# Run it again at any time to repair or update.
set -eu
cd "$(dirname "$0")"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  echo "Python 3.11 or newer is needed as python3."
  exit 1
fi
# The environment also sees the system's packages: the library window shows its page with the
# distribution's WebKitGTK, through its python3-gi.
if [ ! -x .venv/bin/python ]; then
  echo "Creating the Python environment..."
  python3 -m venv --system-site-packages .venv ||
    { echo "Install your distribution's python3-venv package and run this again."; exit 1; }
elif grep -qs '^include-system-site-packages = false' .venv/pyvenv.cfg; then
  sed -i 's/^include-system-site-packages = false/include-system-site-packages = true/' .venv/pyvenv.cfg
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
if ! .venv/bin/python -c '
import gi
gi.require_version("Gtk", "3.0")
try:
    gi.require_version("WebKit2", "4.1")
except ValueError:
    gi.require_version("WebKit2", "4.0")
from gi.repository import WebKit2
' 2>/dev/null; then
  echo "Optional, from your distribution: python3-gi gir1.2-webkit2-4.1 (on Ubuntu: sudo apt install python3-gi gir1.2-webkit2-4.1)."
  echo "Without them, Retro Pocket opens its classic library window."
fi
echo "Setup complete. Put your game dumps in the roms folder and run ./RetroPocket.sh"
