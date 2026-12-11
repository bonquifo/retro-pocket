#!/usr/bin/env python3
"""Build Retro Pocket's macOS apps: one for Apple Silicon Macs, one for Intel Macs.

    python tools/build_macos.py                 # both, into dist/
    python tools/build_macos.py --arch arm64    # Apple Silicon only (or x86_64: Intel)

Runs on macOS, Windows or Linux: every part is downloaded (pinned by size and
SHA-256, except the mGBA core's nightly build) and written straight into a zip
that keeps Unix permissions and symlinks, so the app works once unzipped on a
Mac. Each app is self-contained:

    Retro Pocket (Apple Silicon).app/Contents/
      Info.plist
      MacOS/RetroPocket          launcher script (the app's executable)
      MacOS/python3.12           relocatable CPython for this architecture
      Resources/RetroPocket.icns the app icon (tools/app_icon.py)
      Resources/python/          its standard library, pygame-ce, pywebview (with PyObjC) and certifi
      Resources/app/             Retro Pocket, with its library page in frontend/ui/catalog
                                 and its emulators in emulators/

As built here, nothing in the app is signed by a developer, so macOS asks
before the first start (see README.md). tools/sign_macos.py then signs it
with a Developer ID and has Apple notarize it, as CI does when the
repository has the signing secrets.
Downloads are cached in build/cache/.
"""
import argparse
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import plistlib
import posixpath
import stat
import struct
import sys
import tarfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app_icon  # noqa: E402
import bundle  # noqa: E402
from bundle import CACHE, ROOT, add_python_file  # noqa: E402
import install_emulators as emulators  # noqa: E402

AppZip = bundle.Archive

_PBS = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261124/'
PYTHON = {
    'arm64': (_PBS + 'cpython-3.12.16%2B20261124-aarch64-apple-darwin-install_only.tar.gz', 25399370,
              '431b99a9c2cdd37ad9b06e425be0e520d2dbce0552abe454257abef592fe3634'),
    'x86_64': (_PBS + 'cpython-3.12.16%2B20261124-x86_64-apple-darwin-install_only.tar.gz', 25113881,
               'ccce24cfd3f56f62561d2c9480fcc567ca3a9bac68450cd73e11aeb631befa1f'),
}
# Python packages, at the versions requirements.txt pins (resolved on PyPI at
# build time): a universal wheel if there is one, else one for the app's architecture.
WHEELS = [('pygame-ce', ['*-cp312-cp312-macosx_*_universal2.whl', '*-cp312-cp312-macosx_*_{arch}.whl']),
          ('certifi', ['*-py3-none-any.whl']), *bundle.WEBVIEW_WHEELS,
          # pywebview shows the library page in macOS's WebKit through PyObjC.
          *((name, ['*-cp312-cp312-macosx_*_universal2.whl', '*-cp312-cp312-macosx_*_{arch}.whl', '*-none-any.whl'])
            for name in ('pyobjc-core', 'pyobjc-framework-Cocoa', 'pyobjc-framework-Quartz', 'pyobjc-framework-WebKit',
                         'pyobjc-framework-Security', 'pyobjc-framework-UniformTypeIdentifiers')),
          # Online rooms' encryption: cryptography (OpenSSL), with cffi's backend. Intel Macs get an older
          # cryptography (requirements.txt), whose wheel is universal.
          ('cryptography', ['*-cp311-abi3-macosx_*_universal2.whl', '*-cp311-abi3-macosx_*_{arch}.whl']),
          ('cffi', ['*-cp312-cp312-macosx_*_universal2.whl', '*-cp312-cp312-macosx_*_{arch}.whl']),
          ('pycparser', ['*-py3-none-any.whl'])]


@dataclass(frozen=True)
class Target:
    arch: str
    label: str          # In the app's name
    slug: str           # In the zip's name
    minimum: str        # LSMinimumSystemVersion: what Python and pygame-ce need
    packages: str       # install_emulators platform


TARGETS = {
    'arm64': Target('arm64', 'Apple Silicon', 'Apple-Silicon', '11.0', 'macos-arm64'),
    'x86_64': Target('x86_64', 'Intel', 'Intel', '10.15', 'macos-x86_64'),
}

APP_EXCLUDE = {'_win32.py'}  # Windows only
# Parts of the standalone Python the app doesn't use. MacOS/python3.12 has
# libpython built in, and no extension module links the separate library.
PYTHON_EXCLUDE = ('bin/', 'include/', 'share/', 'lib/libpython3.12.dylib', 'lib/pkgconfig/',
                  'lib/python3.12/config-3.12-darwin/', 'lib/python3.12/test/', 'lib/python3.12/idlelib/',
                  'lib/python3.12/turtledemo/', 'lib/python3.12/ensurepip/_bundled/',
                  'lib/python3.12/site-packages/pip/', 'lib/python3.12/site-packages/pip-')
SITE_PACKAGES = 'Contents/Resources/python/lib/python3.12/site-packages/'
ICON = 'Contents/Resources/RetroPocket.icns'

LAUNCHER = r'''#!/bin/sh
# Retro Pocket for macOS ({label}): starts the game library with the Python
# inside this app. Built by tools/build_macos.py.
CONTENTS="$(cd "$(dirname "$0")/.." && pwd -P)"
APP="$(dirname "$CONTENTS")"
RESOURCES="$CONTENTS/Resources"

alert() {{
  /usr/bin/osascript -e 'on run argv' -e 'display alert "Retro Pocket" message (item 1 of argv) as critical' \
    -e 'end run' "$1" >/dev/null 2>&1
}}

ARM64_MAC="$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null || echo 0)"
if [ "{arch}" = arm64 ] && [ "$ARM64_MAC" != 1 ]; then
  alert "This is Retro Pocket for Apple Silicon Macs. On this Mac, use Retro Pocket (Intel)."
  exit 1
fi
if [ "{arch}" = x86_64 ] && [ "$ARM64_MAC" = 1 ] && ! /usr/bin/arch -x86_64 /usr/bin/true 2>/dev/null; then
  alert "This is Retro Pocket for Intel Macs, which needs Rosetta on this Mac. Use Retro Pocket (Apple Silicon), or install Rosetta: in Terminal, run  softwareupdate --install-rosetta"
  exit 1
fi

# A browser or AirDrop marks downloads as quarantined, and macOS would ask
# again for each program inside. Once the app itself has been allowed to open,
# lift the mark from what it contains.
/usr/bin/xattr -dr com.apple.quarantine "$APP" 2>/dev/null

export PYTHONHOME="$RESOURCES/python"
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export SSL_CERT_FILE="$RESOURCES/python/lib/python3.12/site-packages/certifi/cacert.pem"
export RETRO_POCKET_WINDOWLESS=1
# Game dumps go in ~/Retro Pocket/roms unless RETRO_POCKET_ROMS says otherwise.
RETRO_POCKET_ROMS="${{RETRO_POCKET_ROMS:-$HOME/Retro Pocket/roms}}"
export RETRO_POCKET_ROMS
/bin/mkdir -p "$RETRO_POCKET_ROMS" 2>/dev/null

# Finder on old macOS versions adds a -psn_ argument; drop it.
for argument in "$@"; do
  shift
  case "$argument" in -psn_*) ;; *) set -- "$@" "$argument" ;; esac
done
exec "$CONTENTS/MacOS/python3.12" "$RESOURCES/app/app.py" "$@"
'''


def add_python(out: AppZip, archive: Path):
    """The standalone CPython: its program in MacOS/, everything else in Resources/python/."""
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            path = PurePosixPath(member.name)
            if path.parts[0] != 'python' or member.isdir():
                continue
            relative = str(PurePosixPath(*path.parts[1:]))
            if relative == 'bin/python3.12':
                out.file('Contents/MacOS/python3.12', tar.extractfile(member).read(), 0o755)
                continue
            if relative.startswith(PYTHON_EXCLUDE) or '/__pycache__/' in f'/{relative}':
                continue
            name = f'Contents/Resources/python/{relative}'
            if member.issym():
                out.link(name, member.linkname)
            elif member.isfile() or member.islnk():
                add_python_file(out, name, tar.extractfile(member).read(), stat.S_IMODE(member.mode) or 0o644)


def add_retro_pocket(out: AppZip):
    for name, path in bundle.retro_pocket_files(exclude=APP_EXCLUDE):
        add_python_file(out, f'Contents/Resources/app/{name}', path.read_bytes())
    for name, path in bundle.page_files():
        out.file(f'Contents/Resources/app/{name}', path.read_bytes())


def info_plist(target: Target):
    release = bundle.updater.parse_version(bundle.version())
    return plistlib.dumps({
        'CFBundleName': 'Retro Pocket',
        'CFBundleDisplayName': 'Retro Pocket',
        'CFBundleIdentifier': 'local.retropocket.RetroPocket',
        'CFBundleExecutable': 'RetroPocket',
        'CFBundleIconFile': 'RetroPocket',  # Resources/RetroPocket.icns
        'CFBundlePackageType': 'APPL',
        'CFBundleInfoDictionaryVersion': '6.0',
        'CFBundleShortVersionString': '.'.join(map(str, release[:3])),
        'CFBundleVersion': '.'.join(map(str, release)),  # 1.2.3.4: four commits after 1.2.3
        'LSMinimumSystemVersion': target.minimum,
        'LSArchitecturePriority': [target.arch],
        'LSApplicationCategoryType': 'public.app-category.games',
        'NSHighResolutionCapable': True,
        # What macOS shows when it asks whether Retro Pocket may reach the home network (rooms there)
        'NSLocalNetworkUsageDescription': 'Retro Pocket connects to your friends when you play together on the '
                                          'same network.',
        'NSHumanReadableCopyright': 'Retro Pocket. Emulators are their authors\' work, under their own licences.',
    })


# Emulators published for Intel only; Apple Silicon Macs run them with Rosetta.
ROSETTA = ('Contents/Resources/app/emulators/cemu/',)
REQUIRED = {  # path in the app: must be executable
    'Contents/Info.plist': False, 'Contents/MacOS/RetroPocket': True, 'Contents/MacOS/python3.12': True,
    'Contents/Resources/python/lib/python3.12/os.py': False,
    SITE_PACKAGES + 'pygame/__init__.py': False, SITE_PACKAGES + 'certifi/cacert.pem': False,
    'Contents/Resources/app/app.py': False, 'Contents/Resources/app/catalog.json': False,
    'Contents/Resources/app/updater.py': False, 'Contents/Resources/app/build-info.json': False,
    'Contents/Resources/app/webui.py': False, ICON: False,
    **{f'Contents/Resources/app/{name}': False for name, _ in bundle.page_files()},
    **{SITE_PACKAGES + name: False for name in (
        'webview/__init__.py', 'webview/platforms/cocoa.py', 'proxy_tools/__init__.py', 'bottle.py',
        'typing_extensions.py', 'objc/__init__.py', 'AppKit/__init__.py', 'Foundation/__init__.py',
        'WebKit/__init__.py', 'Quartz/__init__.py', 'Security/__init__.py', 'UniformTypeIdentifiers/__init__.py',
        'PyObjCTools/AppHelper.py', 'cryptography/__init__.py', 'cryptography/hazmat/bindings/_rust.abi3.so',
        '_cffi_backend.cpython-312-darwin.so')},
}


def zip_name(target):
    return f'Retro-Pocket-macOS-{target.slug}.zip'


def _slices(data: bytes):
    """(architecture, signed) for each slice of a Mach-O file; [] for anything else."""
    cpus = {0x01000007: 'x86_64', 0x0100000c: 'arm64'}
    magic, = struct.unpack_from('>I', data, 0)
    if magic in (0xcafebabe, 0xcafebabf):
        count, = struct.unpack_from('>I', data, 4)
        if not 0 < count < 10:
            return []
        size = 20 if magic == 0xcafebabe else 32
        offsets = [struct.unpack_from('>Q' if size == 32 else '>I', data, 8 + i * size + 8)[0] for i in range(count)]
        return [s for offset in offsets for s in _slices(data[offset:])]
    if data[:4] not in (b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe'):
        return []
    cpu, _, _, ncmds = struct.unpack_from('<IIII', data, 4)
    position, signed = (32 if data[:4] == b'\xcf\xfa\xed\xfe' else 28), False
    for _ in range(ncmds):
        command, size = struct.unpack_from('<II', data, position)
        signed |= command == 0x1d  # LC_CODE_SIGNATURE
        position += size
    return [(cpus.get(cpu, hex(cpu)), signed)]


def verify(zip_path: Path, target: Target):
    """Check the app as a Mac will see it once unzipped; raises ValueError with every problem found."""
    problems = []
    with zipfile.ZipFile(zip_path) as archive:
        infos = {info.filename: info for info in archive.infolist()}
        app = next(iter(infos)).split('/')[0]
        modes = {name[len(app) + 1:]: info.external_attr >> 16 for name, info in infos.items()}
        for name, executable in REQUIRED.items():
            if name not in modes:
                problems.append(f'missing {name}')
            elif executable and not modes[name] & 0o111:
                problems.append(f'not executable: {name}')
        names = set(modes)
        folders = {str(PurePosixPath(name).parents[i]) for name in names for i in range(len(PurePosixPath(name).parts))}
        links = {name: archive.read(f'{app}/{name}').decode() for name, mode in modes.items() if stat.S_ISLNK(mode)}

        def resolve(path, depth=0):
            parts = PurePosixPath(path).parts
            for index in range(1, len(parts) + 1):
                prefix = '/'.join(parts[:index])
                if prefix in links and depth < 10:
                    base = posixpath.normpath(posixpath.join(posixpath.dirname(prefix), links[prefix]))
                    return resolve('/'.join((base, *parts[index:])), depth + 1)
            return path
        problems += [f'broken link: {name}' for name in links if resolve(name) not in names | folders]
        if ICON in names:
            try:
                if 'ic10' not in {kind for kind, _ in app_icon.read_icns(archive.read(f'{app}/{ICON}'))}:
                    problems.append('app icon without its 1024-pixel image')
            except ValueError as error:
                problems.append(f'damaged app icon: {error}')
        for name, mode in modes.items():
            info = infos[f'{app}/{name}']
            if stat.S_ISLNK(mode) or info.file_size < 64:
                continue
            with archive.open(info) as file:
                if file.read(4) not in (b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf', b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe'):
                    continue
            every = _slices(archive.read(info))
            slices = [s for s in every if s[0] == target.arch]
            if not slices and name.startswith(ROSETTA) and any(s[0] == 'x86_64' for s in every):
                continue  # Intel-only emulators run with Rosetta on Apple Silicon.
            if not slices:
                problems.append(f'no {target.arch} code: {name}')
            elif target.arch == 'arm64' and not slices[0][1]:
                problems.append(f'unsigned arm64 code (Apple Silicon refuses it): {name}')
            elif '/MacOS/' in f'/{name}' and not mode & 0o111:
                problems.append(f'program not executable: {name}')
    if problems:
        raise ValueError(f'{zip_path.name}:\n  ' + '\n  '.join(problems[:20]))


def build(target: Target, output: Path):
    app = f'Retro Pocket ({target.label}).app'
    zip_path = output / zip_name(target)
    output.mkdir(parents=True, exist_ok=True)
    print(f'{app} {bundle.version()}:')
    url, size, sha256 = PYTHON[target.arch]
    python, _ = emulators.cached(url, size, sha256, CACHE)
    system = {'sys_platform': 'darwin', 'platform_machine': target.arch}  # For the pins that differ between Macs
    wheels = [emulators.cached(*bundle.pypi_wheel(package, [p.format(arch=target.arch) for p in patterns], system),
                               CACHE)[0] for package, patterns in WHEELS]
    sources = [(emulators.cached(*bundle.pypi_source(package), CACHE)[0], packages)
               for package, packages in bundle.WEBVIEW_SOURCES]
    partial = zip_path.with_name(zip_path.name + '.part')
    out = AppZip(partial, app)
    try:
        out.file('Contents/Info.plist', info_plist(target))
        out.file('Contents/PkgInfo', b'APPL????')
        out.file(ICON, app_icon.icns())
        out.file('Contents/MacOS/RetroPocket', LAUNCHER.format(arch=target.arch, label=target.label).encode(), 0o755)
        add_python(out, python)
        for wheel in wheels:
            bundle.add_wheel(out, wheel, SITE_PACKAGES, bundle.PYGAME_EXCLUDE)
        for source, packages in sources:
            bundle.add_source_package(out, source, SITE_PACKAGES, packages)
        add_retro_pocket(out)
        out.file('Contents/Resources/app/build-info.json', bundle.build_info('macos', zip_name(target)))
        bundle.add_emulators(out, target.packages, 'Contents/Resources/app/emulators')
    finally:
        out.close()
    verify(partial, target)
    partial.replace(zip_path)
    print(f'  {zip_path} ({zip_path.stat().st_size // (1024 * 1024)} MB, {len(out.names)} files, checked)')
    return zip_path


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build the macOS apps (Apple Silicon and Intel).')
    parser.add_argument('--arch', choices=[*TARGETS, 'both'], default='both')
    parser.add_argument('--output', type=Path, default=ROOT / 'dist')
    args = parser.parse_args(argv)
    targets = list(TARGETS.values()) if args.arch == 'both' else [TARGETS[args.arch]]
    for target in targets:
        build(target, args.output.resolve())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
