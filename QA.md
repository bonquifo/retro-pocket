# Gameplay and resize verification

These are short tests of the software paths, not completion playthroughs or a claim of zero bugs. No matching commercial Pokémon cartridge or disc image was found in the local library or user project/download files. Tests used homebrew and original fixtures, in temporary data folders. No physical audio device or physical HiDPI monitor was needed.

| Path | Check |
| --- | --- |
| Catalogue → mGBA subprocess (X11/Xvfb) | Resized the catalogue and player across wide, tall and compact sizes; clicked actual catalogue rows and the resized player Close button. Used keyboard search, downloaded pinned 2048, and verified a corrupt cache was rejected with a copyable log. (ROM downloads were removed on 2026-11-25; `tests/smoke_real.py` now copies a supplied 2048 ROM into a temporary ROM folder and corrupts that copy. On 2026-11-25 the updated script passed on Xvfb with Pokémon Red (USA, Europe): resizes, tile clicks, C, search, mGBA launch and Close button, and a damaged ROM-folder copy refused at launch with a clear digest message.) |
| mGBA gameplay (SDL dummy video, unavailable audio driver) | Booted 2048, opened the board with Enter, resized the running window twice, moved tiles via the on-screen D-pad, and exited with Escape. Separately used a synthetic cartridge to verify mouse input persisted a battery save. |
| Nintendo DS / DeSmuME | Synthetic cartridge: keyboard input and mouse touch affected video, and EEPROM reloaded after restart. |
| N64 / Mupen64Plus | Synthetic cartridge: keyboard A press/release affected video, and SRAM reloaded after restart. |
| Pokémon mini / PokeMini | Synthetic cartridge: keyboard input affected the LCD, and EEPROM reloaded after restart. |
| GameCube / Dolphin | The author's 240p Test Suite ISO rendered and closed cleanly in the native X11 frontend. No memory-card readback or commercial-game input was tested. |
| Nintendo 3DS / Azahar 2127.0 AppImage (Xvfb, Mesa software OpenGL) | All seven listed titles (X, Y, Omega Ruby, Alpha Sapphire, Sun, Moon, Ultra Moon) booted from the owner's decrypted dumps to the in-game language-selection screen. Pokémon X was also imported with `Library.import_rom` and launched through `emulator_worker.py` with Azahar autodetected at `~/Applications/azahar.AppImage`; it ran at 100% speed. A stale launch snapshot left by a killed worker was removed by the next launch's cleanup. Input, in-game saving and gameplay past the language screen were not tested. |

`tests/test_resize.py` covers aspect-ratio preservation, desktop-fit sizing, scaled hitboxes, letterbox rejection and coordinate conversion when surface pixels differ from window coordinates. The live-window smoke covers X11, not native Wayland or physical display scaling. Third-party windows are not controlled by the app's resize logic: the tested Ubuntu DeSmuME SDL frontend is fixed-size; PokeMini's native SDL2 renderer can stretch on resize.

With the dependencies and a valid mGBA libretro core installed:

```sh
MGBA_LIBRETRO=/path/to/mgba_libretro.so RETRO_POCKET_NETWORK_TESTS=1 \
  .venv/bin/python -m unittest discover -s tests -v
```

The real-window regression script is `tests/smoke_real.py` (pass a catalogued GB, GBC or GBA dump and the mGBA core path; use a disposable X11 display with `xwininfo` and `xdotool`); the sound-device-failure exercise is `tests/smoke_handheld.py` (pass the same ROM and core paths). The rows above that mention 2048 were run with the 2048 homebrew, which was removed from the catalogue on 2026-11-25.

## Performance and memory (2026-11-24, NVMe, 4 cores, X11/Xvfb, Mesa software GL)

| Path | Before | After |
| --- | --- | --- |
| Launch check, largest DS game (512 MB) | 548 MB peak, whole ROM in memory | 24 MB peak; streamed hash, hard link to the checked file |
| Launch, 4 GB 3DS image | 4 GB copy written per launch, 10.6 s | no copy (hard link), 5.7 s (SHA-1 bound) |
| First ROM-folder scan, 25 GB cold | n/a | 10.3 s, 25 MB, page cache left clean; 4 hashing threads on SSD, 1 on rotational disks |
| Cached ROM-folder scan at app start | n/a | 0.07 s |
| GBA frame (emulate + convert + draw) | ~5 ms | 2.3 ms; pixel conversion bit-identical (exhaustive test) |
| GBA player process | 186 MB | 82 MB (no GL presentation path on X11) |
| Library app idle, 1600×1000 window | ~14–17% of a core | 2.6% of a core; input handled on the next 30 fps tick |

Every launch still checks the full hash of the game file. Emulator memory (DeSmuME ~205 MB, Azahar ~750–770 MB) belongs to the emulators and is unchanged.

## Controls and save persistence (2026-11-24, real ROMs, X11/Xvfb, keys injected with XTest)

| Check | Result |
| --- | --- |
| Shared layout (`controls.LAYOUT`) | One key per button for GB/GBC/GBA (integrated player), DS (DeSmuME via `ds_input_shim.c`) and 3DS (Azahar profile). Unit tests cover each translation. |
| DeSmuME 0.9.13 stock keyboard | Broken: `load_default_config` `memcpy`s a 32-bit key table into a 16-bit array. Platinum: Down closed the lid (black screens), the menu cursor never moved, and Enter didn't start. Source: `frontend/posix/shared/ctrlssdl.cpp:86`. Table confirmed in `/usr/games/desmume-cli`. |
| DeSmuME with shim, Platinum | Up/Down/Left/Right, A, B, X (menu), Start (naming → OK), Select (letter case) and touch all worked. |
| Azahar, Pokémon X | The old A key did nothing; X confirmed, Z cancelled, arrows moved the menu, Enter started from the title. The bindings survived Azahar rewriting `qt-config.ini` on exit. |
| GB in-game save, Pokémon Red | Saved from the Start menu, then a fresh core boot showed CONTINUE. |
| GB/GBC/GBA save memory, all 11 dumps | Random marker round-trips byte-exact through `cartridge.sav`; the clock games add their clock footer. |
| Player SIGTERM | Exit 143, and `cartridge.sav` was rewritten at 4 s (before the 10 s periodic flush). |
| DS in-game save, Platinum | The `.dsv` changed on disk while the game was saving. After SIGKILL and a relaunch, Continue loaded the saved bedroom. |
| 3DS save data, Pokémon X | The save archive created at first boot was byte-identical across two further launches of the same profile. |

## Nintendo 64 shared controls and categories (2026-11-24, Super Mario 64 USA, X11/Xvfb, keys injected with XTest)

| Check | Result |
| --- | --- |
| Mupen64Plus 2.6.0 input with no saved config | The log showed "Using manual config with no SDL joystick". Enter started, X opened file A, Z closed Lakitu's message, holding A (Z trigger) crouched, I (C-up) moved the camera in, W (R) switched Lakitu to Mario cam. |
| Saved Mupen config after Esc | `mupen64plus.cfg` kept the layout (`mode = 0`, A=X, B=Z, Z=A) and the Fast Forward and Gameshark hotkeys stayed unbound. F and G did nothing. |
| Catalogue tabs | Tab switched Pokémon (211 titles; 210 since 2048 was removed) and Mario (1). Unit tests cover Shift+Tab, clicks and a search carried across tabs. The Import ROM button and path entry were later removed; games are added only through the ROM folder (or Download for 2048). |
| Gamepad path | Untested on hardware: with a joystick device present, player 1 keeps Mupen's automatic gamepad setup (unit test only). |

## Super Mario 64 extended run (2026-11-25, Ubuntu Mupen64Plus 2.6.0 + Glide64mk2, Xvfb, Mesa llvmpipe software GL, 4 cores)

| Check | Result |
| --- | --- |
| Speed | 96–100% (29–30 FPS of 30) in menus, the grounds and the castle. Dips to 72–89% when foliage, water or dialogue boxes fill the screen; this is the software renderer, not a GPU. |
| In-game save (EEPROM) | Sound set to Mono on file select; the `.eep` changed on disk, kept Mono through a reset (F9), and showed Mono again after quitting and relaunching from the library. |
| Manual play | Intro, Lakitu tutorial, castle grounds, moat (surface and underwater swimming, leaving the water), castle front door, Lakitu Bros. camera scene, Bowser's welcome inside the castle, Lakitu/Mario camera, C-button camera. |
| Title-screen soak, 25 min | Process alive at all 50 samples, every frame different, no log output, RSS 400 → 445 MB in the first 5 min then flat. The attract demos did not start, so no courses were shown. |
| Random-input gameplay soak, 10 min | 777 random moves (run, jump, punch, crouch, crouch-jump, camera) around the castle entrance, the inner room and the moat. Alive at all 20 samples, every frame different, no log output, RSS flat at 447–448 MB. |
| Not covered | Entering a course painting, collecting or saving a star, boss fights, a full playthrough, sound output, and a real GPU. |

## Cover grid and "your games" view (2026-11-25, X11/Xvfb, real ROM folder)

| Check | Result |
| --- | --- |
| Default view | Pokémon 27 / Mario 1: only the 28 dumps found in `roms/`, grouped Game Boy, Game Boy Color, Game Boy Advance, Nintendo DS, Nintendo 3DS, Nintendo 64. |
| Full catalogue | C and the **Full catalogue** button both switched to 211 / 1 and kept the selected game; unowned playable releases showed *No ROM yet*, catalogue-only releases *Not playable*. |
| Navigation | Arrow keys moved across and between rows and section headings; the grid scrolled to keep the selection (and its heading) in view; mouse clicks selected tiles after scrolling; search "ultra" left the two 3DS Ultra games. |
| Covers | Generated covers rendered for every system; a picture in `<data dir>/covers/<id>.png` replaced the generated cover in the grid and the details panel, centred with its aspect ratio kept. Unit tests cover picture precedence, a broken picture falling back, and the 16 MB limit. |

## Box art (2026-11-25, X11/Xvfb, network)

| Check | Result |
| --- | --- |
| First start | All 28 covers in the collection downloaded and matched `covers-index.json` in about 12 s; the grid replaced each plain card as its art arrived. |
| Full catalogue | Art for the 52 other listed releases downloaded as they scrolled into view (80 cached in total); download-only and non-Nintendo titles kept plain cards. |
| Verification | Unit tests: a tampered download and a damaged cache file are rejected (the damaged one is fetched again), index entries outside libretro-thumbnails, over 4 MB or with a malformed digest are ignored, and `--no-cover-downloads` / unlisted games never fetch. |

## Window controls and search field (2026-11-25, X11/Xvfb without a window manager)

| Check | Result |
| --- | --- |
| Catalogue window | Real X geometry after `xdotool` drags: the header drag moved the window by exactly the pointer distance (+260, +90); the bottom-right grip shrank it by (300, 140); the left edge widened it by 250 while keeping its right side. F11, a header double-click and the full-screen button each covered the 1280×800 display and restored the previous geometry. |
| Player window (Pokémon Red, mGBA) | Title-bar drag moved it (+200, +60); the grip resized it; F11 covered the display and restored it; Escape still closed the game (exit 0). |
| Search field | Idle (placeholder and `/` hint), typing (accent border, caret) and filtered (query, match count, clear button) states rendered in the header. Unit tests: clicking a tile ends typing and keeps the filter; the clear button empties it. |
| Note | SDL's own full screen needs a window manager (without one the X window kept its size), so full screen is a borderless window the size of the display. DS, N64 and 3DS games run in their emulators' own windows, which these controls do not change. |

## macOS port (2026-11-25, prepared on Windows; not yet run on a Mac)

The macOS code and both apps were built and checked on the Windows PC; nothing has run on macOS yet. Choices were made from the emulators' sources and release files:

| Check | Result |
| --- | --- |
| Emulator releases | melonDS 1.1 (universal, signed, no outside libraries), ares v148 (universal, signed), Azahar 2127.0.1 (arm64 and x86_64 builds, signed, macOS 13.4+), the buildbot mGBA core (arm64 signed; x86_64). Mupen64Plus 2.6.0's macOS bundle was rejected: Intel only, unsigned, and it loads SDL2, libpng, FreeType and libsamplerate from a Homebrew install in `/usr/local/opt`. |
| Emulator behaviour, from their sources | melonDS reads its settings from a `portable` folder beside `melonDS.app` and starts with no keyboard mapping; on macOS, Qt reports arrow keys with the keypad modifier and melonDS marks the right Shift key with bit 31. ares takes `--settings-file`, has no default key bindings, names keys by their index in its Quartz keyboard list, and writes saves beside the game. Azahar for macOS uses a `user` folder in its working directory (portable mode). |
| Apps | `tools/build_macos.py` built both zips (238 MB and 226 MB) and its checks passed: required files and permissions, every Mach-O (about 160 per app) contains the app's architecture, all arm64 code is signed, every symlink resolves, bytecode matches Python 3.12. Python 3.12.16 (python-build-standalone) has libpython and SSL built in, so it runs from `Contents/MacOS`; no extension links the separate libpython. pygame-ce 2.5.7's wheel is universal2 and signed. |
| Unit tests (on Windows) | 174 run, 165 passed, 9 skipped. The melonDS, ares and Azahar macOS code paths ran with stand-in programs, including a fake `melonDS.app` bundle, and with the platform switched to macOS for the DS, N64 and 3DS launch paths. |
| To check on the Mac | `tests/smoke_macos.py` (from `setup.command`) and `tests/smoke_macos.py --app` for each app: windows open, games keep running, saves land in `saves/<game>/`. Then by hand: the first-open approval, keys in melonDS (arrows with the keypad modifier, right Shift), ares, Azahar; whether macOS asks for Input Monitoring for ares; the library window on a Retina display; Control-Command-F full screen. |

## Windows port (2026-11-25, Windows 11, Python 3.12.10, pygame-ce 2.5.7 / SDL 2.32.10, 3840×2160 display at 150%)

Emulators installed by `setup.cmd`: the libretro buildbot's mGBA core (GBA savestate format v11), DeSmuME 0.9.13 x64, Mupen64Plus 2.6.0 and Azahar 2127.0.1 (MSVC build).

| Check | Result |
| --- | --- |
| Unit tests | 152 run: 143 passed, 9 skipped. Skipped: 5 that need symlinks (Windows allows them only in Developer Mode or for administrators; junction variants of the link checks do run), 3 Linux-only (Dolphin's X11 frontend, the DeSmuME keyboard shim), 1 FIFO. Emulator stand-ins are real `.exe` files (pip's launcher stub plus a Python zip). |
| mGBA core | All core tests pass against the buildbot DLL, including SRAM, the MBC3 clock (Gold/Silver/Crystal) and the GBA cartridge clock (Ruby/Sapphire/Emerald), whose savestate fields are at the same offsets in format v11 as in v7. |
| ROM folder | All 28 of the owner's dumps matched the catalogue; the first scan (about 25 GB) took 3.6 s, a cached rescan 0.00 s. |
| Real launches (`tests/smoke_windows.py`, Play's own worker path) | Pokémon Red (GB), Emerald (GBA), Platinum and Black (DS), Super Mario 64 (N64) and Pokémon X (3DS) opened their windows within 2 s and were running after boot: Red's title, Emerald's intro, Black's intro, Mario's title head, and X's language menu at 100% speed. The mGBA player, DeSmuME and Mupen64Plus closed on a window close request with exit 0. Azahar asks for confirmation, so it was force closed. |
| Save locations | `cartridge.sav` written on exit (Emerald: 131,088 bytes, flash plus the 16-byte clock footer); DeSmuME's `.dsv` in `saves\<game>\desmume\`, the same place as on Linux; Mupen's `.eep` in `saves\<game>\`; Azahar's data entirely in `saves\<game>\azahar\<game>\user\` (portable mode); no files in `%APPDATA%` or `%LOCALAPPDATA%` outside Retro Pocket's folder. |
| Library window | Catalogue drawn at 1260×930 pixels for an 840×620-point window; all 28 covers downloaded and verified; Play showed "Playing Pokémon Crystal…" after 4 s; Force close needed a second click and reported "Emulator exited (force closed)". `RetroPocket.cmd` opened it without a console and it closed cleanly. |
| Force close | Ends the worker and the emulator it started (job object), covered by a unit test that checks the grandchild process is gone. |
| Found and handled | Windows DeSmuME ignores the settings folder beside it when its program is under `%TEMP%` (it uses `%LOCALAPPDATA%\DeSmuME`); Retro Pocket's data folder is outside `%TEMP%`, and a launch-log warning covers `--data-dir` there. DeSmuME's default 1× window was too small on a 4K display, so each game's settings start at 2×. |
| Not tested on Windows | Keyboard and gamepad input inside DeSmuME, Mupen64Plus and Azahar (their key settings use the same formats as on Linux, where they were verified); in-game saving beyond the files created at boot; Dolphin and PokeMini (not installed, no dumps); the X11 smoke scripts (`smoke_*.py`, `x11_mgba_smoke.py`), which are Linux only. |

## Every owned game (2026-12-05, Windows 11, `tests/smoke_windows.py`)

All 46 of the owner's playable dumps were started through Play's own path: 11 GB/GBC/GBA Pokémon (mGBA), NES and SNES (Mesen, Snes9x), 16 DS (melonDS), 4 N64 (Mupen64Plus), 8 3DS (Azahar), GameCube and Wii (Dolphin) and Wii U (Cemu). Every window appeared within 7 s, every game was still running after its boot time and showed its own picture, and every emulator closed cleanly (Azahar asks to confirm, so the 3DS games were force closed). The DS Pokémon games that showed a black screen at 10 s were in a fade between intro scenes: captured over 30 s, Black, HeartGold and Platinum played their intros at full speed. The Switch dump stops before launch with "No Nintendo Switch emulator is installed…", as no Switch emulator is installed here.

## Online play (2026-12-04, Windows 11, every player on this PC, the owner's dumps read in place)

Each "computer" was a separate Retro Pocket data folder and process; the room ran on 127.0.0.1.

| Check | Result |
| --- | --- |
| Unit tests (`tests/test_netplay.py`) | Rooms: join, start, end and close; a different game or release refused with the reason shown; a wrong game token refused; LAN discovery; a full room. Lockstep with three seats: identical states; a drifted seat continues from the host's game; host and guests play on when another leaves; a guest whose game never loads is dropped after 90 s. Link cable: bytes cross, and a departed partner reads as an unplugged cable. UDP tunnels for Dolphin, melonDS and Azahar. |
| Lockstep with real cores (`tests/smoke_netplay.py lockstep`) | Super Mario World (Snes9x) and Super Smash Bros. (ParaLLEl N64), random buttons on every seat: identical checksums at every checkpoint and identical final states, with no resynchronisation. |
| Link cable with a real core (`tests/smoke_netplay.py link`) | Two generated Game Boy programs on Gambatte each received the other's byte through the room. |
| Through Play's own path (`EmulatorSession.for_game` with a room's settings) | Super Mario World and Super Smash Bros.: both windows ran at 60 fps with identical checksums every 300 frames; the host's `cartridge.sav` was written and the guest's left alone. Pokémon Red with Gold (Gambatte) and Ruby with Sapphire (gpSP) started, linked and saved. Melee (Dolphin): both sides opened with their NetPlay settings filled in and the game listed. Platinum with Pearl (melonDS): the LAN settings were written and kept. X with Y (Azahar): the multiplayer room settings were read and kept. |
| Saves between cores | mGBA ↔ Gambatte (Gold with its clock, Red) and mGBA ↔ gpSP (Ruby with its clock, FireRed) kept the save memory and clock byte-exact. N64 Mupen64Plus save files ↔ the online `cartridge.sav`: unit tests. |
| Speed | The N64 game state sent to guests at the start: 16.8 MB, compressed to 1.58 MB in 54 ms (SNES: 823 KB to 96 KB). |
| Found and fixed | ParaLLEl N64 can't snapshot, and crashes on closing, before its first frame: every seat now runs one frame first. A freshly loaded N64 state could drift from the host's running game: the host now continues from the very state it sends. A guest that jumped ahead could wait forever for its own skipped inputs. |
| Not tested | Separate computers, real internet paths and routers (UPnP), hosts on Linux or macOS (the same code; CI runs the unit tests on each), playing past the connection dialogs in Dolphin, melonDS and Azahar, and N64 lockstep between Intel and Apple Silicon Macs. |


## Nintendo WFC and encrypted rooms (2026-12-05, Windows 11, every player on this PC, the owner's dumps read in place)

| Check | Result |
| --- | --- |
| Unit tests (`tests/test_wfc.py`, `tests/test_netplay.py`, the melonDS and Dolphin tests) | The WFC services through a test server: account creation and login, the friends server's login proof, an unknown token refused, game server registration, the encrypted server list, messages between games, and match commands rewritten to the player ports. The DS cheat and the Wii patches (each word written only while it holds the original). A guest's login through a room reaches the host's server; a room takes four players; its ports close when the game ends. melonDS gets the cheat only in a WFC room and Dolphin the patches (and no NetPlay); the next solo launch removes them and leaves the player's own files alone. Rooms: no plaintext on the wire, a wrong key gets nothing past the 36-byte greeting, a changed byte ends the connection, strangers, old versions and silent connections are dropped, a hidden room doesn't answer on the network, the key goes only to local addresses, and never onto a command line. |
| Mario Kart DS (USA) through a real room, melonDS 1.1 | The host's room served WFC, one guest joined over the encrypted connection, and two melonDS windows started through Play's own path with the guest's settings (`EmulatorSession.for_game`). Both games logged in to the host's server, found each other in a Regional search, picked a course and raced each other. When the host ended the game, the guest's WFC ports closed. |
| Super Smash Bros. Brawl (USA Rev 2), Dolphin 2609 | Two Dolphin windows against the WFC server on one computer (not through a room): both logged in, met in With Anyone and played a match. |
| Speed | A room handshake takes about 1.4 ms for both sides; records encrypt and check at about 115 MB/s on one core. |
| Found and fixed | Brawl stopped with error 31020 after login: it asks a download service, which now answers. Windows reserves UDP port ranges for Hyper-V and WSL, so a room port free for TCP sometimes couldn't take UDP, and LAN discovery failed now and then: rooms now pick a port free for both. |
| Not tested | Nintendo WFC between separate computers or over the internet, Brawl through a room, more than two players, matches with friends from a game's friend roster, and WFC hosts on Linux or macOS. |

## Rooms only between Retro Pocket players (2026-12-05, Windows 11; Linux and macOS in CI)

| Check | Result |
| --- | --- |
| Handshake (`tests/test_room_crypto.py`) | CPace with X25519 and SHA-512 matches draft-irtf-cfrg-cpace-21's test vectors (generator, both shares, the shared point and the session key), and X25519 its low-order and non-canonical points and RFC 7748's vector. The same key makes one channel, a different key fails at the first record, every session differs, and low-order shares and other protocols are refused. About 3.3 ms for both sides of a handshake. |
| Joining (`tests/test_netplay.py`, `tests/test_online_panel.py`) | Network discovery answers carry no key and no code; a guest without the key can't start a handshake; a room in the list asks for its code and is joined at its own address with the code's key; an address alone isn't enough; codes aren't saved. Nothing of the key crosses the wire. |
| Guards (`tests/test_netguard.py`) | Windows: with a stand-in emulator socket bound like ENet's (every address), datagrams to the computer's network address stopped at the guard and ones to 127.0.0.1 reached the emulator, with the guard started before or after it; closing the guard let network traffic through again. A room's game starts the host's guard and ending it closes it; a guest's melonDS guard outlives its tunnel being opened. |
| Firewall rule | The rule and status scripts parse, and every parameter they use exists in this Windows' NetSecurity module. The status check takes about 1.4 s, unelevated. With the owner at the UAC prompt, the rule went in (5 s) and the check then read "on". WSL 2 stood in for another device (its traffic crosses Hyper-V's switch, which Windows Firewall filters like any network). Stand-in emulators listened on every address on 2626, 7063, 7064 and 24872. **Before the rule:** WSL reached all four ports at both the WSL adapter's address and the LAN address, and a probe from this PC to WSL's port 7063 arrived. **With it:** nothing from WSL reached any of the four ports at either address, and the probe to WSL's 7063 was dropped (a control on 7099 still arrived). Traffic from this PC to 127.0.0.1 on all four ports, and a real room's tunnel to the 2626 stand-in, worked both times. The owner kept the rule. |
| Layout | The hosting view with the protection line and **Block it**, and the menu asking for a listed room's code, rendered offscreen: everything fits. |
| Not tested | The Linux library and the macOS guards run in CI only (both passed there). Real emulators, and other physical computers, against the guards and the rule. |

## Online play without the technical parts (2026-12-05, Windows 11 with WSL 2 as a second computer)

| Check | Result |
| --- | --- |
| Finding the router | This PC has several network adapters (WSL, Hyper-V, extra Wi-Fi), and the UPnP search went out on one with no router behind it: no room here could ever open its port. Searching from the address the internet goes through, the router answered at once. It also answers NAT-PMP, now the fallback. |
| A real room (`lobby.Hub` with the router) | The router opened TCP 47630 with UPnP, the room read "Friends anywhere can join with this code.", and its code carried the public address. A Linux "friend" (Retro Pocket's room code in WSL 2, Python 3.14) joined over the encrypted connection with the code and saw both players. When the room closed, the router no longer had the port (`GetSpecificPortMappingEntry` refused). |
| Stand-in routers (`tests/test_router.py`) | An IGD 2 router that refuses mappings without an end, with the outside port taken by another computer: the room got the next port for an hour, renewed it, and put that port in the code. Shared and double-NAT outside addresses (100.64.x, 192.168.x, 10.x) aren't given to friends. A router that only takes the same port: no other tried. NAT-PMP: mapped, renewed on the same port, removed; answers from anyone but the router ignored. Linux's route table read for the router. |
| Windows setup (`tests/test_netguard.py`, `tests/test_online_panel.py`) | Hosting waits for the status check, shows the explanation for 1.5 s, then asks Windows once; whatever the answer, the room opens, and only a "no" leaves a line in the room, with **Set up**. Rooms with everything set (or a firewall that's off, or no answer from it) open straight away. The setup and status scripts parse (with a path holding an apostrophe), each copy of Retro Pocket gets rules of its own, every rule applies to any network type, and Windows's own blocks of Retro Pocket count as "not set up". Guards stand aside when the rules are in. |
| DS guests (`tests/test_netplay.py`) | The guest's Retro Pocket announces the host's game to the guest's melonDS the way a melonDS 1.1 host does (`DiscoveryData` in its `src/net/LAN.h`): on a socket standing in for melonDS, 80 bytes with melonDS's magic and version, "Ana's game", 1 of 2 players, a tick that grows, sent from 127.0.0.1 (where Connect goes: the tunnel), and nothing once the game ends. Long names are cut between characters. The guest's guide reads "pick Ana's game" instead of an address to type. |
| Each game's own emulator (`tests/test_netguard.py`, `tests/test_online_panel.py`, `tests/test_melonds.py`, `tests/test_azahar.py`) | melonDS and Azahar run from a copy in each game's save folder, so the first setup's rule for the bundled melonDS never applied (Windows could still stop a DS game to ask about it). The setup now names the copy of every DS and 3DS game that plays online, at the path the launches run (checked against the stand-in programs' own `argv[0]`), after removing the last setup's rules for that library. For this PC's library: 21 copies (14 melonDS, 7 Azahar), a 10,711-character command; PowerShell's parser accepts the script and every command and parameter in it exists here (parsed, not run). A 3,000-game library is cut to what fits on Windows's command line; ShellExecuteEx passed a 29,831-character command whole (unelevated). Players who only join get the same one-time setup before connecting; Cancel forgets the room. |
| Layout | The setup screen, and the room with and without problems, rendered offscreen. The invite code now shows whole (it was cut short before). |
| Not tested | Running the new setup through UAC on this PC (the permission system turned the elevated run down this time; the first version of the rules went in through UAC earlier the same day). Whether the per-game rules keep Windows from asking about melonDS and Azahar in practice (either answer works, since the room reaches them on 127.0.0.1). Friends on other internet connections. (melonDS's own Join LAN game list was checked later the same day: see below.) |

## Two computers on one home network (2026-12-05, this Windows 11 PC and an Ubuntu 26.04 server)

The Linux build of b3d6738 (the CI download; the app's code is the same on main) was unpacked on the server and `./setup.sh` run: Python 3.14.4, pygame-ce 2.5.7 and every emulator it downloads. Each computer ran Retro Pocket's own room code (`lobby.Hub`, `lobby.Guest`, `netplay`) with its own cores and emulators, in rooms without UPnP joined with the invite code over the home network. Games were read in place, except Super Mario World and Smash 64, copied to a temporary folder on the server and deleted afterwards.

| Check | Result |
| --- | --- |
| Lockstep, random buttons (as `tests/smoke_netplay.py`) | Super Mario World for 3,600 frames and Smash 64 (ParaLLEl N64) for 1,800, each once with Windows hosting and once with Linux hosting: every checkpoint the same on both computers, identical final states, no resynchronisation. The Windows and Linux builds of Snes9x and ParaLLEl N64 stay in step. |
| Game Boy link cable | The generated link program passed its bytes both ways (0x42 and 0x99) with either computer hosting. |
| Relays for Dolphin, melonDS and Azahar | Stand-in emulators: 30 of 30 packets came back, about 1 ms round trip, in both directions for each. The DS guest's announcement reached its melonDS port on both systems. |
| melonDS through a room, both ways | Real melonDS 1.1 with Pokémon Platinum, started by `emulator_worker.py`: the server's on a private Xvfb screen (driven with xdotool), this PC's in its window (window messages, read with PrintWindow). **Linux hosting:** melonDS had the network helper and listened on 127.0.0.1:7063 and 7064 only. Host LAN game came filled in. The Windows melonDS's Join LAN game listed "bonquifoserver1's game" at 127.0.0.1 with its player name filled in, Connect worked, and both showed two players at 15–23 ms. **Windows hosting**, with guard sockets (as on a PC without the setup): the guard held 7063 and 7064 on the LAN and WSL addresses, melonDS still took both ports on 0.0.0.0, and the server's melonDS listed "TobyDesktop's game" and joined the same way (16 ms). |
| Strangers on the network, from the other computer without the code | Connecting and waiting: the room says nothing. A plain-text lobby hello: closed. A real handshake with a wrong key, three times: closed, nothing read. Handshake-sized random bytes: the room's 36-byte share, then closed on the junk after it. 4,008 connections in 25 s from one address: the room kept 8 from it at a time, and a player with the code on another computer got in at once meanwhile (one at the flood's own address waits until it stops). LAN discovery tells nearby devices the host's name, game, port and number of players. |
| Emulator ports | Stand-ins on 2626, 7063, 7064 and 24872 (TCP and UDP, every address), with an unshielded control on 47999. **Linux with the helper:** they listened on 127.0.0.1 only and nothing from Windows reached them (TCP refused, UDP unanswered). **Windows with the rule:** nothing reached them over UDP, the emulators' protocol; the rule is UDP only, so the TCP stand-ins were reached, but none of the emulators listens on TCP there. The control was reached both ways. |
| Not tested | Two homes over the internet (both computers were on one network, so no router mapping was used). Azahar and Dolphin past their own connect screens (their relays only, with stand-ins). A DS game's own wireless play once melonDS has connected. GBA link (gpSP) between computers. The Windows guard sockets against another device (this PC's rule blocks first). |

## Three computers: Windows, Linux and an Apple Silicon Mac (2026-12-05)

The Apple Silicon build of b3d6738 (the CI download) was unpacked on the owner's MacBook Pro (M3 Pro, macOS 26.6, on Wi-Fi; its firewall is off) beside their installed 1.1.0, and run with its own Python, emulators and a test data folder. The same room code and test driver as above ran on all three computers; Super Mario World and Smash 64 were copied to a temporary folder on the Mac and the server and deleted afterwards.

| Check | Result |
| --- | --- |
| Found and fixed: N64 between Apple Silicon and other computers | Smash 64 with Windows hosting and the server and the Mac joining: Windows and Linux stayed in step, but the Mac drifted by the first check (frame 300), continued from the host's game, and still ended in another state. ParaLLEl N64's recompiler writes ARM code on the Mac and x86 code elsewhere. With its cached interpreter on all three, every check and the final state matched. Alone, the interpreter's slowest five seconds of Smash 64's demo fights ran at 259 fps on the Mac, 183 on this PC and 63 on the server (the recompiler: 332, 384 and 91). So a room now uses the interpreter only when its players' processors differ: each player tells the room which kind it has, and the host's start sends `parallel-n64-cpucore` to every seat (`tests/test_netplay.py`, `tests/test_handheld_player.py`). Then, with the change on all three: three rooms of three (the Mac hosting twice, the server once) used the interpreter and matched at every check, ending identical; Windows and Linux alone kept the recompiler and matched. |
| Super Mario World | The Mac hosting Windows, and the server hosting the Mac: 3,600 frames each, every check the same, identical final states. Snes9x plays the same on ARM and x86. |
| Game Boy link cable | Mac and Windows both ways, Mac hosting the server: each side got the other's bytes. |
| Relays for Dolphin, melonDS and Azahar | Stand-ins, the Mac hosting and joining (Windows and the server on the other end): 30 of 30 packets back, 4 ms round trip over the Mac's Wi-Fi. The Mac's melonDS port got the "TobyDesktop's game" announcement, and Windows got the Mac's. |
| A Mac-hosted room against a stranger | From the server without the code: the same results as against Windows (nothing said first; plain hello, wrong keys and junk closed; 8 connections kept from a flooding address). During a 2,280-connection flood, a player with the code joined in 0.1 s. |
| The Mac's guard | A stand-in melonDS on every address of the Mac: with no room, the server reached it over TCP and UDP. In a Mac-hosted DS room, Retro Pocket bound 192.168.68.80:7064 beside it within the room's first seconds, and the server's UDP got no answer, while the room's relay still carried 30 of 30 packets. |
| Not tested | Real emulators on the Mac (their windows would open on the owner's screen, and an SSH session can't click through them). The Intel Mac build. Once, Windows couldn't reach a room the Mac had just opened (`UNREACHABLE` after 8 s); four later Mac-hosted rooms let everyone in at once. |

## Updates on all three computers (2026-12-05)

Each test used a copy in a temporary folder with its own data folder, deleted afterwards. The owner's installed copies weren't touched.

| Check | Result |
| --- | --- |
| Windows, 1.1.0 to 1.2.0 from GitHub | The v1.1.0 release's Windows zip, with a file in its `roms` folder, found 1.2.0 on GitHub, downloaded and checked it, and swapped in about a second. The ROM file came along, nothing was left behind, and `--version` said 1.2.0. |
| Linux, 1.1.0 to 1.2.0 from GitHub | On the server, after `setup.sh`: updated, `setup.sh` ran again, `roms` and `.venv` came along, and `--version` said 1.2.0. |
| Mac, 1.1.0 to 1.2.0, started from a terminal | Updated in 2 s, with the quarantine mark gone from the new app. |
| Found and fixed: a Mac app opened straight from the download | The owner's copy, like most, runs from Downloads with Safari's quarantine mark. macOS runs such an app from a read-only copy at a random path ("App Translocation"), so it couldn't replace itself and opened the release page instead. `updater.installation()` now asks the Security framework where the app really is. |
| Found and fixed: macOS's question about Downloads | In Downloads, Desktop or Documents, an app may add files, but macOS asks the person before it moves an item it didn't make, and holds the program until they answer. The helper did the moving after the library had quit, so it waited behind a question with no app on screen (macOS's privacy log showed the prompt for `/bin/mv` on the app's behalf). The library tried the same move itself and was held the same way. So the Mac app now swaps itself before it quits (`install_here`): the question comes while the library is on screen, and **Don't Allow** keeps the installed version and says so in the status line. |
| Found and fixed: reopening after an update from macOS's copy | The helper opened the new version while macOS still had its copy of the old one up (it takes it down about 5 s after the app quits). macOS started the old version from it, then refused it as the old version was being deleted. The helper now waits for that copy to go. |
| Mac, after the changes, opened the way Finder opens apps (`open`) | The Apple Silicon 1.2.0 zip, labelled 0.0.1, with the new `updater.py`, updating from a local feed. **In Applications (in a folder there, and directly in it):** updated in about a second, no question from macOS, nothing left behind, and the reopened app ran the new version. **A quarantined copy run from macOS's read-only copy:** the update went to the app's real folder. The old version was removed once macOS's copy had gone, and the new version opened from its real folder without the quarantine mark. |
| The notice (added afterwards) | "Update to … available!" shows once a run, above the bottom right. One click downloads, installs and restarts. It goes after 12 s or with its ×, and the **Update to …** button stays. A running game or open online play holds the install until it closes, and a failed download can be tried again (`tests/test_updater.py` `LibraryNoticeTest`, with the real library window off-screen). Its look was checked from the library's own off-screen picture. Not yet run in a built app against a real release. |
| A swap that fails | Linux's and Windows's helpers start the kept version again. The tests (`tests/test_updater.py`, 22 of them) pass on the server, the Mac and this PC. They cover the Linux helper's failure, but not the PowerShell one. A Mac swap that fails, or is refused, leaves the installed version and the staged update in place. |
| Not tested | Clicking **Allow** in a Downloads update: nobody was at the Mac. The swap after it is the same code as in Applications. The Intel Mac build. Copies of 1.1.0 and 1.2.0 already out there keep their own updater: one opened straight from the download still offers the release page, until a release with these changes is installed by hand. |

## The library page (2026-12-05, Windows 11)

The library from `frontend/ui/catalog`, served by `webui.py`. Everything ran in temporary folders; the owner's dumps were read in place.

| Check | Result |
| --- | --- |
| Every screen, in a browser | Headless Edge, driven over its DevTools protocol, against the app's own server and `webui.Backend`, with stand-ins for the games, emulators, GitHub and updates. Library (grid and list, sort menu, search with and without results), game pages (owned, missing, unavailable, DS), playing (starting, the in-game bar, the Esc menu's save, load and reset, quitting, a game that won't close, a game that won't start), online play (choosing, hosting, joining), the update notice, its button, the progress, installing and restart screens, a failed download, Patch Notes (loading, loaded, GitHub unreachable), scanning and an empty library. At 1320×880 and in a small window, light and dark, and with reduced motion. Each screenshot was looked at: the three fonts drawn, nothing overlapping or cut off. |
| Found and fixed: the update offer over a game | In the smallest window (800×600) the "Update to … available!" notice covered the in-game screen's buttons for its 12 seconds, and the toast after a game ("Added 1 min to …") went under it. The offer now steps aside when a game starts (the button by the version stays), one found during a game is offered back in the library, and a toast that would meet the notice goes above it. Checked with real mouse clicks: during a game the library behind it, the update button included, can't be clicked or reached with Tab. |
| Patch Notes from GitHub | The page read the repository's real releases, v1.3.0 to v1.0.0, with their titles and New, Improved and Fixed lists, dated in the local time zone (`tests/test_patch_notes.py`, `tests/test_changelog.py`). |
| Save states in the real built-in player | `webui.Backend` with SDL's dummy video driver (no window): Pokémon Red (mGBA), Super Mario World (Snes9x) and Kirby's Adventure (Mesen). Saved to slots 1 and 3, loaded slot 1, reset, closed; the game's page then listed slots 1 and 3, and starting from slot 3 loaded it (`tests/test_savestates.py`, `tests/test_webui.py`). |
| Windows build | `tools/build_windows.py` built the zip here, and its checks passed with WebView2's .NET libraries in it. `tools/verify_build.py --check-ui` then opened the page in a hidden WebView2 window: the library listed, all three fonts loaded, no errors. CI runs the same check on every build, on Linux (WebKitGTK under Xvfb) and macOS too. |
| Found and fixed by CI's check of the page | **Linux:** GTK can't read the window icon's compressed images, so the window was never made and nothing appeared; Linux now gets the PNG. If the window never appears for another reason, its loop is ended after 45 s and the classic window opens. **Mac:** a window the library closes itself (for an update, or after the check) left the program running: macOS ends the app's event loop only after one more event, so one is now posted. And pywebview's unused JavaScript bridge waited on the closed window with no time limit; its threads no longer hold the program up. Then CI run 47604214702 (82d615c) opened the page in all four builds: Windows (WebView2), Linux (WebKitGTK under Xvfb) and both Macs (WebKit), each with its fonts and no page errors. |
| Mac build | Dolphin's disk image can't be opened on Windows, so the Apple Silicon and Intel apps were built here without it: both passed the build's checks, PyObjC and the page files included. CI builds and checks the whole app. |
| Not tested | The page in a window on screen (this PC's screen isn't captured), and in WebKit on Linux or macOS outside CI. N64 save states in the built-in player, which needs a real display. An update from a release with the old window to one with this page: the installed copy's updater does it, as before. |


## The library built into the window (2026-12-05, Windows 11)

The owner asked for the library to be embedded in Retro Pocket, not shown through a web browser. `webui.py` no longer runs a web server: the window opens `frontend/ui/catalog/index.html` straight from the app's files and the screens talk to Python in-process, through pywebview's bridge (`webui.Bridge`). Covers load from their own files. Everything ran in temporary folders, with no ROMs.

| Check | Result |
| --- | --- |
| Found and fixed: the window's address | The first try opened WebView2's error page: pywebview hands the address to WebView2 as a .NET `Uri`, which reads a `?` in a `file:` address as part of the file's name (`index.html%3Fapp=1`). The app's mark and theme now follow a `#` (`index.html#app=1&theme=dark`), which never leaves the page (`tests/test_webui.py`). |
| Start-up check | `app.py --check-ui` in a hidden WebView2 window, in under 3 s: the page from its file, its start-up data over the bridge, all three fonts under the page's security policy (the app's files only, no inline scripts), a test cover loaded from a folder named `Box art é`, no errors. The check now fails if that picture doesn't load; CI runs it on all four builds. |
| Every screen, in the real window | Each flow from the earlier browser preview, replayed in Retro Pocket's own hidden window with `webui.Backend` and stand-ins (games, covers, emulators, updates, online play, GitHub): library (grid and list, the sort menu, search with and without results), game pages (owned, missing, unavailable, DS), playing (starting, the in-game bar, the Esc menu's save, load and reset, quitting, a game that won't close and Force close, a game that won't start), online play (choosing, hosting, joining), the update notice and its button, the download's progress, a failed download and Try again, the installing screen, the offer stepping aside for a game and coming back after one found during it, Patch Notes (the real GitHub releases, dated in local time; GitHub unreachable and Try again), scanning, and an empty library with the full catalog opened from it. At 1306×843 and 800×600, light and dark, with the theme kept across a reload. No page errors and nothing blocked by the security policy in any of them. Opened on its own, the page still runs as the design's mockup (sample library, saving, quitting, notes, its pretend update). Driven through WebView2's own DevTools protocol from inside the app (real mouse clicks and keys, the window really resized to 800×600); every capture looked at. |
| Found and fixed: scrollbars | In the real window the page had Windows' grey scrollbar with arrow buttons, which a browser preview had hidden. The app now draws thin scrollbars in the theme's colours (only the standard CSS properties, so macOS and GNOME keep their overlay ones). |
| Not a web page | Context menus, browser keys (reload, print, find, zoom, dev tools) and the link status bar are off in the window (pywebview, outside debug). The page also blocks zooming with Ctrl or Cmd and the wheel or keys, pinching, dragging pictures out, and files dropped on the window. |
| Not tested | The window on screen (this PC's screen isn't captured): only hidden windows, whose captures come from the web view itself (a hidden window doesn't advance fades, so a few captures show a notice still fading in). WebKit on Linux and macOS: CI's start-up check covers them. |

## Only the games in the ROM folder (2026-12-06, Windows 11)

The owner asked for the full catalogue to go: Retro Pocket only supports the games in its ROM folder. The library (`webui.py` now sends only those games, each with its catalogue number), the classic window and the options no longer offer it.

| Check | Result |
| --- | --- |
| The library, in the real window | Retro Pocket's hidden window with `webui.Backend` and stand-ins: the toolbar is Search games, Favorites, the theme and Patch Notes; only the games in the ROM folder are listed, each with Play on its page; a search with no match no longer mentions the full catalog; an empty library offers Open games folder and Look again, at 1306×843 and 800×600. No page errors. The search box's heading says "Search your games". Opened on its own, the design's mockup still runs. |
| The classic window | Drawn off-screen: no My games / Full catalogue switch and no "C" hint; C does nothing; an empty series says to put game files in the games folder. |
| Options and saved settings | `--all` is gone from `app.py --help` but still accepted, so an old shortcut that passes it starts as usual. A `library-state.json` saved with the full catalogue on opens on your games, and the setting is dropped the next time it is saved (`tests/test_webui.py`). |
| Tests | 431 tests pass (15 skipped), pyflakes clean. `tests/smoke_real.py` (Linux X11) now checks the resized window's hitboxes on a series tab, since one ROM makes one tile; not run here. |

## Each console under its own colour (2026-12-06, Windows 11)

The owner missed the design's coloured console headings ("Section 01 · Nintendo, 1985", one colour per console) when Retro Pocket opened: they showed only after picking a console, and "All" was one grid under a plain "All games" heading. Sorted by console, "All" now shows each console as its own section under its coloured heading, the same heading as when it is picked.

| Check | Result |
| --- | --- |
| The owner's library, in the real window | Retro Pocket's hidden window with a copy of their data folder (their ROM folder read in place, nothing changed): 12 sections, Section 01 Game Boy to Section 12 Switch, each in its console's colour, holding all 47 games in the same order; headings have their own ids and label their sections. The same colours in light and dark mode, and the tabs and Sort menu keep their colour squares. |
| Other views | Sorted by year (and the other sorts), "All" keeps its one "All games" heading with each card's console. Favorites with none starred shows its message; picking DS shows its one heading with its 16 games. A game's page counts through all games in order (6 / 47, then 7 / 47), and Back returns to its card. No page errors. |
| Tests | 431 tests pass (15 skipped), pyflakes clean. |

## Breath of the Wild's box art (2026-12-06, Windows 11, network)

The Legend of Zelda: Breath of the Wild was the only game in the owner's library without its box art: libretro-thumbnails, where every other cover comes from, has no Switch collection. It now takes GameTDB's US Switch cover, pinned in `covers-index.json` by size and SHA-256 like the others.

| Check | Result |
| --- | --- |
| The owner's library, in the real window | Retro Pocket's hidden window with a copy of their data folder (their ROM folder read in place, box art downloads on): the cover downloaded from GameTDB, matched its digest and was saved as `switch-zelda-breath-of-the-wild.jpg`; the card swapped its drawn cover for it, and all 47 cards now show box art. On the Switch heading the card shows the cover in dark and light mode, and the game's page shows it at full size (1166×1888). A second start used the saved copy without downloading. No page errors. |
| Classic window | The fallback window draws the same picture (portrait, the Switch logo in its corner) instead of the drawn cover. |
| Downloads | Each build's `--network` check in CI now downloads one cover from libretro-thumbnails and one from GameTDB; both downloaded here over HTTPS and matched. Unit tests: GameTDB's JPEG is kept as `.jpg` and found again on the next start; entries from elsewhere on GameTDB, or not PNG or JPEG, are ignored; every playable game, Switch included, has box art in the index. |
| Tests | 432 tests pass (15 skipped), pyflakes clean. |

## Four computers: Windows, Linux and both kinds of Mac (2026-12-06)

The CI builds of 712d9a4 ran on the Ubuntu server, the owner's MacBook Pro (Apple Silicon) and an Intel Mac mini (Core i7-8700B, macOS 15.7), each with its own Python and a test data folder, beside this PC's checkout; the changed room and session modules were put beside them as they changed. Everything ran headless over SSH: no window opened on any screen. Smash 64 was copied to temporary folders and deleted afterwards. Games that play through their own emulator's network (Dolphin, melonDS, Nintendo WFC) used stand-ins speaking through the real rooms.

| Check | Result |
| --- | --- |
| Dolphin, four players | Melee, Kirby Air Ride and Brawl rooms, each computer hosting in turn: every packet relayed under load (120 a second from each guest), 1–6 ms round trips. |
| Nintendo WFC, four players | Mario Kart DS with Windows or the MacBook hosting: every seat heard and answered every other, each from its own player port. |
| Found and fixed: DS rooms held two | melonDS's own LAN play needs each guest to reach the others directly, which a room can't carry, so DS rooms were capped at two (Mario Party DS, Mario & Sonic, Mario Kart DS's local races all take more). In melonDS 1.1 (`src/net/LAN.cpp`) the wireless game itself only runs between the in-game host and each player: the host sends to all, every reply goes back to whoever sent last. And a guest's failed try to reach another guest is ignored (its peer has no player yet). So a DS room now takes as many players as the game, the room's host hosts the wireless play, and a guest's tunnel lets one ENet connection through from each of its melonDS's sockets: the guest's tries to reach the others come back to its own tunnel (the host sees them all at 127.0.0.1) and stop there, instead of counting as extra players at the host. The room's guide says who hosts in the game. Four computers in a Mario Party DS room, Windows and then the Intel Mac hosting: the host's stand-in melonDS saw exactly three connections (each sent three times, as ENet repeats them) and none of the six reaches for other guests; 30 of 30 packets and 1,200 of 1,200 under load came back from every guest; each guest's melonDS list showed the host's game. |
| Smash 64 | Windows, Linux and the Intel Mac (three players): the recompiler, every check the same. The MacBook with Windows and Linux: the interpreter, every check the same (76 fps, the server's pace). |
| Found, then fixed (next section): an Intel Mac and an Apple Silicon Mac in one N64 room | The same buttons on each computer alone, 1,800 frames: the Intel Mac's two interpreters agree with each other but differ from all the other computers' from the first check (frame 300); its recompiler matches Windows and Linux. Both Macs run the same core (`d5b5819` from the libretro buildbot), which is built with `-Ofast`: its floating-point sums depend on the compiler and processor, and the Intel build comes out differently. No core option changes that. Such a room plays, but whoever is out of step gets the host's game every five seconds, and every seat pauses for it. For a while the room picked the way that kept the most players in step with the host; our own build of the core for Intel Macs replaced that. |
| Someone leaving | A guest quit at frame 600: the other two played on to 1,800, in step, showing "… left; their side stands still". The host quit Retro Pocket mid-game: the guests stopped at once, but read "Offline: the connection to the host was lost ([WinError 10054] An existing connection was forcibly closed by the remote host)". Fixed: the system's words go to the log, the players read "Offline: the connection to the host was lost. Esc closes the game." (rerun with Windows hosting: the same on Linux and both Macs). |
| Joining at once | Windows once more couldn't reach a room the MacBook had just opened (as on 2026-12-05). It didn't happen again in 56 tries: 36 ten seconds apart, and 20 at the very moment five rooms opened. A guest now tries again for 8 seconds when a room refuses or drops the first try (not after a whole timeout, so a wrong code still says so quickly). |
| Rooms on the network | Each of the four computers held a room and looked for others six times: each saw all four (the Intel Mac missed the MacBook's once, over Wi-Fi; the library looks every 3 seconds). |
| Not tested | Real emulators on the Macs (their windows would open on the owner's screen). Real melonDS with three or more players: the stand-ins and melonDS's code above. |
| Tests | 441 tests pass (15 skipped), pyflakes clean. |

## Intel Macs' ParaLLEl N64, built from source (2026-12-06)

The owner asked to ship our own Intel Mac build of the N64 online core, then rerun every test. All four computers as in the section above, with the CI builds of c949971; Smash 64 copied to temporary folders and deleted afterwards; headless throughout.

| Check | Result |
| --- | --- |
| Why the buildbot's drifted | Smash 64 alone, the same buttons, 1,800 frames, state checksums every 300. The buildbot's Intel Mac build of commit `d5b5819` differs from every other computer in the interpreter. Our own builds of the same commit on the Intel Mac matched everyone in both modes: with the Makefile's `-Ofast`, and with exact floating point (`-O3 -ffp-contract=off`), which was shipped because it can't depend on the compiler's idea of fast maths. The newest commit (`754cc17`) doesn't build on macOS (GLideN64's OpenGL headers), so the pin stays at the buildbot's own commit. |
| Speed on the Intel Mac (fps, alone) | Interpreter: buildbot 201, ours 201–215. Recompiler: buildbot 463, ours 452–464. |
| The installer's build | `tools/install_emulators.py` on the MacBook (cross-built for Intel, 37 s), then on the Intel Mac: both modes the same as everyone else. |
| CI's build | The macOS Intel job built it natively (`setup.command` and `build_macos.py`), and `verify_build.py` found it in the app ("built from commit d5b5819"). The core inside that app, on the Intel Mac: both modes the same as everyone else. All four CI builds passed (the Linux job once timed out fetching a test cover and passed when run again). |
| Smash 64, four computers | Each computer hosting in turn (Intel Mac, MacBook, Windows, Ubuntu): the interpreter, 5 of 5 checks the same, one final state, no drift, 71–77 fps. Before, the Intel Mac or the MacBook took the host's game every five seconds. |
| Smash 64, the two Macs | Each hosting: the interpreter, every check the same (190–290 fps). |
| Smash 64, Intel Mac with Windows and Ubuntu | The recompiler, every check the same (262 fps). |
| Someone leaving | A guest left at frame 600: the other three played to 1,800 in step, each showing "… left; their side stands still". The host quit at frame 600: every guest stopped within three frames, showing "Offline: the connection to the host was lost. Esc closes the game." (the system's words in the log only). |
| Dolphin, four players | Melee (Intel Mac hosting), Brawl (MacBook), Kirby Air Ride (Ubuntu): every packet relayed, 30 of 30 and 1,200 of 1,200 under load from every guest. |
| DS, four players | Mario Party DS, Windows and then the Intel Mac hosting: the host's melonDS saw exactly three players and no phantom connections; every packet came back; every guest's melonDS list showed the host's game. |
| Nintendo WFC, four players | Mario Kart DS, the MacBook and then the Intel Mac hosting: every seat heard and answered every other from its own player port. |
| Rooms on the network | Each of the four held a room and looked six times: each saw all four (Windows saw the MacBook's in 5 of 6). |
| Joining at once | Windows joined rooms the moment they opened on the Intel Mac, the MacBook and Ubuntu: 96 of 96 in. |
| Tests | 442 pass (15 skipped), pyflakes clean; the room's special case for Intel Macs is gone (mixed processors play N64 on the interpreter, as before). |

## Rooms that start by themselves (2026-12-07)

The owner asked to take the emulator clicks out of online rooms, with Retro Pocket's own builds of melonDS, Azahar and Dolphin (`tools/patches/`, built by `melonds.yml`, `azahar.yml` and `dolphin.yml`). The CI builds ran on this PC, the Ubuntu server and the owner's MacBook Pro beside the checkout's code; the emulators' windows opened on the MacBook's screen (the owner agreed) and on hidden desktops elsewhere. Kirby Air Ride, Pokémon Platinum and Pokémon X were copied to temporary folders and deleted afterwards.

| Check | Result |
| --- | --- |
| DS, our melonDS | Published as the prerelease melonds-1.1-rp1, installed by `tools/install_emulators.py` and recognised as our build on every system (CI's `verify_build.py` too). MacBook and Windows, each hosting in turn: both melonDS hosted and joined with nothing clicked, the same packet counts each way. |
| GameCube, a late host | The host's Dolphin started 25 s after the guest's: the guest tried again quietly and joined when it came up. |
| Found and fixed: Dolphin's seats | Dolphin's NetPlay numbers players in the order they connect, and number 1 is the host: a friend's Dolphin that connected first would have been taken for the host. Our build now numbers each player by their seat in the room (names start "P2 …"). Three players (this PC hosting Kirby Air Ride, seat 2 on the MacBook held back 40 s, seat 3 on this PC): seat 3 connected first and was still number 3, seat 2 number 2, and the game started for all three, 35,076 and 27,349 packets through the room for the MacBook. |
| Found and fixed: Mac 3DS games shared one folder | Azahar for macOS goes to the folder its app is in before it looks for its `user` folder, so every 3DS game on a Mac used `~/Library/Application Support/Azahar` and never saw the controls or room settings Retro Pocket writes. Each game now runs a hard-linked copy of Azahar.app in its profile, as on Windows: on the MacBook the copy kept all 24 of the app's links, passed `codesign --verify --deep --strict`, started, and used the game's folder; the first start copies the shared folder's saves (unit tests; that folder is only read). CI's Mac builds start Azahar the same way. |
| Found: Azahar's warning on a Mac | Azahar for macOS shows a warning ("run directly rather than via the Azahar.app bundle") whenever another program starts it, and the game waits for it to be clicked: started by the room's worker it never hosted, started detached on the same MacBook it hosted at once (UDP 24872). Our build skips the warning when Retro Pocket starts it. |
| Found and fixed: Macs on the same network | macOS lets an app reach devices on the home network only with the owner's permission (Local Network privacy); until then, connecting there fails at once with "No route to host". A Mac guest joining a room on the same network failed while macOS asked, and a Mac host couldn't ask the router to let friends in, which it reported as the router's fault. Now the app's Info.plist explains the question, joining and the router request keep trying for 30 s while it's up, and then each says where to turn it on. On the MacBook, with Retro Pocket's own Python and the new code: inside an SSH session (allowed) the router let friends in at once and a guest trying the Ubuntu server's closed port got the usual message after 9 s; started detached after the session ended (not allowed) the host and the guest each tried for 30 s and then gave the Local Network message. The question itself wasn't answered on the MacBook: unit tests cover a Mac that allows it while joining. |
| 3DS, MacBook and Ubuntu | With the next Azahar build (both changes above): the MacBook hosted Pokémon X and its Azahar opened the room by itself under one second after starting ("P1 Ana is a moderator", then "P2 Bo has joined"), from the game's own copy and folder (nothing in `~/Library/Application Support/Azahar`); 467 and 468 packets each way. Then the Ubuntu server hosted and the MacBook's Azahar joined by itself: 463 and 466. This PC hosted with the same build for Windows (its Pokémon X read in place) and the MacBook joined: 444 and 440. |
| Published and installed | The owner agreed to publish the Azahar and Dolphin builds: prereleases azahar-2127.0.1-rp1 and dolphin-2609b-rp1, pinned by `tools/install_emulators.py`. CI (291a2db) found all three of our builds in each of the four builds ("our build"), started each Mac build's Azahar from a per-game copy, and checked Dolphin.app's code signature. On the Ubuntu server the Linux build's `setup.sh` downloaded our Azahar. |
| 3DS with the shipped builds | CI's Apple Silicon app on the MacBook hosted Pokémon X and CI's Linux build on the Ubuntu server joined, each with its own installed Azahar and no overrides: the host's Azahar opened the room 0.7 s after starting and "P2 Bo" joined at 1.2 s; 407 and 406 packets each way. Then the Ubuntu server hosted and the MacBook joined: 405 and 407. |
| GameCube with the shipped builds | The Intel Mac mini was switched off, so both players ran on the MacBook with CI's app: the host's Dolphin started NetPlay by itself, the second joined as player 2 ("P2 Bo (2) using 2609b-dirty macOS"), the game started by itself and booted. The same change was proven between computers before (above). |
| Test set-up note | A game file that is a link isn't listed: the library never follows links, on purpose. Tests copy the game instead. |
| Test machines | The MacBook sleeps while idle even with SSH sessions open, which froze one run; the test scripts now keep it awake while a room runs. |
| Tests | 459 pass (16 skipped), pyflakes clean; all four CI builds pass (run 47857325255; its Apple Silicon job got no machine the first time and passed when run again). |

## Friends in other homes, simulated (2026-12-09)

The owner asked to test online play as if every computer were in a different home. The Ubuntu server held a small simulated internet: separate network spaces for each home, each with its own router that shares one internet address among the home's computers (NAT), on a network of internet addresses of its own. Most routers answered UPnP (miniupnpd, installed with the owner's agreement and removed from the start-up list). One router had no UPnP. One home was behind a provider that shares one address between many homes (carrier-grade NAT). Delay, jitter and loss were added per home (`tc netem`).

- Two players were in one home on the server.
- The MacBook Pro joined a home of its own: an extra address, routes to the simulated internet through that home's router, and a packet-filter rule so its UPnP questions reached only that router. All of this was undone afterwards.
- The Intel Mac and this PC can't change their routes without an administrator. They reached the simulated internet through a forwarded port on the server, each as a home of its own, so they only joined.

The CI builds of 77c0b36 ran beside the checkout's room code. Smash 64, Pokémon X and Pokémon Platinum were copied to temporary folders and deleted afterwards. Nothing on this PC used the graphics card: its Smash 64 seat ran Retro Pocket's own player, which draws N64 frames in software, and its DS and GameCube seats were stand-ins.

| Check | Result |
| --- | --- |
| Smash 64, four homes | Ubuntu hosting: its router opened the room's port by UPnP and the room said "Friends anywhere can join with this code". The host saw each member coming from their own home's internet address, and every check was the same. MacBook hosting, 60 s with 10–18 ms each way to every home: pings 56–76 ms, 11 of 11 checks the same. Afterwards the router's port was closed. |
| A slow line | This PC's home at 60 ms ±10 and 1% loss: 148 ms ping, 56 fps, in step. At 100 ms ±20 and 3% loss: 227 ms ping, and every seat slowed to 33 fps but stayed in step. Found, not changed: nobody is told why the game is slow. Input delay stops at 10 frames, and "Waiting for …" only shows after a full second's stall. |
| A line cut mid-game | This PC's home lost every packet for 30 s. The others waited, then read "Win left; their side stands still" and played to the end in step. This PC read "Offline: the connection to the host was lost." Found, not changed: there is no way back into a running game. |
| 3DS, real Azahar | The MacBook hosted Pokémon X and an Ubuntu player in another home joined (Azahar's own log: "Joined"; its window: "Connected", full speed). Then the reverse, with the same traffic each way. |
| DS, real melonDS | The MacBook hosted Pokémon Platinum and an Ubuntu player joined: matching packet counts each way. |
| Rooms relayed by the hub | DS stand-ins (Mario Kart DS) in four homes: 30 of 30, and 1,200 of 1,200 under load, from every guest, with 47–71 ms round trips. GameCube stand-ins, Ubuntu and this PC: 1,199 of 1,199 at 47 ms. |
| A router without UPnP | The host read "your router didn't let others in … (or turn on UPnP …)". Friends trying the code read "Couldn't reach the room …" after 8–11 s. As intended. |
| Found and fixed: a shared internet address | Behind carrier-grade NAT, the home's router turned down the request (miniupnpd since 2.2 does when its own internet address is a shared one) and said its address was 100.64.0.2. The room told the host to turn on UPnP, which was already on. Now, when the router turns the request down and has no internet address of its own, the room reads "Only players on your home network can join: your internet connection doesn't let others in. Someone else can host instead." Checked again in the simulation: that message, in 0.1 s. |
| Found and fixed: a friend in the host's home | The second player in the host's home pasted the code. Most routers, the simulated one included, don't lead a computer back in through their own internet address, so after 8.1 s they read "Couldn't reach the room". Now, when a code's internet address doesn't answer, the guest tries the rooms on its own network, the one on the code's port first. Only the right room lets it in (the room's key is in the code). Checked again: that player joined after 9.3 s, while the MacBook, outside the home, joined the same room in 0.2 s. |
| Not tested | Real emulators on this PC (none are run here), and hosting from the Intel Mac or this PC inside a simulated home. |
| Tests | 462 pass (16 skipped), pyflakes clean. |

## Getting back in, and slow lines (2026-12-09)

The same simulated homes, to check the two things the last section found: nobody was told why a game ran slow, and a player whose line dropped couldn't get back in. The same builds ran with this change's `lobby.py` and `netplay.py` beside them. Four players (Ubuntu hosting, the MacBook, the Intel Mac and this PC) played Smash 64 for 12,000 frames (about 200 s) while the lines changed: every home on 10–18 ms ±2 to start with, then the MacBook's home at 100 ms ±20 and 3% loss for 30 s, then back to normal, then this PC's home losing every packet for 40 s. This PC's seat again ran Retro Pocket's own software player. The Smash 64 copies were deleted afterwards.

| Check | Result |
| --- | --- |
| The slow line | About 2 s after the MacBook's line got bad, the host, the Intel Mac and this PC read "Mac's connection is slow: the game runs slower to stay in step", and the MacBook read "Your connection to the room is slow: …". It went away about 2 s after the line was good again. |
| Found and fixed: the wrong player named | In the first run, the MacBook's own screen named the Intel Mac's or the host's connection. A guest gets everyone's input through the host, so when its own line is slow it seems to wait for everyone. Now only the host works out whose line it is, and tells everyone. |
| Found and fixed: an old message | In the first run, "Win's connection is slow" stayed on screen after Win had lost the connection. Now the slow message starts afresh whenever someone leaves or comes back. |
| A line cut mid-game | 1 s into the stall, this PC read "Waiting for Una…", and 10 s in, "Connection lost: trying to get back in… Esc closes the game." The others read "Waiting for Win…", then "Win lost the connection; their side stands still", and played on. About 1 s after the line came back, this PC read "Back in the room: catching up with the game…". It took the game as it was (frame 4,602 → 6,897) and played on. The others read "Win is back in the game". The room's list read "Win lost the connection", then "Win is back", and this PC kept its place in it. |
| In step | Both runs: every seat ended at frame 12,000 with the same machine state and 59 fps. 39 checks per run, none different. This PC missed only the 7 checks from while it was away. |
| Found and fixed: a note that stayed | "Win is back in the game" stayed on everyone's status line until the end. It now clears after 5 s. |
| Seen, not changed | In the first run, the MacBook's Wi-Fi held the game up for 1–2 s a few times ("Waiting for Mac…"), even before its line was slowed. That was reported correctly. |
| Not covered | Games run in another emulator (DS, 3DS, GameCube, Wii): a player whose line drops gets back into the room, but not into the running game. Link cable games and the built-in player's games get back in, as the tests show. |
| Tests | 479 pass (16 skipped), pyflakes clean. |

## Standard encryption for rooms (2026-12-10)

Rooms' records moved from Retro Pocket's own construction (SHAKE-256 and BLAKE2b) to ChaCha20-Poly1305 from the cryptography package, with HKDF-SHA-512 keys. The handshake's X25519 moved to the package as well. Intel Macs carry cryptography 48.0.1, since later versions publish no wheels for them; everyone else carries 51.0.1. CI's builds of d7e6d36 ran these checks; no games were needed.

| Check | Result |
| --- | --- |
| Each build, from the inside (`verify_build.py`, CI run 48705497401) | A room handshake and records with the build's own copy. Windows, Linux and Apple Silicon: cryptography 51.0.1 with OpenSSL 4.1.1. Intel Mac: 48.0.1 with OpenSSL 4.0.1. |
| Standards (`tests/test_room_crypto.py`) | RFC 8439's ChaCha20-Poly1305 test vector. Every CPace test vector of draft-irtf-cfrg-cpace-21, now with OpenSSL's X25519, including the low-order and non-canonical points. A record is exactly its length, then the sealed bytes, with the record number in the nonce. A record that was changed, replayed, sent out of order or played back the other way ends the connection. |
| Intel Mac hosting, this PC joining | A stand-in GameCube room on the home network: in the room after 0.11 s, 30 of 30 packets and then 1,199 of 1,199 under load came back through the room. |
| MacBook hosting, Intel Mac joining | In the room after 0.10 s, 1,200 of 1,200 back, round trips 3.9 ms (median). |
| Older and newer copies | An older Retro Pocket (on Ubuntu) trying the Intel Mac's room, and this version trying the older copy's room, both read at once: "That room is on another version of Retro Pocket. Both of you need the newest one: it offers to update when the library opens." |
| Without the package | Hosting reads "Could not open a room: Online play needs a part of Retro Pocket that is missing. Run Retro Pocket's setup again.", and joining reads the same, without "Could not open a room". |
| Speed (this PC) | A handshake takes 0.6 ms for both sides (was 1.4 ms). Records seal and open at about 1.8 GB/s (was 115 MB/s). |
| Tests | 487 pass (16 skipped), pyflakes clean. |
