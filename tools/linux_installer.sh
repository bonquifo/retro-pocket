#!/bin/sh
# Retro Pocket installer for Linux. The program follows this script in the same file.
#   chmod +x Retro-Pocket-Linux.run && ./Retro-Pocket-Linux.run [folder]
# Installs into ~/Applications/retro-pocket (or the folder given), sets it up and adds it to the
# applications menu. Running it again updates it and keeps your games.
set -eu
target=${1:-$HOME/Applications/retro-pocket}
case $target in /*) ;; *) target=$PWD/$target ;; esac
if [ -e "$target" ] && [ ! -f "$target/build-info.json" ] && [ -n "$(ls -A "$target")" ]; then
  echo "$target holds something else: give another folder, as in ./Retro-Pocket-Linux.run ~/Games/retro-pocket"
  exit 1
fi
mkdir -p "$(dirname "$target")"
scratch=$(mktemp -d "$(dirname "$target")/.retro-pocket-install.XXXXXX")
trap 'rm -rf "$scratch"' EXIT
start=$(awk '/^__ARCHIVE__$/ { print NR + 1; exit }' "$0")
echo "Installing into $target ..."
tail -n +"$start" "$0" | tar -xz -C "$scratch"
new=$scratch/retro-pocket
if [ -d "$target" ]; then
  for item in roms .venv emulators; do
    if [ -e "$target/$item" ]; then rm -rf "${new:?}/$item"; mv "$target/$item" "$new/$item"; fi
  done
  rm -rf "$target"
fi
mv "$new" "$target"
"$target/setup.sh"
menu=${XDG_DATA_HOME:-$HOME/.local/share}/applications
mkdir -p "$menu"
cat > "$menu/retro-pocket.desktop" <<ENTRY
[Desktop Entry]
Type=Application
Name=Retro Pocket
Comment=Play your own game dumps
Exec="$target/RetroPocket.sh"
Icon=$target/frontend/ui/catalog/img/retro-pocket.png
Categories=Game;
Terminal=false
ENTRY
echo
echo "Installed. Put your game dumps in $target/roms, then open Retro Pocket from the applications menu."
exit 0
__ARCHIVE__
