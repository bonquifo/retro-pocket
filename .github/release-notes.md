Retro Pocket is a game library and player for Pokémon, Mario, Kirby, Zelda and Smash Bros. games. Bring your own game dumps: none are included, and Retro Pocket never downloads games.

## Downloads

| Download | For | To start |
| --- | --- | --- |
| `Retro-Pocket-Windows-Setup.exe` | Windows 10 and 11, 64-bit | Run it, then open **Retro Pocket** from the Start menu. Windows may warn about it, as it isn't signed: choose **More info**, then **Run anyway**. Put your dumps in the folder **Retro Pocket games folder** opens. |
| `Retro-Pocket-macOS-Apple-Silicon.dmg` | Macs with an M-series chip, macOS 11 or later | Open it and drag the app to Applications. Open it once; macOS blocks it because it isn't signed with an Apple developer ID, so choose **Open Anyway** in System Settings → Privacy & Security. Put your dumps in `~/Retro Pocket/roms`. |
| `Retro-Pocket-macOS-Intel.dmg` | Intel Macs, macOS 10.15 or later (also runs on Apple Silicon under Rosetta) | As for Apple Silicon. |
| `Retro-Pocket-Linux.run` | 64-bit Linux | Install the web view from your distribution (Ubuntu: `sudo apt install python3-venv python3-gi gir1.2-webkit2-4.1 libopengl0`), then run `chmod +x Retro-Pocket-Linux.run && ./Retro-Pocket-Linux.run`. |

The `.zip` and `.tar.gz` files are the same programs without an installer. Installed copies update from them.

**Updating:** Retro Pocket 1.1.0 and later find new releases themselves and offer to update. Your saves, settings and ROMs are kept. Version 1.0.0 predates this, so replace it by hand once: put the new version where the old one was, and move your `roms` folder over on Windows and Linux.

The library window shows its page in the web view your system already has: Microsoft Edge WebView2 on Windows (Windows 11 has it, and so do most Windows 10 computers), WebKit on macOS, and WebKitGTK on Linux. Where there is none, Retro Pocket opens its classic library window instead.

On a Mac, Nintendo 3DS games need macOS 13.4 or later. Supported dumps: `.gb`, `.gbc`, `.gba`, `.nes`, `.sfc`/`.smc`, `.nds`, `.z64`, `.min`, GameCube and Wii `.iso` or `.rvz`, decrypted 3DS `.3ds`/`.cci`, Wii U `.wua` and Switch `.nsp`/`.xci`. Retro Pocket recognizes them by their contents (each listed release has a known size and digest), so file names don't matter. See the README for controls, saves and details.

Each file was built from this release's commit on GitHub Actions and checked before publishing. The unit tests ran on each system, and each build was unpacked and run with its own Python. The checks covered the Game Boy Advance emulator running a test game, every emulator being found and built for the right processor, the library page opening in the system's web view with its fonts and no errors, and box art downloading over HTTPS. On Windows and macOS the emulators also started, and on macOS Apple's code signatures were verified. Each build was also updated in place from an older copy of itself.

## Included software

The Windows and macOS builds include these programs, each under its own licence, unchanged from their official releases (except melonDS, Azahar, Dolphin and, on Intel Macs, ParaLLEl N64, below). On Linux, `setup.sh` downloads the same libretro cores, melonDS, Azahar and Cemu.

| Program | In | Licence | Source |
| --- | --- | --- | --- |
| mGBA libretro core (libretro buildbot build) | Windows, macOS | MPL 2.0 | [libretro/mgba](https://github.com/libretro/mgba) |
| Gambatte libretro core | Windows, macOS | GPL 2.0 | [libretro/gambatte-libretro](https://github.com/libretro/gambatte-libretro) |
| gpSP libretro core | Windows, macOS | GPL 2.0 | [libretro/gpsp](https://github.com/libretro/gpsp) |
| Mesen libretro core | Windows, macOS | GPL 3.0 | [libretro/Mesen](https://github.com/libretro/Mesen) |
| Snes9x libretro core | Windows, macOS | Snes9x licence (non-commercial) | [libretro/snes9x](https://github.com/libretro/snes9x) |
| ParaLLEl N64 libretro core | Windows, macOS | GPL 2.0 | [libretro/parallel-n64](https://github.com/libretro/parallel-n64); for Intel Macs, built from [this commit](https://github.com/libretro/parallel-n64/tree/@PARALLEL_N64_COMMIT@) |
| melonDS 1.1 (Retro Pocket's build, below) | Windows, macOS | GPL 3.0 | [melonDS-emu/melonDS](https://github.com/melonDS-emu/melonDS) |
| DeSmuME 0.9.13 | Windows | GPL 2.0 | [TASEmulators/desmume](https://github.com/TASEmulators/desmume) |
| Mupen64Plus 2.6.0 | Windows | GPL 2.0 | [mupen64plus](https://github.com/mupen64plus) |
| ares v148 | macOS | ISC | [ares-emulator/ares](https://github.com/ares-emulator/ares) |
| Azahar 2127.0.1 (Retro Pocket's build, below) | Windows, macOS | GPL 2.0 or later | [azahar-emu/azahar](https://github.com/azahar-emu/azahar) |
| Dolphin 2609b (Retro Pocket's build, below) | Windows, macOS | GPL 2.0 or later | [dolphin-emu/dolphin](https://github.com/dolphin-emu/dolphin) |
| Cemu 2.6 | Windows, macOS | MPL 2.0 | [cemu-project/Cemu](https://github.com/cemu-project/Cemu) |
| CPython 3.12 (python-build-standalone) | Windows, macOS | PSF | [astral-sh/python-build-standalone](https://github.com/astral-sh/python-build-standalone) |
| pygame-ce @PYGAME_VERSION@ | all | LGPL 2.1 | [pygame-community/pygame-ce](https://github.com/pygame-community/pygame-ce) |
| pywebview @PYWEBVIEW_VERSION@, with Microsoft's WebView2 SDK libraries | all | BSD 3-Clause | [r0x0r/pywebview](https://github.com/r0x0r/pywebview) |
| bottle, proxy_tools, typing_extensions (used by pywebview) | all | MIT, MIT, PSF | [bottlepy/bottle](https://github.com/bottlepy/bottle), [jtushman/proxy_tools](https://github.com/jtushman/proxy_tools), [python/typing_extensions](https://github.com/python/typing_extensions) |
| cryptography @CRYPTOGRAPHY_VERSION@ (@INTELCRYPTOGRAPHY_VERSION@ on Intel Macs), with OpenSSL, for online rooms' encryption; cffi, pycparser | all | Apache 2.0 or BSD 3-Clause; Apache 2.0; MIT-0; BSD 3-Clause | [pyca/cryptography](https://github.com/pyca/cryptography), [openssl/openssl](https://github.com/openssl/openssl), [python-cffi/cffi](https://github.com/python-cffi/cffi), [eliben/pycparser](https://github.com/eliben/pycparser) |
| pythonnet @PYTHONNET_VERSION@, clr_loader | Windows | MIT, MIT | [pythonnet/pythonnet](https://github.com/pythonnet/pythonnet), [pythonnet/clr-loader](https://github.com/pythonnet/clr-loader) |
| PyObjC @PYOBJC_VERSION@ (core, Cocoa, Quartz, WebKit, Security, UniformTypeIdentifiers) | macOS | MIT | [ronaldoussoren/pyobjc](https://github.com/ronaldoussoren/pyobjc) |
| certifi | macOS | MPL 2.0 | [certifi/python-certifi](https://github.com/certifi/python-certifi) |
| Anton, Schibsted Grotesk and Azeret Mono fonts | all | SIL Open Font License 1.1 | [Google Fonts](https://fonts.google.com) (licences beside the fonts) |

Two changes. melonDS, Azahar and Dolphin are Retro Pocket's own builds of melonDS 1.1, Azahar 2127.0.1 and Dolphin 2609b, each from the emulator's official source with one small change ([melonDS's](https://github.com/bonquifo/retro-pocket/blob/melonds-1.1-rp1/tools/patches/melonds-1.1.patch), [Azahar's](https://github.com/bonquifo/retro-pocket/blob/azahar-2127.0.1-rp1/tools/patches/azahar-2127.0.1.patch), [Dolphin's](https://github.com/bonquifo/retro-pocket/blob/dolphin-2609b-rp1/tools/patches/dolphin-2609b.patch)): started by Retro Pocket for an online room, each hosts or joins the room's game by itself, and on a Mac Azahar also skips the warning it shows whenever another program starts it. They're published as [melonds-1.1-rp1](https://github.com/bonquifo/retro-pocket/releases/tag/melonds-1.1-rp1), [azahar-2127.0.1-rp1](https://github.com/bonquifo/retro-pocket/releases/tag/azahar-2127.0.1-rp1) and [dolphin-2609b-rp1](https://github.com/bonquifo/retro-pocket/releases/tag/dolphin-2609b-rp1), which say how they were built. And the Intel Mac app's ParaLLEl N64 is built by this release's workflow from the source linked above, unmodified, with exact floating-point maths: the libretro buildbot's Intel Mac build plays Nintendo 64 games a little differently from every other computer's, which put online games out of step.
