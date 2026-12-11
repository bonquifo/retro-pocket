#!/usr/bin/env python3
"""Check a finished Retro Pocket build from the inside, with the build's own Python.

    <build's python> tools/verify_build.py --app-dir DIR --arch x86_64|arm64 [options]

DIR holds the build's app.py. The checks use the build's code, Python,
pygame-ce and emulators, as playing a game would:

  - Python runs as the expected CPU architecture, and imports the build's code
  - the catalogue loads; app.py starts and prints its help
  - pygame-ce opens a window (SDL's dummy driver, or a real one with --window)
    and draws the launch screen, with the logo as its icon
  - macOS: iconutil unpacks the app icon that Info.plist names
  - online rooms' encryption works with the build's own cryptography package
  - the mGBA core loads and emulates a test cartridge, and saves
  - each system's emulator is found and built for this CPU; DS, 3DS and (on
    Windows and macOS) GameCube/Wii use Retro Pocket's own builds
  - --network: box art downloads over HTTPS from each of its sources and matches
    its pinned digest
  - --run-emulators: the emulators start (from per-game copies, as Play makes
    them) and report their version or usage; on macOS, Apple's code
    signatures are checked too
  - --launcher PATH: the build's own launcher starts app.py (--help)
  - --check-ui: the library opens in Retro Pocket's window, drawn by the
    system's web view (hidden), loads its fonts and a picture the way covers
    are loaded, draws the library and reports no errors
  - --notarized (macOS): the app is notarized, with the ticket stapled, and
    Gatekeeper accepts it; Python, the mGBA core and each emulator are
    signed by the same Developer ID team, with the hardened runtime

Exits 1 if any check fails. CI runs it on every build (.github/workflows).
"""
import argparse
import importlib
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time
import traceback

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
# Systems whose emulator must be Retro Pocket's own build, which joins online rooms by itself
# (README: "Our builds of the emulators")
OUR_BUILDS = {'ds', '3ds', 'gc'}


def cpu():
    machine = platform.machine().lower()
    return {'amd64': 'x86_64', 'aarch64': 'arm64'}.get(machine, machine)


class Checks:
    def __init__(self):
        self.failed = []

    def run(self, name, check):
        try:
            detail = check()
        except Exception as exc:  # Every check reports; none stops the others.
            self.failed.append(name)
            print(f'FAIL {name}: {exc}')
            traceback.print_exc(limit=3)
            return None
        print(f'ok   {name}' + (f': {detail}' if detail else ''))
        return detail


def run_program(argv, expect, cwd=None, any_status=False, timeout=90):
    result = subprocess.run([str(a) for a in argv], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, errors='replace', timeout=timeout)
    output = (result.stdout + result.stderr).strip()
    if (result.returncode and not any_status) or expect.lower() not in output.lower() or not output:
        raise RuntimeError(f'exit {result.returncode}; output: {output[-600:]!r}')
    return output.splitlines()[0][:100] if output else ''


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--app-dir', type=Path, required=True, help="the build's folder holding app.py")
    parser.add_argument('--arch', choices=('x86_64', 'arm64'), required=True)
    parser.add_argument('--optional', action='append', default=[], choices=('ds', 'n64', '3ds', 'gc'),
                        help='a system whose emulator may be missing (Linux: Azahar is not packaged)')
    parser.add_argument('--network', action='store_true', help='also download one box art image')
    parser.add_argument('--run-emulators', action='store_true', help='also start each emulator')
    parser.add_argument('--window', action='store_true', help="open a real window, not SDL's dummy one")
    parser.add_argument('--launcher', type=Path, help="the build's launcher, run with --help")
    parser.add_argument('--check-ui', action='store_true',
                        help='also open the library page in a hidden web view window (needs a display)')
    parser.add_argument('--expect-version', help='the version the build must report')
    parser.add_argument('--notarized', action='store_true',
                        help='macOS: the app must be Developer ID-signed, notarized and stapled')
    args = parser.parse_args(argv)

    app_dir = args.app_dir.resolve()
    if not args.window:
        os.environ['SDL_VIDEODRIVER'] = 'dummy'
    os.environ['SDL_AUDIODRIVER'] = 'dummy'
    sys.path[:0] = [str(app_dir), str(TOOLS), str(REPO / 'tests')]
    scratch = Path(tempfile.mkdtemp(prefix='retro-pocket-check-'))
    checks = Checks()
    print(f'Checking {app_dir} with Python {platform.python_version()} at {sys.executable}')

    def python():
        if cpu() != args.arch:
            raise RuntimeError(f'Python runs as {cpu()}, expected {args.arch}')
        return f'{cpu()}, Python {platform.python_version()}'
    checks.run('python', python)

    def code():
        import compat
        if compat.APP_DIR != app_dir:
            raise RuntimeError(f'imported Retro Pocket from {compat.APP_DIR}, not the build')
        return 'Windows' if compat.WINDOWS else 'macOS' if compat.MACOS else 'Linux'
    checks.run('build code', code)

    def build_info():
        import compat
        import updater
        build = updater.installation()
        if build is None:
            raise RuntimeError(f'no usable {updater.BUILD_INFO}: this build could not update itself')
        expected = 'windows' if compat.WINDOWS else 'macos' if compat.MACOS else 'linux'
        if build.kind != expected:
            raise RuntimeError(f'the build says it is for {build.kind}, not {expected}')
        if args.expect_version and build.version != args.expect_version:
            raise RuntimeError(f'version {build.version}, expected {args.expect_version}')
        return f'{build.version}, updates from {build.repository} ({build.asset}), replaces {build.root.name}'
    checks.run('build info', build_info)

    def catalogue():
        from library import Library
        library = Library(root=scratch / 'data', rom_dir=scratch / 'roms')
        playable = sum(1 for game in library.games if 'unavailable' not in game)
        if playable < 50:
            raise RuntimeError(f'only {playable} playable games')
        return f'{len(library.games)} games, {playable} playable'
    checks.run('catalogue', catalogue)

    checks.run('app.py --help', lambda: run_program([sys.executable, app_dir / 'app.py', '--help'], 'usage'))
    if args.launcher:
        checks.run('launcher', lambda: run_program([args.launcher, '--help'], 'usage'))

    def window():
        import bundle
        import pygame as pg
        expected = bundle.pinned('pygame-ce')  # requirements.txt: what every build must carry
        if pg.version.ver != expected:
            raise RuntimeError(f'pygame-ce {pg.version.ver}, but requirements.txt pins {expected}')
        pg.display.init()
        pg.font.init()
        try:
            from launch_screen import LaunchScreen, window_icon
            from viewport import open_window
            window = open_window('Retro Pocket check', (320, 240))
            window.set_icon(window_icon())
            surface = window.get_surface()
            frame = LaunchScreen(surface.get_size(), '0.0.0').render({n: pg.font.Font(None, n) for n in (20, 40)},
                                                                     'Loading your games…')
            surface.blit(frame, (0, 0))
            window.flip()
            size, driver = surface.get_size(), pg.display.get_driver()
            window.destroy()
        finally:
            pg.quit()
        return f'pygame-ce {pg.version.ver}, SDL {".".join(map(str, pg.get_sdl_version()))}, {driver} {size}'
    checks.run('pygame window', window)

    def room_encryption():
        """A room's handshake and records, with the build's own cryptography (OpenSSL)."""
        import bundle
        import cryptography
        import room_crypto
        expected = bundle.pinned('cryptography', bundle.this_system())
        if cryptography.__version__ != expected:
            raise RuntimeError(f'cryptography {cryptography.__version__}, but requirements.txt pins {expected}')
        if not room_crypto.available():
            raise RuntimeError('room_crypto has no cryptography')
        key = room_crypto.new_room_key()
        client = room_crypto.Handshake(key, initiator=True)
        hub = room_crypto.Handshake(key, initiator=False)
        to_hub = hub.finish(client.hello)
        from_hub = client.finish(hub.hello)
        if to_hub.open(from_hub.seal(b'hello hub')) != b'hello hub' or from_hub.open(to_hub.seal(b'hi')) != b'hi':
            raise RuntimeError('a record did not come through')
        from cryptography.hazmat.backends.openssl import backend
        return f'cryptography {cryptography.__version__}, {backend.openssl_version_text()}'
    checks.run('room encryption', room_encryption)

    if args.check_ui:
        def library_page():
            import json
            data, roms = scratch / 'ui-data', scratch / 'ui-roms'
            roms.mkdir(parents=True)
            # The output goes to a file, not a pipe: the web view's own helper processes may keep a pipe
            # open after the app has finished. pywebview's log is kept, for a check that fails.
            log = scratch / 'ui-check.log'
            env = dict(os.environ, PYWEBVIEW_LOG='debug')
            with open(log, 'wb') as out:
                try:
                    result = subprocess.run([sys.executable, str(app_dir / 'app.py'), '--check-ui', '--data-dir',
                                             str(data), '--roms-dir', str(roms)], stdin=subprocess.DEVNULL,
                                            stdout=out, stderr=subprocess.STDOUT, env=env, timeout=240)
                    code = result.returncode
                except subprocess.TimeoutExpired:
                    code = 'none, still running after 240 s'
            output = log.read_text(encoding='utf-8', errors='replace').strip()
            line = next((line for line in output.splitlines() if line.startswith('UI check: {')), None)
            if code or line is None:
                raise RuntimeError(f'exit {code}; output:' + chr(10) + output[-6000:])
            report = json.loads(line[len('UI check: '):])
            fonts = ', '.join(sorted(report.get('fonts') or ()))
            cover = 'loaded' if report.get('cover') else 'not loaded'
            return (f"{report.get('games')} games ({report.get('listed')} shown), fonts {fonts}, a cover {cover}, "
                    f"{report.get('size')}, {str(report.get('agent'))[:90]}")
        checks.run('library page', library_page)

    if sys.platform == 'darwin':
        def app_icon():
            # macOS's own iconutil must be able to unpack the icon Info.plist names.
            import plistlib
            contents = app_dir.parents[1]  # <name>.app/Contents/Resources/app
            name = plistlib.loads((contents / 'Info.plist').read_bytes()).get('CFBundleIconFile')
            if not name:
                raise RuntimeError('Info.plist names no CFBundleIconFile')
            icon = contents / 'Resources' / (name if name.endswith('.icns') else f'{name}.icns')
            iconset = scratch / 'icon.iconset'
            result = subprocess.run(['/usr/bin/iconutil', '-c', 'iconset', str(icon), '-o', str(iconset)],
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
            images = sorted(path.name for path in iconset.glob('*.png'))
            if result.returncode or 'icon_512x512@2x.png' not in images:
                raise RuntimeError(f'iconutil: exit {result.returncode}, {images}; {result.stderr.strip()[-300:]}')
            return f'{icon.name}: {len(images)} images, up to 1024x1024'
        checks.run('app icon', app_icon)

    def mgba():
        from core import Core, locate_core
        from install_emulators import architectures
        from test_core import gba_rom
        path = locate_core()
        if args.arch not in architectures(path):
            raise RuntimeError(f'{path} is built for {sorted(architectures(path))}')
        core = Core(gba_rom(), path, scratch / 'saves')
        try:
            for _ in range(4):
                frame = core.run(set())
            if frame is None or frame[2][:3] != b'\xff\x00\x00':
                raise RuntimeError('the test cartridge did not draw its red pixel')
            core.save()
        finally:
            core.close()
        return f'{path}: {frame[0]}x{frame[1]} frames'
    checks.run('mGBA core', mgba)

    def n64_online():
        # Intel Macs' ParaLLEl N64 is built from source (install_emulators.PARALLEL_N64_COMMIT): the
        # buildbot's plays online games a little differently from every other computer's.
        import compat
        from core import locate_core
        from install_emulators import MARKER, PARALLEL_N64_COMMIT, PARALLEL_N64_RECIPE, architectures
        path = Path(locate_core(name='parallel_n64'))
        if args.arch not in architectures(path):
            raise RuntimeError(f'{path} is built for {sorted(architectures(path))}')
        if not (compat.MACOS and args.arch == 'x86_64'):
            return f'{path}'
        marker = path.parent / MARKER
        if not marker.is_file() or marker.read_text(encoding='ascii').strip() != PARALLEL_N64_RECIPE:
            raise RuntimeError(f'{path} is not the one built from source: Intel Macs would drift online')
        return f'{path}: built from commit {PARALLEL_N64_COMMIT[:7]}'
    checks.run('N64 online core', n64_online)

    programs = {}
    import compat
    systems = [('ds', 'ds'), ('n64', 'n64'), ('3ds', 'azahar_backend')]
    if compat.WINDOWS or compat.MACOS:  # Linux uses the distribution's Dolphin, not ours
        systems.append(('gc', 'dolphin_backend'))
    for system, module in systems:
        def find(system=system, module=module):
            from install_emulators import architectures
            import compat
            backend = importlib.import_module(module)
            try:
                program = backend._find_executable()
            except FileNotFoundError:
                if system in args.optional:
                    return 'not installed (optional here)'
                raise
            built_for = architectures(program)
            if built_for and args.arch not in built_for:
                raise RuntimeError(f'{program} is built for {sorted(built_for)}')
            ours = system in OUR_BUILDS
            if ours and not compat.our_build(program):  # README: "Our builds of the emulators"
                raise RuntimeError(f"{program} is not Retro Pocket's own build (no {compat.OUR_BUILD} beside it)")
            programs[system] = program
            return f'{program} ({", ".join(sorted(built_for)) or "script"}{", our build" if ours else ""})'
        checks.run(f'{system.upper()} emulator', find)

    if args.notarized:
        checks.run('Developer ID and notarization', lambda: notarization(app_dir, programs))

    if args.network:
        def box_art():
            import covers
            art = covers.BoxArt(scratch / 'covers')
            fetched, unreached = [], []
            for source in covers.ART_SOURCES:  # One picture from each place box art comes from
                game_id = next(g for g, entry in art.index.items() if entry['url'].startswith(source))
                for attempt in range(3):  # GameTDB takes seconds a picture, and now and then times out
                    try:
                        art._download(game_id)
                        break
                    except OSError as exc:
                        if attempt == 2:
                            if source == covers.ART_SOURCES[0]:  # Nearly every cover: it must download
                                raise RuntimeError(f'{game_id} from {source}, three tries: {exc}') from exc
                            # Some of GitHub's Linux machines can't reach GameTDB at all (it answers from home
                            # in seconds). The library draws such a game's cover until the server answers.
                            unreached.append(f'{source} not reached from here, three tries ({exc})')
                        else:
                            time.sleep(5)
                else:
                    continue
                path = art.path({'id': game_id})
                if path is None:
                    raise RuntimeError(f'{game_id}: the download did not match covers-index.json')
                fetched.append(f'{game_id} ({path.stat().st_size} bytes)')
            return '; '.join([', '.join(fetched) + ' over HTTPS, digests match', *unreached])
        checks.run('box art download', box_art)

    if args.run_emulators:
        run_emulators(checks, programs, scratch, args.arch)

    print('\nRESULT:', f'{len(checks.failed)} failed: {", ".join(checks.failed)}' if checks.failed
          else 'all checks passed')
    return 1 if checks.failed else 0


def notarization(app_dir: Path, programs):
    """What macOS checks before opening a download, and what tools/sign_macos.py promises."""
    from core import locate_core
    app = app_dir.parents[2]  # <name>.app/Contents/Resources/app
    if app.suffix != '.app':
        raise RuntimeError(f'{app} is not an app')
    run_program(['/usr/bin/codesign', '--verify', '--deep', '--strict', '--verbose=2', app],
                'satisfies its designated requirement')
    run_program(['/usr/bin/xcrun', 'stapler', 'validate', app], 'worked')
    result = subprocess.run(['/usr/sbin/spctl', '--assess', '--type', 'execute', '--verbose=4', str(app)],
                            capture_output=True, text=True)
    verdict = result.stdout + result.stderr
    source = next((line for line in verdict.splitlines() if line.startswith('source=')), 'no source')
    if result.returncode or 'accepted' not in verdict:
        raise RuntimeError(f'Gatekeeper rejects the app ({source})')
    if 'Notarized Developer ID' not in source and 'override=security disabled' not in verdict:
        raise RuntimeError(f'Gatekeeper accepts the app, but not as notarized ({source})')
    teams = {}
    for program in (Path(sys.executable), Path(locate_core()), *programs.values()):
        details = subprocess.run(['/usr/bin/codesign', '-d', '--verbose=2', str(program)],
                                 capture_output=True, text=True).stderr
        team = re.search(r'^TeamIdentifier=(\S+)', details, re.M)
        flags = re.search(r'flags=0x[0-9a-f]+\(([^)]*)\)', details)
        if not team or team.group(1) == 'not' or not flags or 'runtime' not in flags.group(1):
            raise RuntimeError(f'{program} is not Developer ID-signed with the hardened runtime')
        teams[program.name] = team.group(1)
    if len(set(teams.values())) != 1:
        raise RuntimeError(f'signed by different teams: {teams}')
    gatekeeper = source.split('=', 1)[-1] if 'source=' in source else 'Gatekeeper off here, ticket stapled'
    return f'{gatekeeper}; team {next(iter(teams.values()))}, hardened runtime: {", ".join(teams)}'


def run_emulators(checks, programs, scratch, arch):
    import compat

    if compat.MACOS:
        if 'ds' in programs:  # A per-game copy of melonDS.app, as Play makes it
            def melonds():
                import melonds_backend
                files, program = melonds_backend._program_files(programs['ds'])
                compat.private_install(files, scratch / 'melonds')
                return run_program([scratch / 'melonds' / program, '--help'], 'usage')
            checks.run('melonDS starts (per-game copy)', melonds)
        if 'n64' in programs:
            # It prints only its version, such as "v148".
            checks.run('ares starts', lambda: run_program(
                [programs['n64'], '--settings-file', scratch / 'ares-settings.bml', '--version'], ''))
        if '3ds' in programs:
            def azahar():  # A per-game copy of Azahar.app, as Play makes it, beside a "user" folder
                profile = scratch / 'azahar'
                (profile / 'user').mkdir(parents=True)
                bundle = compat.bundle_of(programs['3ds'])
                files, links = compat.bundle_files(bundle)
                compat.private_install(files, profile, links=links)
                # -v: Azahar's command-line check takes short options only (--version is the Qt window's).
                return run_program([profile / programs['3ds'].relative_to(bundle.parent), '-v'], 'azahar',
                                   cwd=profile)
            checks.run('Azahar starts (per-game copy)', azahar)

        def codesign(*arguments):
            result = subprocess.run(['/usr/bin/codesign', '--verify', *map(str, arguments)],
                                    capture_output=True, text=True)
            if result.returncode:
                raise RuntimeError(f'{arguments[-1]}: {(result.stdout + result.stderr).strip()[-800:]}')

        def signatures():
            checked = []
            for program in programs.values():
                target = compat.bundle_of(program) or program
                codesign('--deep', '--strict', target)
                checked.append(target.name)
            if arch == 'arm64':  # Apple Silicon runs only signed code; Intel code may be unsigned
                from core import locate_core
                for target in (Path(sys.executable), Path(locate_core())):
                    codesign(target)
                    checked.append(target.name)
            return ', '.join(checked)
        checks.run('code signatures', signatures)
    elif compat.WINDOWS:
        if 'n64' in programs:
            checks.run('Mupen64Plus starts', lambda: run_program([programs['n64'], '--help'], 'usage',
                                                                 any_status=True))
        if '3ds' in programs:
            def azahar():  # A per-game copy, as Play makes it (portable mode)
                import azahar_backend
                profile = scratch / 'azahar'
                (profile / 'user').mkdir(parents=True)
                compat.private_install(azahar_backend._program_files(programs['3ds']), profile)
                return run_program([profile / programs['3ds'].name, '-v'], 'azahar')
            checks.run('Azahar starts (per-game copy)', azahar)


if __name__ == '__main__':
    raise SystemExit(main())
