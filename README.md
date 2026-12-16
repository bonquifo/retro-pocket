# Retro Pocket

[![Build and verify](https://github.com/bonquifo/retro-pocket/actions/workflows/build.yml/badge.svg)](https://github.com/bonquifo/retro-pocket/actions/workflows/build.yml)

A game library and player for Pokémon, Mario, Kirby, Smash Bros. and Zelda games, for Linux, Windows and macOS (Apple Silicon and Intel), with online play between all of them (see Online play).

**Website, with downloads and setup instructions:** <https://bonquifo.github.io/retro-pocket/>

## Downloads

Download the latest version from the [Releases page](https://github.com/bonquifo/retro-pocket/releases/latest). Once installed, it updates itself (see Updates). Every push to `main` also builds and checks all four versions on GitHub Actions; those builds are under **Artifacts** on each run of the [Actions page](https://github.com/bonquifo/retro-pocket/actions/workflows/build.yml) for two weeks.

| Version | Installer | To start |
| --- | --- | --- |
| Windows (64-bit) | `Retro-Pocket-Windows-Setup.exe` | Run it, then open **Retro Pocket** from the Start menu. Everything is included: Python and the emulators. **Retro Pocket games folder** in the Start menu is where dumps go |
| macOS, Apple Silicon | `Retro-Pocket-macOS-Apple-Silicon.dmg` | Open it and drag the app to Applications; see Run on macOS |
| macOS, Intel | `Retro-Pocket-macOS-Intel.dmg` | As for Apple Silicon |
| Linux (x86_64) | `Retro-Pocket-Linux.run` | `chmod +x Retro-Pocket-Linux.run && ./Retro-Pocket-Linux.run` installs into `~/Applications/retro-pocket` and adds it to the applications menu; see Run on Ubuntu for the packages it needs |

Releases also carry `Retro-Pocket-Windows.zip`, the two macOS `.zip` files and `Retro-Pocket-Linux.tar.gz`: the same programs without an installer, which installed copies update from. `tools/build_installers.py` makes an installer from one of them.

No version includes or downloads games. To build them yourself, run `tools/build_windows.py`, `tools/build_linux.py` or `tools/build_macos.py` (each runs on any OS and writes to `dist/`; the Linux one builds its network helper on Linux, or leaves it out with `--without-network-helper`). `tools/verify_build.py` then checks a build from the inside with its own Python, as CI does: the mGBA core emulating a test cartridge, each emulator found and built for the right CPU, box art over HTTPS, and on macOS and Windows the emulators starting.

### The library

Retro Pocket opens on its library, built into its own window: the screens in `frontend/ui/catalog`, drawn by the web view your system already has (Microsoft Edge WebView2 on Windows, WebKit on macOS and WebKitGTK on Linux). No browser opens and nothing is served: the window loads the library from Retro Pocket's own files and talks to Retro Pocket directly. It lists **your collection**, the games found in your ROM folder (see Playing), grouped by system. Those are the only games it shows:

- **Browse:** the system tabs filter the list, and **Sort** orders it by console, title, year, recently played or franchise. Click a cover to open the game's page.
- **Search:** **Search games** or `/` finds games by title, system, year or series.
- **A game's page:** its details, your time played and its save slots, with **Play** (P), **Play online** (O) and **Favorite** (F). The arrow keys move to the next or previous game.
- **While a game runs:** the library shows it, and its **Menu** (Esc) saves, loads or resets the game (for games in Retro Pocket's own window; see Saves) and quits it. If a game doesn't close, **Force close** ends it.
- **Patch Notes/Change log** shows what changed in each release, read from GitHub. The light and dark button switches the theme; until you pick one, the library follows your computer's setting.

Where there is no web view, or with `--classic` (or `RETRO_POCKET_CLASSIC=1`), Retro Pocket opens its classic library window instead. `app.py --check-ui` opens the library in a hidden window and checks that it starts with its fonts and a cover picture and without errors, as CI does for every build.

### The classic window

The classic window starts with a short launch screen while it finds your games. Its logo, a handheld in a pocket, is also the window icon and the Mac apps' icon (`logo.py` holds the pixel art; `tools/app_icon.py` makes the `.icns`). Press any key or click to skip it, or start with `--no-launch-screen` to go straight to the library.

It lists **your games**: everything found in your ROM folder, shown as a grid of covers grouped by system (NES, Super NES, Game Boy, Game Boy Color, Game Boy Advance, Pokémon mini, DS, 3DS, Nintendo 64, GameCube, Wii, Wii U, Switch).

- **Browse:** arrow keys move around the grid; the mouse wheel scrolls; click a cover to select it. Enter (or **Play**) starts the selected game in a separate window.
- **Series:** the **Pokémon**, **Mario**, **Kirby**, **Smash Bros.** and **Zelda** tabs (with how many games each shows) split the collection; click one or press Tab (Shift+Tab goes back). A catalogue entry's optional `series` field picks its tab; entries without one are Pokémon.
- **Search:** click the search field or press `/` to search the current tab by title, platform or release year (a year needs at least three digits, such as `199` or `2013`). Enter or a click elsewhere finishes typing and keeps the filter; the field shows how many games match. Esc or the × button clears it. A search stays active when you switch tabs or views.

### Covers

Covers are the games' real box art from [libretro-thumbnails](https://github.com/libretro-thumbnails) (RetroArch's box art collection), and from [GameTDB](https://www.gametdb.com/) for Switch games, which libretro-thumbnails has no collection for. `covers-index.json` lists, for every release that has a box, the exact file (at a pinned commit, for libretro-thumbnails) with its size and SHA-256. Retro Pocket downloads that file the first time the cover is shown (your own games first), keeps it only if it matches, and caches it in `covers/downloaded/` in the data directory. Start with `--no-cover-downloads` to fetch no box art. Apart from box art, the downloadable builds only contact GitHub: to look for updates (see Updates) and, on the Patch Notes page, to read the releases' notes.

Releases without a box (download-only eShop and Virtual Console titles, Switch, mobile and arcade games) and covers that haven't downloaded yet show a plain card with the system and title.

To use your own picture instead (PNG or JPEG, up to 16 MB), save it either:

- as `covers/<game id>.png` (or `.jpg`) in the data directory. Game IDs are the `id` fields in the `catalog*.json` files; or
- next to the ROM, with the same name: `roms/Pokemon/Pokemon - Red Version (USA, Europe) (SGB Enhanced).png`.

Your pictures win over downloaded art; restart Retro Pocket to pick up new ones. `tools/build_cover_index.py` regenerates the index (see `SOURCES-COVERS.md`).

## Run on Windows

The simplest way is the `Retro-Pocket-Windows.zip` download (see Downloads): nothing to install. To run from this folder instead:

1. Install Python 3.11 or newer from <https://www.python.org/downloads/windows/> (3.12 recommended).
2. Double-click **`setup.cmd`**. It creates `.venv`, installs pygame-ce, and downloads the emulators into `emulators\`:

   | Systems | Emulator |
   | --- | --- |
   | Game Boy, Game Boy Color, Game Boy Advance | mGBA libretro core, played in Retro Pocket's own window (Gambatte and gpSP for link cable play) |
   | NES, Super NES | Mesen and Snes9x libretro cores, in Retro Pocket's own window |
   | Nintendo DS | melonDS 1.1, Retro Pocket's build (see "Our builds of the emulators"; DeSmuME 0.9.13 when melonDS is missing) |
   | Nintendo 64 | Mupen64Plus 2.6.0; online, the ParaLLEl N64 libretro core in Retro Pocket's own window |
   | Nintendo 3DS | Azahar 2127.0.1, Retro Pocket's build |
   | GameCube, Wii | Dolphin 2609b, Retro Pocket's build |
   | Wii U | Cemu 2.6 |

   Each archive is an official release or Retro Pocket's own build of one (see "Our builds of the emulators"), checked against a pinned size and SHA-256 before it is unpacked. The libretro cores have no pinned releases: they come from the libretro buildbot's current Windows builds, are checked to be 64-bit Windows DLLs, and their SHA-256 is printed. Nothing else is downloaded: no ROMs, BIOS or firmware files, or console keys. Run `setup.cmd` again to repair the installation; `setup.cmd --force` downloads everything again, and `setup.cmd --mgba-core C:\path\mgba_libretro.dll` uses a core you already have.
3. Put your dumps in `roms\` (see Playing) and start **`RetroPocket.cmd`**. It opens the library without a console window. To see diagnostics, run `.venv\Scripts\python app.py` from a terminal instead. The same options work with both, for example `RetroPocket.cmd --no-launch-screen`.

Library data, saves and logs are stored in `%LOCALAPPDATA%\RetroPocket`; `--data-dir` overrides the location (choose one outside `%TEMP%`: Windows DeSmuME ignores its settings folder when it runs from there). When started from `RetroPocket.cmd`, the library's own messages go to `logs\retro-pocket.log` there.

Besides `emulators\`, each emulator is found in its usual folder under Program Files. Otherwise, set `RETRO_POCKET_CORE` (the mGBA `.dll`), `RETRO_POCKET_MELONDS`, `RETRO_POCKET_DESMUME`, `RETRO_POCKET_MUPEN64PLUS`, `RETRO_POCKET_AZAHAR`, `RETRO_POCKET_DOLPHIN`, `RETRO_POCKET_CEMU`, `RETRO_POCKET_SWITCH` or `RETRO_POCKET_POKEMINI` to the absolute path of a trusted `.exe`. PATH is never searched.

Switch and Pokémon mini emulators are not installed by `setup.cmd`. For Switch games, install Ryujinx (or Eden, Citron or Sudachi) yourself, with the keys and firmware from your own console; Retro Pocket finds it in `emulators\`, Program Files or Ryujinx's usual folder, and says what is missing before it starts a game. For Pokémon mini, put PokeMini's Windows build in `emulators\pokemini\PokeMini.exe`.

Some things work differently on Windows:

- **A copy of the emulator for each game.** melonDS, DeSmuME, Azahar and Cemu keep their settings next to their program, and they have no option to keep them elsewhere. Each DS, 3DS and Wii U game therefore runs its own copy of the emulator, placed in its save folder and made of hard links, so it takes no disk space. A real copy is made only when the data folder is on a different drive from `emulators\`. That is what keeps each game's settings and saves separate. After you update an emulator, each game's copy is refreshed the next time it starts.
- **Display scaling.** Retro Pocket's windows draw at the display's full resolution under Windows display scaling (125%, 150% and so on). To have Windows stretch them instead, set `SDL_WINDOWS_DPI_AWARENESS=unaware`.
- **Force close** ends the game's whole process tree: the worker, Retro Pocket's GB/GBA player, and the emulator.

## Run on macOS

Retro Pocket for macOS comes as two apps:

| App | For | Needs |
| --- | --- | --- |
| **Retro Pocket (Apple Silicon)** | Macs with an M-series chip | macOS 11 or later |
| **Retro Pocket (Intel)** | Intel Macs (also runs on Apple Silicon under Rosetta) | macOS 10.15 or later |

Each app is self-contained: Python, pygame-ce and the emulators for that kind of Mac are inside it. Nothing needs to be installed first.

| Systems | Emulator in the app |
| --- | --- |
| Game Boy, Game Boy Color, Game Boy Advance | mGBA libretro core, built for that Mac, played in Retro Pocket's own window (Gambatte and gpSP for link cable play) |
| NES, Super NES | Mesen and Snes9x libretro cores, built for that Mac, in Retro Pocket's own window |
| Nintendo DS | melonDS 1.1, Retro Pocket's build (universal) |
| Nintendo 64 | ares v148 (universal; macOS 11 or later); online, the ParaLLEl N64 libretro core in Retro Pocket's own window |
| Nintendo 3DS | Azahar 2127.0.1, Retro Pocket's build for that Mac (macOS 13.4 or later) |
| GameCube, Wii | Dolphin 2609b, Retro Pocket's build (universal) |
| Wii U | Cemu 2.6 (Intel; Apple Silicon Macs run it with Rosetta) |

1. Build the apps on any computer with this folder and Python 3.11 or newer: `python tools/build_macos.py` (on Windows, `.venv\Scripts\python tools\build_macos.py`). This writes `dist/Retro-Pocket-macOS-Apple-Silicon.zip` and `dist/Retro-Pocket-macOS-Intel.zip` and checks every program inside them. The archives are pinned by size and SHA-256 like the Windows ones; the libretro cores are the buildbot's current builds, except ParaLLEl N64 in the Intel app (below). `--arch arm64` or `--arch x86_64` builds just one. The Intel app builds only on a Mac with Xcode's command line tools (`xcode-select --install`).
2. Copy the zip to the Mac, double-click it, and move the app to Applications.
3. The apps aren't signed with an Apple developer ID, so macOS blocks the first start. Open the app once, then go to System Settings → Privacy & Security and choose **Open Anyway** (on macOS 14 and earlier, Control-click the app and choose Open). After that it starts normally. The app then lifts macOS's download quarantine from the emulators inside it, so they don't each ask too.
4. Put your dumps in **`~/Retro Pocket/roms`** (in your home folder; the app creates it). Library data, saves and logs are in `~/Library/Application Support/RetroPocket`, and the library's messages go to `logs/retro-pocket.log` there.

To run from this folder instead (for development), double-click **`setup.command`**. It downloads a pinned Python for this Mac into `.python`, creates `.venv`, installs pygame-ce and puts the emulators in `emulators/`. On an Intel Mac it also builds ParaLLEl N64 (below), which needs Xcode's command line tools; without them it installs the buildbot's build and says so. Then double-click **`RetroPocket.command`**, which runs the library from Terminal with its messages shown; dumps go in `roms/` as on the other systems. As on Windows, `RETRO_POCKET_CORE`, `RETRO_POCKET_MELONDS`, `RETRO_POCKET_ARES`, `RETRO_POCKET_AZAHAR`, `RETRO_POCKET_DOLPHIN`, `RETRO_POCKET_CEMU`, `RETRO_POCKET_SWITCH` and `RETRO_POCKET_POKEMINI` can name an emulator elsewhere (an `.app` or the program inside it). Without them, `emulators/` and `/Applications` are searched.

**ParaLLEl N64 for Intel Macs** is built from its source, not taken from the buildbot: the buildbot's Intel Mac build plays N64 games a little differently from every other computer's (its compiler's fast floating-point maths), so online games drifted apart. `tools/install_emulators.py` downloads [libretro/parallel-n64](https://github.com/libretro/parallel-n64) at a pinned commit (`PARALLEL_N64_COMMIT`, checked by size and SHA-256) and the nasm assembler's release source, and builds them with exact floating-point maths (`PARALLEL_N64_MAKE`); on Apple Silicon it builds for Intel all the same. It takes about a minute, and the result is kept in `build/cache/built`. ParaLLEl N64 is GPL-2.0: that commit is its source.

Switch and Pokémon mini emulators are not included. A Switch emulator you installed yourself (Ryujinx, Eden, Citron or Sudachi, with your own console's keys and firmware) is found in `/Applications`. PokeMini has no macOS release; a build of your own is found in `emulators/pokemini/` or Homebrew's `bin` folder.

Some things work differently on macOS:

- **Nintendo 64 runs in ares** when you play alone: Mupen64Plus has no macOS build that works without Homebrew. The keys are the same as on the other systems, Esc quits as with Mupen64Plus, and each game has its own ares settings (`saves/<game>/ares/settings.bml`). ares doesn't set up a gamepad automatically: assign one under Settings → Input, and it is kept for that game. Its saves are ares's own files next to the game.
- **Nintendo 3DS**: as on Windows, each game runs its own copy of Azahar (`saves/<game>/azahar/<game>/Azahar.app`, made of hard links), and its Azahar data is in `saves/<game>/azahar/<game>/user/` beside it. Azahar for macOS looks for that folder beside its app, and without one keeps every game's data in `~/Library/Application Support/Azahar`, where it went with earlier versions of Retro Pocket. The first time a game starts with its own copy, Retro Pocket copies the saves from there (the `sdmc`, `nand` and `sysdata` folders) into the game's folder and leaves the originals alone. Retro Pocket's build of Azahar starts the game straight away. The official Azahar for macOS (one set with `RETRO_POCKET_AZAHAR`) shows a warning each time Retro Pocket starts it ("being run directly rather than via the Azahar.app bundle"): click OK and the game starts.
- **Full screen** uses macOS's own full screen: Control-Command-F or the full-screen button (F11 shows the desktop on a Mac).
- **Leaving a game**: Esc in the games in Retro Pocket's own window and in N64 games; Command-Q in melonDS, Azahar, Dolphin and Cemu (Azahar asks to confirm).

## Run on Ubuntu

Open a terminal inside a graphical desktop session:

```sh
sudo apt install python3-venv python3-gi gir1.2-webkit2-4.1 libopengl0
cd /home/bonquifo/projects/retro-pocket
./setup.sh          # creates .venv with pygame-ce and pywebview, downloads emulators, names any missing packages
./RetroPocket.sh    # or: .venv/bin/python app.py
```

The library window uses the distribution's WebKitGTK through `python3-gi` (the `.venv` also sees the system's packages for that); without them, the classic window opens. `setup.sh` puts the emulators that run on any distribution into `emulators/`, pinned and checked as on Windows: the libretro cores (mGBA, Gambatte, gpSP, Mesen, Snes9x, ParaLLEl N64), Retro Pocket's builds of melonDS 1.1 and Azahar 2127.0.1 (AppImages), and Cemu 2.6's official AppImage. Azahar needs `libopengl0`. The AppImages start faster with FUSE 2 installed (`libfuse2t64` on Ubuntu 24.04, `libfuse2` before); without it they unpack themselves to a temporary folder each time. Library data and per-game cartridge saves are stored under your XDG data directory by default; `--data-dir` overrides the location. `--core /path/to/mgba_libretro.so` uses a trusted mGBA core of your own.

For GameCube and Wii, and to play Nintendo 64 games alone in Mupen64Plus (without it they use Retro Pocket's own window), install the distribution's packages:

```sh
sudo apt install mupen64plus-ui-console mupen64plus-video-glide64mk2 dolphin-emu
```

Retro Pocket also finds `azahar` in `/usr/bin`, `/usr/games`, `/usr/local/bin` or `~/.local/bin`, or you can set `RETRO_POCKET_AZAHAR` (likewise `RETRO_POCKET_MELONDS`, `RETRO_POCKET_CEMU`, `RETRO_POCKET_DESMUME`, `RETRO_POCKET_SWITCH`) to the absolute path of a trusted executable. DeSmuME (`desmume`) is used for DS games only when melonDS is missing. Switch games need an emulator you installed yourself (Ryujinx, Eden, Citron or Sudachi as `~/Applications/<Name>.AppImage`) with your own console's keys and firmware. Retro Pocket never downloads firmware or keys.

For Pokémon mini, install the native SDL2 build of [PokeMini](https://github.com/gameblabla/pokemini/tree/6ce9b614bd99c69311f12fa831fc2ad380b4a19f). With `build-essential`, `libsdl2-dev`, and `zlib1g-dev` installed, build from that checkout with `make -C platform/sdl2`, then set `RETRO_POCKET_POKEMINI` to the absolute path to `platform/sdl2/PokeMini` before launching Retro Pocket. The app does not install emulator binaries, system firmware or keys on your behalf.

## Playing

Put your own dumps (`.nes`, `.sfc` or `.smc`, `.gb`, `.gbc`, `.gba`, `.nds`, `.z64`, `.min`, GameCube and Wii `.iso` or `.rvz`, decrypted Nintendo 3DS `.3ds` or `.cci`, Wii U `.wua`, Switch `.nsp` or `.xci`) anywhere under the `roms/` folder next to `app.py`. Subfolders such as `roms/Pokemon/` are fine. To use another folder, pass `--roms-dir /path/to/roms` or set `RETRO_POCKET_ROMS`. When the app opens, it checks that folder in the background and matches each file to a game by its exact size and hash, so file names don't matter. Matched games show **Ready to play**. Select one and choose **Play**; nothing is copied into the data directory.

The first check reads every candidate file once, which takes a few minutes for large 3DS images. The results are cached in `rom-index.json` in the data directory, and later starts only re-read files that have changed. Every launch still re-checks the game's bytes before the emulator starts.

The ROM folder is the only way to add a game; to play a dump stored somewhere else, copy or link it into that folder. The app does not unpack ZIPs. At launch, the game file is checked by reading it once, 1 MB at a time, and the emulator gets a hard link to the checked file rather than a copy. Neither step loads the game into Retro Pocket's memory or uses extra disk space. Linking falls back to a copy only if your data directory is on a different filesystem (on Windows, a different drive) from the ROM. Large 3DS images take a few seconds to check. Retro Pocket never downloads ROMs: nothing is included, searched for online, or fetched. It downloads only box art (see Covers) and its own updates (see Updates).

## Controls

NES, Super NES, Game Boy, Game Boy Color, Game Boy Advance, Nintendo DS, Nintendo 3DS, Nintendo 64 and Wii U games all use the same keys, so no game needs a controller:

| Button | Key | Notes |
| --- | --- | --- |
| D-pad | Arrow keys | On 3DS, N64 and Wii U the arrows drive the (left) analog stick (the 3DS circle pad, which every 3DS Pokémon game walks with; Sun and Moon ignore the D-pad). Their D-pad is on T / F / G / H |
| A / B | X / Z | |
| X / Y (SNES, DS, 3DS, Wii U) | S / A | |
| Z trigger (N64) | A | The N64 has no Y button, so Z takes its key: hold it with the left hand while pressing A or B |
| L / R (GBA, SNES, DS, 3DS, N64, Wii U) | Q / W | |
| ZL / ZR (3DS, Wii U) | 1 / 2 | 3DS C-stick, N64 C buttons and the Wii U right stick: I / J / K / L |
| Start / Select | Enter / Right Shift | Azahar can't tell the Shift keys apart, so either Shift works as Select on 3DS. The N64 has no Select. On the Wii U they are + and − |
| Touchscreen (DS, 3DS, Wii U GamePad) | Mouse on the lower screen | Wii U: on the GamePad screen, which Ctrl+Tab shows in Cemu's window |
| Leave the game | Esc | Esc leaves games in Retro Pocket's own window and N64 games in Mupen64Plus or ares. Other emulators: close the emulator's window (Azahar asks to confirm) |

Retro Pocket's own window (NES, Super NES, Game Boy, Game Boy Advance, and N64 online) also has clickable on-screen buttons for each console, and the middle and right mouse buttons press A and B. There, the N64 stick moves part-way while D is held, so Mario can walk as well as run. The help line under the game lists its keys.

- **Nintendo DS** runs in melonDS on every system. melonDS has no keyboard layout of its own, so Retro Pocket gives it the keys above. Each game runs its own linked copy of melonDS with its settings in `saves/<game>/melonds/portable/`, so changes under Config → Input apply to that game; View → Screen size changes the window size. On Windows and Linux, DeSmuME is used only when melonDS is missing (DeSmuME's own default keys are the layout above on Windows; on Linux a small input shim, `ds_input_shim.c`, fixes Ubuntu `desmume-cli`'s scrambled keyboard table and is compiled once with `/usr/bin/cc`).
- **Nintendo 3DS:** the first time a game launches, Retro Pocket writes these keys into that game's Azahar profile. Changes you make later in Azahar under Emulation → Configure → Controls are kept. Each 3DS game keeps its own Azahar profile (settings, save data and extra data) under `saves/<game>/azahar/` in the data directory; on Windows the profile's data is in `saves\<game>\azahar\<game>\user\`. Only decrypted `.3ds` dumps whose exact bytes are listed in `catalog-azahar.json` are accepted; encrypted dumps and `.cia` packages are not supported.
- **Nintendo 64:** Retro Pocket passes these keys to Mupen64Plus every time a game starts. The console build has no controls screen, so there are no in-emulator changes to keep. It also turns off Mupen's Fast Forward (F) and Gameshark (G) hotkeys, which would otherwise fire with the D-pad. When a gamepad is connected (on Windows, any controller the Windows joystick API sees; on Linux, a `/dev/input/by-id/*-event-joystick` device), player 1 uses Mupen's automatic gamepad setup instead. In Mupen64Plus a keyboard can't tilt the stick part-way, so Mario always runs rather than walks (online, in Retro Pocket's own window, D makes him walk).
- **GameCube and Wii:** Dolphin's own keyboard layout for the GameCube pad. Wii games get a Wii Remote held upright and pointed with the mouse: X / Z are A / B (mouse buttons press them too, and one shakes the remote), 1 / 2 are 1 / 2, Q / E are − / +, Enter is Home and the arrows are its D-pad. Super Smash Bros. Brawl plays with the GameCube pad instead. Changes under Controllers in Dolphin are kept for that game.
- **Wii U:** each game's own Cemu has the GamePad on the keyboard as in the table above (`saves/<game>/cemu/portable/controllerProfiles/controller0.xml`), and Cemu's first-run wizard is skipped. Wii U games must be `.wua` archives (game and update in one file), which need no console keys.
- **Switch:** the emulator you installed keeps its own controls.
- **Other systems:** PokeMini keeps its own controller mappings and maps A to X. Game-specific motion, microphone, Transfer Pak and GameCube–GBA link features are not verified.

## Window size and audio

The catalogue and Retro Pocket's own game window can be moved, resized and made full screen, with or without a desktop window manager (on a bare X server or over VNC, too):

- **Move:** drag the top bar (the header around the title, or the game's title bar).
- **Resize:** drag any edge, or the grip in the bottom-right corner. Your desktop's own window borders and maximize button work as well.
- **Full screen:** F11, the full-screen button (top right) or a double-click on the top bar. The same again returns to the previous size and position.

The catalogue scales its layout to fit, and the handheld player fits the game image without stretching it. Mouse buttons stay aligned with the displayed controls. The player continues without sound when it can't initialize an audio device.

External emulators (melonDS, Azahar, Dolphin, Cemu, Mupen64Plus, ares) manage their own windows and audio. Ubuntu's `desmume-cli` uses a fixed window size chosen at launch. Native PokeMini allows resizing but can stretch the game in a non-proportional window.

## Saves

Use the game's own save menu. Every save is kept per game under `saves/<game>/` in the data directory, so it doesn't depend on where the ROM came from (the ROM folder or a copy kept in the data directory):

- **NES, Super NES, Game Boy, Game Boy Color, Game Boy Advance:** `cartridge.sav`, including the clock for Gold, Silver, Crystal, Ruby, Sapphire and Emerald. The player writes it every 10 seconds, when you leave the game, and when the system asks it to quit (logout or shutdown). The link cable cores (Gambatte, gpSP) read and write the same file, clock included.
- **Nintendo DS:** `<game>.sav`, written by melonDS as soon as the game saves. A game first played in DeSmuME (`desmume/<game>.dsv`) keeps its progress: melonDS starts from that save the first time.
- **Nintendo 3DS:** inside the game's Azahar profile. Azahar writes it as soon as the game saves.
- **Nintendo 64:** Mupen64Plus's own save file (for Super Mario 64, an `.eep` EEPROM file) beside `mupen64plus.cfg`; ares's own files on macOS. Online games keep every kind of N64 save in `cartridge.sav`; on Windows and Linux, a newer Mupen64Plus save is carried into it before an online game and its progress back into the Mupen64Plus files afterwards.
- **GameCube, Wii, Wii U:** inside the game's own Dolphin or Cemu folder (`saves/<game>/`).

**Save states:** games in Retro Pocket's own window (NES, Super NES, Game Boy, Game Boy Color, Game Boy Advance, and Nintendo 64 when it plays there) have four save state slots, in `saves/<game>/states/`. Save, load and reset from the library's **Menu** while the game runs, or start a game from a slot on its page. A state loads only in the emulator core that made it, and online games take no save states (every player has to stay at the same point). The other emulators' own snapshot features keep their states in their own folders.

### Moving saves between Linux, Windows and macOS

Copy save files between `~/.local/share/retro-pocket/saves/` on Linux, `%LOCALAPPDATA%\RetroPocket\saves\` on Windows and `~/Library/Application Support/RetroPocket/saves/` on macOS, with the game closed. Most use the same emulators, and the same formats, everywhere; N64 saves on macOS come from ares instead.

- NES, Super NES, Game Boy, Game Boy Color, Game Boy Advance: `<game>/cartridge.sav`.
- Nintendo DS: `<game>/<game>.sav`.
- Nintendo 64: the `.eep` (or `.sra`, `.fla`, `.mpk`) file in `<game>/` (Windows and Linux), and `cartridge.sav` for online games.
- Nintendo 3DS: the Azahar data folders. Linux keeps them in `<game>/azahar/<game>/data/azahar-emu/`, Windows and macOS in `<game>/azahar/<game>/user/`. Copy the `sdmc` and `nand` folders between them.

Emulators run in separate processes, so an emulator crash does not close the library. Close an emulator normally to let it finish saving; closing the library does not force the game to quit. If an emulator freezes, use **Force close** and confirm the warning about unsaved progress. If a game fails to launch or crashes, use **Copy log path** to locate the diagnostic log. Saves and launch logs are kept separately under `saves/` and `logs/` inside the app's data directory.

## Online play

Games with a multiplayer mode show **Play online** under **Play** (or press O with the game selected). Windows, Linux and both Mac versions play together. Every player needs Retro Pocket and their own dump of a game that can join (see the table).

1. Each player selects the game in their library, chooses **Play online** and types a name.
2. One player chooses **Host a room**. The first time on Windows (hosting or joining), Retro Pocket explains a one-time setup and Windows asks whether Retro Pocket may make changes to the computer: choose **Yes** (see "Reaching the host" below). The room then shows an invite code of 25 letters and digits in groups of five (**Copy** copies it) and whether friends outside the host's home can use it. The code holds the room's key, so share it only with your players: joining always takes it. On the same network, the room also appears in the others' list of rooms: click it, then type its invite code. From elsewhere, type the invite code and choose **Join**. Retro Pocket doesn't keep codes after it closes.
3. The room lists its players with their ping, and anything that stops one from playing, such as another release of the game. When everyone is in, the host chooses **Start game** and the game starts on every computer.
4. When a game ends, everyone is back in the room and the host can start another. **Leave room** (or **Close room** for the host) ends it.

| System | How | Players | Who can join |
| --- | --- | --- | --- |
| NES, Super NES, Nintendo 64 | Retro Pocket's own window runs the game on every computer in lockstep: each frame uses every player's buttons, sent a few frames ahead. Every five seconds the computers compare their games; one that drifted continues from the host's. N64 games use the ParaLLEl N64 core online on every system. In a room that mixes Apple Silicon Macs with other computers, it runs N64 games in a mode that plays the same on both kinds of processor and takes about twice the processor time | The game's own number (4 in Smash Bros. and the Stadium games) | The same release of the same game |
| Game Boy, Game Boy Color | A link cable between the two games (Gambatte) | 2 | Red, Blue and Yellow trade and battle with each other, and with Gold, Silver and Crystal (Time Capsule). Other games link with themselves |
| Game Boy Advance | A link cable (gpSP): the Cable Club | 2 | Ruby, Sapphire, Emerald, FireRed and LeafGreen |
| Nintendo DS | melonDS local wireless. With three or more players, the host starts the wireless play in the game and everyone joins it | The game's own number (4 in Mario Party DS, up to 8 in Mario Kart DS's local races) | Diamond, Pearl, Platinum, HeartGold and SoulSilver; Black, White, Black 2 and White 2. Other games (Mario Kart DS, New Super Mario Bros., Kirby Super Star Ultra...) with themselves |
| Nintendo 3DS | An Azahar multiplayer room (local wireless) | 2 | X, Y, Omega Ruby and Alpha Sapphire; Sun, Moon and Ultra Moon |
| GameCube, Wii | Dolphin NetPlay | The game's own number | The same release of the same game |

Wii U, Switch and Pokémon mini games have no online play here.

### Nintendo WFC games

Mario Kart DS and Super Smash Bros. Brawl can also play their own internet modes, which went away when Nintendo closed Nintendo Wi-Fi Connection in 2014. In their rooms, **Room type** chooses **Nintendo WFC**, and the host's Retro Pocket stands in for Nintendo's servers: logging in, finding opponents and passing the race or battle between the players, all through the room. When the game opens, go online in it the usual way (Mario Kart DS: Nintendo WFC, then Regional or Worldwide; Brawl: Wi-Fi, then With Anyone), everyone picking the same. The players in the room find each other, and nobody outside the room is there. Matches with friends from the game's friend roster weren't tested.

| Game | Release | Players |
| --- | --- | --- |
| Mario Kart DS | USA, Australia | 4 |
| Super Smash Bros. Brawl | USA and Canada (Rev 2) | 4 |

Other releases of these games use their console's usual way (DS wireless or Dolphin NetPlay), and the room says which release Nintendo WFC needs. Retro Pocket points each game at the room with a cheat (melonDS) or a patch (Dolphin) used only for that launch: the next launch outside a WFC room plays the unchanged game. Only one player per computer can play a Nintendo WFC game, as the game's servers have to be on fixed ports there.

The Pokémon games keep the online play in the table above. Their Nintendo WFC services (the GTS, Wi-Fi Club and so on) aren't served here. Super Smash Bros. for Wii U can't play online again: its Nintendo Network service needs a real console's keys and a Nintendo account, which Retro Pocket doesn't use.

- **Saves:** in lockstep games only the host's game saves (the guests play the host's game, so their own saves are left alone). Link cable, DS and 3DS players each save their own game, as after a real trade.
- **DS, 3DS, GameCube and Wii:** these emulators connect by themselves, and their traffic travels through the room, so guests always connect to their own computer (127.0.0.1) and nothing but the host's room port has to be reachable. Retro Pocket fills in their network settings. Nobody clicks anything in the emulator: Retro Pocket's builds of melonDS, Azahar and Dolphin host or join the room by themselves (see "Our builds of the emulators"). On Linux, GameCube and Wii games use the distribution's Dolphin, and with an emulator of your own the same goes: the room then shows each player what to click when the emulator opens (for example in Dolphin: Tools → Start NetPlay, then Host, or Connect with the address already filled in). With a melonDS of your own instead, a DS guest still types nothing: while the game runs, the guest's Retro Pocket announces the host's game to the guest's own melonDS (on 127.0.0.1, the way a melonDS host announces itself on a network), so Multiplayer → Join LAN game lists "*host*'s game" and Connect reaches it through the room.
- **Reaching the host:** the room uses TCP port 47630 (or one of the next nine) on the host's computer. Retro Pocket asks the host's router to open it to the internet, with UPnP or else NAT-PMP, keeps it open while the room is, and closes it after; on a computer with several network adapters (WSL, a VPN, a second adapter) it asks on the one the internet goes through. The room says in plain words whether friends anywhere can join. If the router won't, only players on the host's own network can join: someone else hosts instead, or the host turns on UPnP in their router's settings. If the internet provider shares one address between homes, or the router sits behind another one, the room says the connection doesn't let others in, without mentioning UPnP (it wouldn't help). Someone in the host's own home can use the same code: when the router doesn't lead them back in from its internet address, Retro Pocket finds the room on the home network.
- **Windows setup:** the first time someone hosts or joins on Windows, Retro Pocket adds Windows Firewall rules, with one question from Windows (Retro Pocket explains it first). Friends can then reach the room's ports whatever Windows calls the network (it calls new ones Public), and Windows doesn't stop to ask about Retro Pocket or its emulators. melonDS and Azahar run from a copy in each game's save folder, which Windows treats as a program of its own, so the setup names the copy of every DS and 3DS game in the library that plays online; for a game added later, Windows may ask once the first time it plays online (either answer works: the room reaches the emulator on the computer itself). Any block Windows made for Retro Pocket before (when someone chose Cancel on its question) is removed, as it would stop friends joining. If the setup is turned down, the room says friends may not be able to join and offers **Set up** again. On a Mac with its firewall on, macOS may ask whether Retro Pocket may accept incoming connections: choose Allow. A Mac also asks once whether Retro Pocket may find devices on your network: choose Allow. Joining a room on the same network needs it, and so does letting friends from outside your home into a room the Mac hosts (it asks the router to let them in). Retro Pocket keeps trying for half a minute while the question is up; if it was turned down, it says where to turn it on (System Settings → Privacy & Security → Local Network).
- **When joining doesn't work:** the guest is told why in plain words: the code was mistyped or cut short, the room has closed or can't be reached from outside the host's home, or the two computers run different versions of Retro Pocket (each offers to update when the library opens).
- **Speed:** lockstep games wait for every player's buttons before each frame. When a game starts, the room sets how far ahead they are sent from the slowest player's ping: on one network the buttons answer at once; over the internet they lag by a few frames, up to a sixth of a second. On a slower line the game itself slows down to keep everyone in step, and the game window says why: "Slow connection with Ana" between two players; with more, whose connection holds the game up ("Ana's connection is slow" for the others, "Your connection to the room is slow" for Ana). The host's Retro Pocket works that out, as every player's buttons reach it directly, and tells the others. A computer that can't run the game at full speed says so on its own screen, and the others read that its computer can't keep up rather than that its line is slow. Link cable play over the internet is slower than on one network (each byte makes a round trip through the room), so trades take longer.
- **Security:** a room lets in only Retro Pocket players who have its invite code. Each connection starts with CPace, a password-authenticated key exchange (X25519 and SHA-512, as in draft-irtf-cfrg-cpace), keyed with the room's key from the code. Everything after it is encrypted and checked with ChaCha20-Poly1305, the cipher TLS also uses, with keys derived by HKDF. The X25519, ChaCha20-Poly1305 and HKDF code comes from the widely used [cryptography](https://cryptography.io) package (OpenSSL), not Retro Pocket's own. Without the code, a computer can't join the room, read its traffic or change it unnoticed, and recording or faking a handshake doesn't help anyone work out the code. The key is only ever in the code: rooms listed on a local network don't give it out. Turn off **Visible on my network** to keep the room out of those lists. Games get the key from Retro Pocket directly, never on a command line where other programs could read it. Rooms and codes from earlier versions of Retro Pocket don't work with this one: every player needs this version.
- **The emulators' own network play:** Dolphin NetPlay (UDP 2626), melonDS (7064, and 7063 for its announcements) and Azahar (24872) listen on every network address, with no password, and have no setting to listen on the computer alone. In a room their players reach them through Retro Pocket, so Retro Pocket keeps other devices away from them by itself (the room speaks up only if that didn't work):
  - **Linux:** the emulator listens on the computer itself (127.0.0.1) only, through a small library loaded into it (`net_shim.so`, included in the Linux download; from source, Retro Pocket builds it with `cc`). Nothing else on the network can reach it.
  - **Windows:** the setup's rules block those UDP ports to other devices for every program (outside rooms too), block other devices from Retro Pocket's Dolphin and each game's melonDS and Azahar on any port, and stop melonDS announcing games to the network. To remove every Retro Pocket rule, run `Remove-NetFirewallRule -Group "Retro Pocket"` in PowerShell as administrator. Without the rules, Retro Pocket holds those ports on the computer's network addresses itself: that stops other devices connecting to the emulator the usual way, but not a determined one on the same network, whose broadcasts still reach it.
  - **macOS:** Retro Pocket holds those ports the same way once the emulator opens them, which, as on Windows without the rules, stops the usual way in but not a determined device on the same network.

  On a Mac, a guest's melonDS (which hears announcements on 7063) is kept the same way. Nintendo WFC servers listen only on the player's own computer. Like any online game, the games themselves read what the other players' games send. Play with people you know.
- **Leaving:** when a player leaves or their connection drops, the others play on and the game window says so ("Ana left" or "Ana lost the connection"): in lockstep games that player's side stands still, and a link cable is unplugged. The room stays open for the next game.
- **Getting back in:** a guest whose connection drops gets back into the room by itself as soon as the line is back, for up to three minutes, keeping their place. In NES, SNES and N64 games their game waits meanwhile ("Connection lost: trying to get back in…"); back, it continues from the host's game as it is then, and from the next frame nobody has played yet everyone sees that player's buttons again. A Game Boy link cable is plugged back in. A connection that goes quiet counts as lost after 10 seconds (the room checks every 2), so nobody waits longer than that for someone whose line is gone. A guest that can't get back in time plays on alone. When the host closes the room or ends the game, the game window says so and nobody tries to get back in. Games the emulators play among themselves (DS, 3DS, GameCube, Wii) can't take a player back in the middle: the player is back in the room, and the next game includes them.

### Our builds of the emulators

Retro Pocket installs its own builds of melonDS 1.1, Azahar 2127.0.1 and Dolphin 2609b, each made from the emulator's official source with one small change (in [`tools/patches/`](tools/patches/)). When Retro Pocket starts one for a room, the host's emulator opens the room's game by itself and each guest's joins it, with the player's name and the room's size already set:

- **melonDS** hosts or joins the room's wireless play. A guest's keeps trying for a minute while the host's is still starting.
- **Azahar** opens an unlisted multiplayer room on the host's computer, and each guest's joins it, trying again quietly while the host's is starting. Each player's name in it starts with their seat in the room ("P2 …"), as Azahar turns away a second player with the same name. On a Mac it also skips the warning Azahar shows when another program starts it, which would otherwise hold up every game until someone clicks OK.
- **Dolphin** starts NetPlay on the host's computer and each guest's connects to it; the game starts once everyone is in. Each player keeps their seat in the room as their Dolphin player number and controller, whoever connects first.

Started any other way, each works as its official release does. [`.github/workflows/melonds.yml`](.github/workflows/melonds.yml), [`azahar.yml`](.github/workflows/azahar.yml) and [`dolphin.yml`](.github/workflows/dolphin.yml) build them (melonDS and Azahar for Windows, macOS and Linux; Dolphin for Windows and macOS, as Linux uses the distribution's) and publish each as a prerelease of this repository ([melonds-1.1-rp1](https://github.com/bonquifo/retro-pocket/releases/tag/melonds-1.1-rp1), [azahar-2127.0.1-rp1](https://github.com/bonquifo/retro-pocket/releases/tag/azahar-2127.0.1-rp1), [dolphin-2609b-rp1](https://github.com/bonquifo/retro-pocket/releases/tag/dolphin-2609b-rp1)), which `tools/install_emulators.py` pins by size and SHA-256 like any other download. Each package holds the emulator's licence (melonDS: GPL 3.0 or later; Azahar and Dolphin: GPL 2.0 or later) and `RETRO-POCKET-BUILD.txt`, which says what it is and links its source. Retro Pocket knows its own builds by that file: with another emulator (one set with `RETRO_POCKET_MELONDS`, `RETRO_POCKET_AZAHAR` or `RETRO_POCKET_DOLPHIN`, or a distribution's on Linux), the room shows what to click instead.

Dolphin's version reads "2609b-dirty": the change is applied to 2609b's own source without a new commit, so it still plays online with Dolphin 2609b.

## Updates

The downloadable Windows, macOS and Linux versions keep themselves up to date. At most once a day, when the library opens, it asks GitHub for the latest release of this repository. If that is newer, a notice says **Update to v1.3.0 available!** at the bottom right. It goes away by itself after a few seconds, or with its ×. The library doesn't show it over a game: it goes when a game starts, and an update found while you play is offered when you're back. A button then stays until the update is installed, so you can start it later: **Update to v1.3.0 available!** next to the version number (in the classic window, **Update to 1.3.0** in the corner). One click on either does everything:

1. Retro Pocket downloads this version's file from the release. The file is accepted only if its size and SHA-256 match what GitHub publishes for it, and it is unpacked next to the installation and checked to be the expected version for the same system. The library shows the progress (the classic window, in its status line). If the download fails, the button tries again.
2. As soon as the update is ready, the library closes by itself, unless a game is running or online play is open; then it waits until they're closed. A small helper (PowerShell on Windows, a shell script on Linux) puts the installed version aside, moves the new one into place, carries your `roms` folder over (on Linux also `.venv`, then reruns `setup.sh`), deletes the old version and opens the library again. If any step fails, the installed version is put back and opened again. A Mac app swaps itself before it closes, and the helper only opens the new version. That also covers an app opened straight from the download, which macOS runs from a temporary read-only copy: the update goes to the app's real folder.
3. The next start shows whether the update worked. The log is `logs/update.log` in the data directory.

On a Mac, an app kept in Downloads, Desktop or Documents makes macOS ask, once per update, whether Retro Pocket may access files in that folder. **Allow** lets the update finish. **Don't Allow** changes nothing, and the library says so. An app in Applications isn't asked.

Saves, settings, box art and the ROM index live in the data directory, which updates never touch. A copy that can't replace itself (in a read-only folder) opens the release page instead. From a terminal, `app.py --update` installs the newest release without opening the library, and `app.py --version` shows the version. To turn the daily check off, start with `--no-update-check` or set `RETRO_POCKET_NO_UPDATE_CHECK=1`. A source checkout (this folder run with `RetroPocket.cmd`, `.command` or `.sh`) doesn't update itself: use `git pull`.

Updates trust GitHub and this repository: whoever can publish a release here can update every copy. Keep the GitHub account behind two-factor authentication.

## Development and releases

`.github/workflows/build.yml` builds and checks all four versions on every push to `main`, on every pull request, and every Monday, to catch changes in the emulators and in GitHub's machines. A quick version and lint job runs first. Then, on Windows, Linux, macOS on Apple Silicon and macOS on Intel, each job:

1. sets up from source with that system's own setup script and runs the unit tests;
2. builds the version. It reports its version from git: `1.2.0` on a release tag, `1.2.0-3-gabc1234` three commits later;
3. unpacks the build and checks it from the inside with its own Python (`tools/verify_build.py`);
4. installs an older copy of the build and lets it update itself to the new one, as a user's copy would (`tools/check_update.py`).

The builds are kept as artifacts for two weeks. Dependabot opens weekly pull requests for newer GitHub Actions and Python packages, and each one goes through the same checks. `requirements.txt` is the one place Python packages are pinned: the setup scripts install from it, the Windows and macOS builds fetch the same versions' wheels from PyPI (checked against PyPI's SHA-256, as pip checks them), and the checks fail if a build carries any other pygame-ce or cryptography. Merging a Dependabot bump is all it takes to ship a new version in the next release. One exception: cryptography is pinned twice, because since 49.0.0 it publishes no wheels for Intel Macs. They keep 48.0.1, and a bump of that line fails the Intel Mac build.

To release a version, either:

- on the Actions tab, open **Build, check and release**, choose **Run workflow**, and enter the version (such as `1.2.0`); or
- push a tag: `git tag v1.2.0`, then `git push origin v1.2.0`.

The release is published, with the four builds, a `SHA256SUMS` file and notes, only if every check passed. Within a day, installed copies offer the update.

Each release's notes start with its part of `CHANGELOG.md`: a `## v1.2.0: Title` heading, then `### New`, `### Improved` and `### Fixed` lists in plain words. The release job copies that part in (`tools/changelog.py`), followed by `.github/release-notes.md`, and the library's Patch Notes page shows the lists. Changes wait under `## Unreleased: Title` until then; rename it to the version before releasing, because a release without its notes is refused.

### Signing the Mac apps

With an Apple Developer Program membership, CI signs both Mac apps with your Developer ID and has Apple notarize them (`tools/sign_macos.py`), so macOS opens them without asking. Every program and library inside is signed with the hardened runtime, including the emulators. Without the secrets below, the apps are built unsigned, as are pull requests from forks and Dependabot, which get no secrets. The checks then confirm that the app is notarized with the ticket stapled, that Gatekeeper accepts it, and that the signature survives an update.

1. **A Developer ID Application certificate.** On your Mac, open Keychain Access and choose **Keychain Access → Certificate Assistant → Request a Certificate From a Certificate Authority**. Enter your email, choose **Saved to disk**, and save the file. At [developer.apple.com → Certificates](https://developer.apple.com/account/resources/certificates/list), click **+**, choose **Developer ID Application**, and upload that file. Only the account holder can make one. Download the certificate and double-click it to add it to your keychain. If you already have one, it is under **My Certificates** in Keychain Access as "Developer ID Application: …".
2. **Export it with its key.** In Keychain Access, under **My Certificates**, right-click it, choose **Export**, save it as a `.p12` file, and set a password.
3. **An App Store Connect API key for notarization.** In [App Store Connect](https://appstoreconnect.apple.com/access/integrations/api), open **Users and Access → Integrations → App Store Connect API** (the first time, the account holder clicks **Request Access**). Under **Team Keys**, click **+** and give the key the **Developer** role. Download the `.p8` file (Apple offers it only once), and note its **Key ID** and the **Issuer ID** shown above the list.
4. **Add five repository secrets.** On GitHub, go to the repository's **Settings → Secrets and variables → Actions → New repository secret**. In Terminal, `pbcopy` copies a file for pasting:

   | Secret | Value |
   |---|---|
   | `MACOS_CERTIFICATE_P12` | the `.p12` in base64: `base64 -i Certificates.p12 \| pbcopy` |
   | `MACOS_CERTIFICATE_PASSWORD` | the password from step 2 |
   | `NOTARY_KEY` | the `.p8` file's text: `pbcopy < AuthKey_XXXXXXXXXX.p8` |
   | `NOTARY_KEY_ID` | the Key ID |
   | `NOTARY_ISSUER_ID` | the Issuer ID |

   Then delete the `.p12` and `.p8` files from your Mac. The certificate stays in your keychain, and you can make a new key anytime.

A Developer ID signature carries the certificate's name: your name, or your organization's. Anyone can read it from a downloaded app. To sign on your own Mac instead, save the notarization credentials once with `xcrun notarytool store-credentials retro-pocket`, then run `python tools/sign_macos.py dist/Retro-Pocket-macOS-Apple-Silicon.zip --identity "Developer ID Application: …" --notary-profile retro-pocket`.

## Verification and limitations

Only listed variants of playable titles are accepted: every file is checked against its exact catalogued size and SHA-1 or SHA-256 digest before play. A successful digest match checks identity and integrity, not the absence of emulator bugs. Keep the distro’s emulators up to date. See `SOURCES*.md` for catalogue provenance and omissions and `QA.md` for the resize and gameplay test scope. Catalogue entries do not imply that a title was played through or that its external services still work.

To run the tests:

```sh
.venv/bin/python -m unittest discover -s tests -v       # Linux
.venv\Scripts\python -m unittest discover -s tests -v    # Windows
```

`tests/smoke_netplay.py` checks online play with real cores on one computer, one process per player: `smoke_netplay.py lockstep ROM CORE PLATFORM [FRAMES] [PLAYERS]` plays a game in lockstep with random buttons and fails if the players' games ever differ, and `smoke_netplay.py link GAMBATTE_CORE` passes bytes over a Game Boy link cable through a room, with small generated test programs (no game needed).

On Windows, `tests\smoke_windows.py OUTPUT_DIR [GAME_ID ...]` starts real games from your ROM folder the way Play does, captures each emulator's window to a PNG and closes it again. On macOS, `.venv/bin/python tests/smoke_macos.py [GAME_ID ...]` does the same for this folder's setup, checking that each emulator opens a window and keeps running; with `--app "/Applications/Retro Pocket (Intel).app"` it tests a built app with its own Python and emulators (the Intel app under Rosetta on an Apple Silicon Mac).
