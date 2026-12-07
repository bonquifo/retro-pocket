#!/usr/bin/env python3
"""Install the emulators Retro Pocket uses into emulators/ beside app.py.

Each archive is an official release, pinned by URL, size and SHA-256, and
unpacked into its own folder; melonDS, Azahar and Dolphin are Retro Pocket's
own builds of their releases (README: "Our builds of the emulators"). The libretro cores (mGBA, Gambatte, gpSP,
Mesen, Snes9x, ParaLLEl N64) come from the libretro buildbot's current builds
(they have no pinned releases), so each is checked to be a library for this
computer and its SHA-256 is printed. Run it again to repair or update;
installed packages whose archive digest is unchanged are skipped.

Archives are zip files, 7-Zip files (unpacked with the system's tar), disk
images (macOS, attached read-only with hdiutil) or single AppImage programs
(Linux). On Linux, GameCube and Wii games use the
distribution's or Flathub's Dolphin; see README.md.

Only emulators are installed. ROMs, BIOS and firmware files and console keys
are never downloaded. Usage (setup.cmd, setup.command and setup.sh run it):

    python tools/install_emulators.py              # everything for this computer
    python tools/install_emulators.py desmume      # one package
    python tools/install_emulators.py --mgba-core /path/to/mgba_libretro.dll
"""
import argparse
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path, PurePosixPath
import platform
import posixpath
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EMULATORS = ROOT / 'emulators'
MARKER = '.retro-pocket-package'
AGENT = {'User-Agent': 'retro-pocket-setup'}
BUILDBOT = 'https://buildbot.libretro.com/nightly'
GITHUB = 'https://github.com'


@dataclass(frozen=True)
class Package:
    what: str
    url: str
    sha256: str | None  # None: an unpinned nightly build, checked by its contents instead
    size: int | None
    check: str          # The program or library, relative to the package folder
    arch: str | None = None  # The architecture check's library must contain
    kind: str = 'zip'   # zip, 7z, dmg, file (the download is the program itself, such as an AppImage),
    #                     or source (pinned source code, built here: build_parallel_n64)
    fallback: 'Package | None' = None  # Installed instead when this computer can't build the source
    built: str | None = None  # Source: a SHA-256 of what's built and how, which names the install (installed_id)


# libretro cores from the buildbot: name -> what it plays.
CORES = {
    'mgba': 'mGBA libretro core (Game Boy, Game Boy Color, Game Boy Advance)',
    'gambatte': 'Gambatte libretro core (Game Boy link cable play)',
    'gpsp': 'gpSP libretro core (Game Boy Advance link cable play)',
    'mesen': 'Mesen libretro core (NES)',
    'snes9x': 'Snes9x libretro core (Super NES)',
    'parallel_n64': 'ParaLLEl N64 libretro core (Nintendo 64 online play)',
}
_CORE_PATHS = {  # platform: (buildbot folder, library suffix, architecture)
    'windows-x86_64': ('windows/x86_64', 'dll', 'x86_64'),
    'macos-arm64': ('apple/osx/arm64', 'dylib', 'arm64'),
    'macos-x86_64': ('apple/osx/x86_64', 'dylib', 'x86_64'),
    'linux-x86_64': ('linux/x86_64', 'so', 'x86_64'),
}


def _cores(platform):
    folder, suffix, arch = _CORE_PATHS[platform]
    return {name: Package(what, f'{BUILDBOT}/{folder}/latest/{name}_libretro.{suffix}.zip', None, None,
                          f'{name}_libretro.{suffix}', arch) for name, what in CORES.items()}


# ParaLLEl N64 for Intel Macs is built here from a pinned commit. The buildbot's Intel Mac build
# (-Ofast, with its compiler's idea of fast floating point) plays N64 games a little differently
# from every other build, so in online rooms Intel Macs drifted from Apple Silicon Macs and PCs.
# Built from the same source with exact floating point, it plays them the same as the Windows,
# Linux and Apple Silicon builds. (The newest commits don't build on macOS: this one is the
# buildbot's own Mac build of 2026-12-03.) Its recompiler needs nasm, also built here from its
# release source. Building needs Xcode's command line tools (`xcode-select --install`); without
# them setup installs the buildbot's build, and Retro Pocket's own builds refuse to build.
PARALLEL_N64_COMMIT = 'd5b5819be86e1cb25622672730bf2105ae7a6f73'
PARALLEL_N64_LIBRARY = 'parallel_n64_libretro.dylib'
PARALLEL_N64_MAKE = [
    'platform=osx', 'ARCH=x86_64', 'arch=intel',
    'CPUOPTS=-O3 -DNDEBUG -flto -ffp-contract=off',  # Exact floating point: not the Makefile's -Ofast
    'MINVERSION=-mmacosx-version-min=10.15',          # As the Intel app (build_macos.py)
    f'GIT_VERSION=" {PARALLEL_N64_COMMIT[:7]}"',      # Its version, as the buildbot's says it
]
NASM = ('https://www.nasm.us/pub/nasm/releasebuilds/2.16.03/nasm-2.16.03.tar.xz', 1032388,
        '1412a1c760bbd05db026b6c0d1657affd6631cd0a63cddb6f73cc6d4aa616148')  # As Debian's nasm_2.16.03.orig
PARALLEL_N64_RECIPE = hashlib.sha256('\n'.join([PARALLEL_N64_COMMIT, *PARALLEL_N64_MAKE, NASM[2]]).encode()).hexdigest()
BUILT = ROOT / 'build' / 'cache' / 'built'  # Built programs, kept for the next setup or build


def _parallel_n64_intel():
    return Package(
        'ParaLLEl N64 libretro core (Nintendo 64 online play), built here from source',
        f'{GITHUB}/libretro/parallel-n64/archive/{PARALLEL_N64_COMMIT}.tar.gz',
        'b432f7025f8bd4121b69450545b047bb819d7e2d69bc9c80c7f6c8a5f12e9bc6', 7848364,
        PARALLEL_N64_LIBRARY, 'x86_64', kind='source', fallback=_cores('macos-x86_64')['parallel_n64'],
        built=PARALLEL_N64_RECIPE)


def installed_id(package, digest=None):
    """What names an installed package (its marker): how a source package was built, else the archive's SHA-256."""
    return package.built or package.sha256 or digest


def _mgba(url, check, arch):  # Kept for --mgba-core and older callers
    return Package(CORES['mgba'], url, None, None, check, arch)


# Retro Pocket's own builds of Dolphin 2609b and Azahar 2127.0.1, which also join rooms by themselves
# (dolphin.yml, azahar.yml), packaged the same way as melonDS below
_DOLPHIN = f'{GITHUB}/bonquifo/retro-pocket/releases/download/dolphin-2609b-rp1'
_CEMU = f'{GITHUB}/cemu-project/Cemu/releases/download/v2.6'
# Retro Pocket's own build of melonDS 1.1, which hosts or joins a room by itself (README: "Our builds
# of the emulators"; .github/workflows/melonds.yml): the same layout as melonDS's own packages, with
# its licence and RETRO-POCKET-BUILD.txt beside the program
_MELONDS = f'{GITHUB}/bonquifo/retro-pocket/releases/download/melonds-1.1-rp1'
_AZAHAR = f'{GITHUB}/bonquifo/retro-pocket/releases/download/azahar-2127.0.1-rp1'

_WINDOWS = {
    **_cores('windows-x86_64'),
    'desmume': Package(
        'DeSmuME 0.9.13 (Nintendo DS, used when melonDS is missing)',
        f'{GITHUB}/TASEmulators/desmume/releases/download/release_0_9_13/desmume-0.9.13-win64.zip',
        'cbf710b8e6b29f0904e289a9b9a895548a2d7c7af5a3145c8279b97a69a09276', 6086795,
        'DeSmuME_0.9.13_x64.exe'),
    'melonds': Package(
        "melonDS 1.1, Retro Pocket's build (Nintendo DS, with local wireless play)",
        f'{_MELONDS}/melonDS-1.1-rp-windows-x86_64.zip',
        '1b34bd44d51ca12a8a300e2377f27c29b24d24b1f8f523049871aee7d57b1ca3', 17788022, 'melonDS.exe'),
    'mupen64plus': Package(
        'Mupen64Plus 2.6.0 (Nintendo 64)',
        f'{GITHUB}/mupen64plus/mupen64plus-core/releases/download/2.6.0/mupen64plus-bundle-win64-2.6.0.zip',
        '8292c68d6ffc3428d4181ac09b1368ef2adb2cc568325545aac78cb6c1e66e21', 2721037,
        'mupen64plus-ui-console.exe'),
    'azahar': Package(
        "Azahar 2127.0.1, Retro Pocket's build (Nintendo 3DS)", f'{_AZAHAR}/azahar-windows-msvc-2127.0.1-rp.zip',
        '58f4fbf4c66aadc66ab70fd9b2dd19fe571b6bb00476f49f1709b95085afe279', 55253993,
        'azahar.exe'),
    'dolphin': Package(
        "Dolphin 2609b, Retro Pocket's build (GameCube, Wii)", f'{_DOLPHIN}/dolphin-2609b-rp-windows-x64.zip',
        '74094db13970eb22e11a9c083fcf4c94eb53685d2827573d6b333cfe0ce62904', 25626241,
        'Dolphin.exe'),
    'cemu': Package(
        'Cemu 2.6 (Wii U)', f'{_CEMU}/cemu-2.6-windows-x64.zip',
        'a6bcc2bc42a362d10213819948f3152fae7d47f70067f25939b51d3ddcfb0896', 26374093, 'Cemu.exe'),
}

# melonDS, ares and Dolphin publish universal builds (Apple Silicon and Intel
# in one program); the cores and Azahar come in one build per architecture.
# Cemu is Intel-only: Apple Silicon Macs run it with Rosetta.
_MACOS_SHARED = {
    'melonds': Package(
        "melonDS 1.1, Retro Pocket's build (Nintendo DS)", f'{_MELONDS}/melonDS-1.1-rp-macOS-universal.zip',
        '06eaa871ec622e6f1d835c919f38f76d6f426026fdd5500bbe2ffa1eaba614f9', 24047697,
        'melonDS.app/Contents/MacOS/melonDS'),
    'ares': Package(
        'ares v148 (Nintendo 64)',
        f'{GITHUB}/ares-emulator/ares/releases/download/v148/ares-macos-universal.zip',
        '1ae232ab6de341210f171f51d84b311527eb1399060706589334a8a7de136bb0', 79914130,
        'ares.app/Contents/MacOS/ares'),
    'dolphin': Package(
        "Dolphin 2609b, Retro Pocket's build (GameCube, Wii)", f'{_DOLPHIN}/dolphin-2609b-rp-macos-universal.zip',
        'f242ff4a4b4318bb500ffaf3d4600afecdddbafa0ddcd4361e95deffc4a4b2e7', 44546126,
        'Dolphin.app/Contents/MacOS/Dolphin'),
    'cemu': Package(
        'Cemu 2.6 (Wii U; Intel, with Rosetta on Apple Silicon)', f'{_CEMU}/cemu-2.6-macos-12-x64.dmg',
        '698c4b298f94983e4d6c30e9687ba8ff05094dd3930837c5104cddc0b0a49e4e', 36588188,
        'Cemu.app/Contents/MacOS/Cemu', kind='dmg'),
}
_AZAHAR_MACOS = f'{_AZAHAR}/azahar-macos-{{}}-2127.0.1-rp.zip'
_MACOS_ARM64 = {
    **_cores('macos-arm64'),
    **_MACOS_SHARED,
    'azahar': Package(
        "Azahar 2127.0.1, Retro Pocket's build (Nintendo 3DS, macOS 13.4 or later)", _AZAHAR_MACOS.format('arm64'),
        'f48322f220593dfe74aa90e5c93c640f05527b969ae2c8129232193bbb0a9791', 71944607,
        'Azahar.app/Contents/MacOS/azahar', 'arm64'),
}
_MACOS_X86_64 = {
    **_cores('macos-x86_64'),
    'parallel_n64': _parallel_n64_intel(),
    **_MACOS_SHARED,
    'azahar': Package(
        "Azahar 2127.0.1, Retro Pocket's build (Nintendo 3DS, macOS 13.4 or later)", _AZAHAR_MACOS.format('x86_64'),
        'b5bafc4002c478720af09173f42e6fde4a671796a3cd511e9fd59fb89c4338c0', 59537707,
        'Azahar.app/Contents/MacOS/azahar', 'x86_64'),
}
# Linux: the cores, and AppImages that run on any current distribution.
# DeSmuME and Mupen64Plus still come from the distribution (setup.sh says which).
_LINUX = {
    **_cores('linux-x86_64'),
    'melonds': Package(
        "melonDS 1.1, Retro Pocket's build (Nintendo DS, with local wireless play)",
        f'{_MELONDS}/melonDS-1.1-rp-appimage-x86_64.zip',
        '9995303c57ac149d78d956b3d9116ce89ce77f5684a71354e491d1b36404aca9', 34296307,
        'melonDS-x86_64.AppImage', 'x86_64'),
    'azahar': Package(
        "Azahar 2127.0.1, Retro Pocket's build (Nintendo 3DS)", f'{_AZAHAR}/azahar-linux-appimage-2127.0.1-rp.zip',
        'a59a3b9068bdbae6f2c0e36f223c8c409d3c37501b4006ae4abff80e84e2d6fb', 134762183,
        'azahar.AppImage', 'x86_64'),
    'cemu': Package(
        'Cemu 2.6 (Wii U)', f'{_CEMU}/Cemu-2.6-x86_64.AppImage',
        '0c20c4aeb800bb13d9bab9474ef45a6f8fcde6402cad9b32ac2a1bbd03186313', 61423960,
        'Cemu.AppImage', 'x86_64', kind='file'),
}
PLATFORMS = {'windows-x86_64': _WINDOWS, 'macos-arm64': _MACOS_ARM64, 'macos-x86_64': _MACOS_X86_64,
             'linux-x86_64': _LINUX}


def host_platform():
    """This computer's package set, or None (no builds for it)."""
    machine = platform.machine().lower()
    if sys.platform == 'win32' and machine in ('amd64', 'x86_64'):
        return 'windows-x86_64'
    if sys.platform == 'darwin':
        return 'macos-arm64' if machine == 'arm64' else 'macos-x86_64'
    if sys.platform.startswith('linux') and machine in ('amd64', 'x86_64'):
        return 'linux-x86_64'
    return None


# ----- Downloads -------------------------------------------------------------

def _https():
    try:  # Python on macOS doesn't use the system's certificate store.
        import certifi
        import ssl
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return None


def download(url, size, target, sha256=None, attempts=3):
    """Fetch ``url`` into ``target``; check its size and SHA-256 when pinned. Returns the SHA-256.

    A dropped connection or short download is retried a few times, waiting longer each time.
    """
    for attempt in range(1, attempts + 1):
        try:
            return _download(url, size, target, sha256)
        except (OSError, ValueError) as exc:
            if attempt == attempts:
                raise
            print(f'  {url}: {exc}; trying again', file=sys.stderr)
            time.sleep(5 * attempt)


def _download(url, size, target, sha256):
    limit = (size or 512 * 1024 * 1024) + 1
    digest = hashlib.sha256()
    received = 0
    request = urllib.request.Request(url, headers=AGENT)
    with urllib.request.urlopen(request, timeout=60, context=_https()) as response, open(target, 'wb') as output:
        while chunk := response.read(1024 * 1024):
            received += len(chunk)
            if received > limit:
                raise ValueError(f'{url} is larger than expected')
            digest.update(chunk)
            output.write(chunk)
    if size is not None and received != size:
        raise ValueError(f'{url}: expected {size} bytes, received {received}')
    if sha256 is not None and digest.hexdigest() != sha256:
        raise ValueError(f'{url}: SHA-256 {digest.hexdigest()} does not match the pinned {sha256}')
    return digest.hexdigest()


def cached(url, size, sha256, cache: Path):
    """A pinned download kept in ``cache`` (checked again on reuse); unpinned files are fetched anew."""
    cache.mkdir(parents=True, exist_ok=True)
    name = url.rsplit('/', 1)[-1]
    path = cache / (name if sha256 else f'{hashlib.sha256(url.encode()).hexdigest()[:12]}-{name}')
    if sha256 and path.is_file():
        if path.stat().st_size == size and hashlib.sha256(path.read_bytes()).hexdigest() == sha256:
            return path, sha256
    partial = path.with_name(path.name + '.part')
    digest = download(url, size, partial, sha256)
    os.replace(partial, path)
    return path, digest


# ----- Archives --------------------------------------------------------------

@dataclass
class Entry:
    path: PurePosixPath   # Inside the package folder
    mode: int             # Permission bits
    link: str | None      # Symlink target, or None for a file
    info: zipfile.ZipInfo | None  # None for a link restored by relink_frameworks()


def relink_frameworks(result):
    """Restore the symlinks of macOS frameworks that were zipped as copies.

    A framework keeps its files in Versions/A, with Versions/Current -> A and
    each top-level item (the library, Resources) -> Versions/Current/<item>.
    Zipping without keeping symlinks (as Azahar's macOS release does) turns
    those links into duplicate copies, which code-signature checks reject.
    Copies identical to what they stand for (size and CRC) become links again.
    """
    frameworks = {}
    for entry in result:
        for index, part in enumerate(entry.path.parts):
            if part.endswith('.framework'):
                frameworks.setdefault(PurePosixPath(*entry.path.parts[:index + 1]), []).append(entry)
                break

    def same(a, b):
        return a.link is None and b.link is None and (a.info.CRC, a.info.file_size) == (b.info.CRC, b.info.file_size)

    dropped, restored = set(), []
    for framework, members in frameworks.items():
        inside = {entry.path.relative_to(framework).as_posix(): entry for entry in members}
        versions = {name.split('/')[1] for name in inside if name.startswith('Versions/') and name.count('/') >= 2}
        if 'Current' not in versions or len(versions - {'Current'}) != 1 or any(e.link for e in members):
            continue  # Not flattened, or not a layout this understands: leave it alone
        version = (versions - {'Current'}).pop()
        real = {name[len(f'Versions/{version}/'):]: entry for name, entry in inside.items()
                if name.startswith(f'Versions/{version}/')}
        current = {name[len('Versions/Current/'):]: entry for name, entry in inside.items()
                   if name.startswith('Versions/Current/')}
        top = {name: entry for name, entry in inside.items() if not name.startswith('Versions/')}
        if (current.keys() != real.keys() or not all(same(entry, real[name]) for name, entry in current.items())
                or not all(name in real and same(entry, real[name]) for name, entry in top.items())):
            continue
        dropped |= {id(entry) for entry in (*current.values(), *top.values())}
        restored.append(Entry(framework / 'Versions' / 'Current', 0o755, version, None))
        restored += [Entry(framework / item, 0o755, f'Versions/Current/{item}', None)
                     for item in sorted({name.split('/')[0] for name in top})]
    return [entry for entry in result if id(entry) not in dropped] + restored


def entries(archive: zipfile.ZipFile):
    """Archive members with the single top-level folder removed (unless it is an .app); unsafe names refused."""
    infos = [info for info in archive.infolist() if not info.is_dir()]
    paths = [PurePosixPath(info.filename.replace('\\', '/')) for info in infos]
    for path in paths:
        if path.is_absolute() or '..' in path.parts or ':' in str(path):
            raise ValueError(f'Unsafe path in archive: {path}')
    tops = {path.parts[0] for path in paths}
    strip = (len(tops) == 1 and all(len(path.parts) > 1 for path in paths)
             and not next(iter(tops)).endswith('.app'))
    result = []
    for info, path in zip(infos, paths):
        unix = info.external_attr >> 16 if info.create_system == 3 else 0
        link = None
        if stat.S_ISLNK(unix):
            link = archive.read(info).decode('utf-8')
            if link.startswith('/') or '\\' in link:
                raise ValueError(f'Unsafe link in archive: {path} -> {link}')
        mode = stat.S_IMODE(unix) or 0o644
        result.append(Entry(PurePosixPath(*path.parts[1:]) if strip else path, mode, link, info))
    result = relink_frameworks(result)
    for entry in result:  # A link must stay inside the package.
        if entry.link and '..' in PurePosixPath(posixpath.normpath(str(entry.path.parent / entry.link))).parts:
            raise ValueError(f'Link leaves the package: {entry.path} -> {entry.link}')
    return result


def extract(archive_path: Path, target: Path):
    with zipfile.ZipFile(archive_path) as archive:
        for entry in entries(archive):
            destination = target.joinpath(*entry.path.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if entry.link is not None:
                os.symlink(entry.link, destination)  # macOS app bundles use relative links
                continue
            with archive.open(entry.info) as source, open(destination, 'wb') as output:
                shutil.copyfileobj(source, output)
            if os.name != 'nt':
                destination.chmod(entry.mode)


def _system_tar():
    """A tar that reads 7-Zip archives: Windows' own bsdtar, else bsdtar or 7-Zip on PATH."""
    if os.name == 'nt':
        system = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'tar.exe'
        if system.is_file():
            return [str(system), '-xf']
    for name, arguments in (('bsdtar', ['-xf']), ('7zz', ['x', '-y']), ('7z', ['x', '-y'])):
        found = shutil.which(name)
        if found:
            return [found, *arguments]
    raise ValueError('unpacking a 7-Zip archive needs bsdtar (libarchive) or 7-Zip')


def _lift_single_folder(target: Path):
    """Move the contents of an archive's single top-level folder up into ``target``."""
    children = list(target.iterdir())
    if len(children) == 1 and children[0].is_dir() and not children[0].name.endswith('.app'):
        inner = children[0].rename(target / '.lift')
        for child in inner.iterdir():
            child.rename(target / child.name)
        inner.rmdir()


def _check_inside(target: Path):
    """No unpacked file may be a link that leaves the package."""
    root = target.resolve()
    for path in target.rglob('*'):
        if path.is_symlink():
            if os.readlink(path).startswith('/') or not path.resolve().is_relative_to(root):
                raise ValueError(f'Link leaves the package: {path.relative_to(target)}')


def extract_7z(archive_path: Path, target: Path):
    target.mkdir(parents=True)
    tool = _system_tar()
    if 'x' in tool[1:2]:  # 7-Zip: 7z x -y -o<dir> archive
        command = [*tool, f'-o{target}', str(archive_path)]
    else:
        command = [*tool, str(archive_path), '-C', str(target)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=600)
    if result.returncode:
        raise ValueError(f'could not unpack {archive_path.name}: {(result.stderr or result.stdout).strip()[-300:]}')
    _check_inside(target)
    _lift_single_folder(target)


def extract_dmg(archive_path: Path, target: Path):
    """Copy the apps on a macOS disk image (attached read-only, then detached)."""
    if sys.platform != 'darwin':
        raise ValueError(f'{archive_path.name} is a macOS disk image; unpack it on a Mac')
    target.mkdir(parents=True)
    mount = Path(tempfile.mkdtemp(prefix='.dmg-', dir=target.parent))
    attach = subprocess.run(['hdiutil', 'attach', '-nobrowse', '-readonly', '-noautoopen', '-mountpoint',
                             str(mount), str(archive_path)], input='Y\n', capture_output=True, text=True, timeout=300)
    if attach.returncode:
        mount.rmdir()
        raise ValueError(f'hdiutil could not attach {archive_path.name}: {attach.stderr.strip()[-300:]}')
    try:
        apps = [path for path in mount.iterdir() if path.suffix == '.app' and not path.is_symlink()]
        if not apps:
            raise ValueError(f'{archive_path.name} holds no app')
        for app in apps:
            subprocess.run(['ditto', str(app), str(target / app.name)], check=True, timeout=600)
    finally:
        detach = subprocess.run(['hdiutil', 'detach', str(mount)], capture_output=True, timeout=120)
        if detach.returncode:
            subprocess.run(['hdiutil', 'detach', '-force', str(mount)], capture_output=True, timeout=120)
        try:
            mount.rmdir()
        except OSError:
            pass
    _check_inside(target)


def developer_tools():
    """Whether Xcode's command line tools are here (asked without the dialog that offers them)."""
    if sys.platform != 'darwin':
        return False
    try:
        return subprocess.run(['xcode-select', '-p'], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _untar(archive_path: Path, target: Path):
    """A source archive's single top-level folder, unpacked under ``target``."""
    import tarfile
    with tarfile.open(archive_path) as archive:
        archive.extractall(target, filter='data')  # No links or paths that leave ``target``
    folders = [path for path in target.iterdir() if path.is_dir()]
    if len(folders) != 1:
        raise ValueError(f'{archive_path.name} holds no single source folder')
    return folders[0]


def _run(command, cwd, what):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=3600)
    if result.returncode:
        raise ValueError(f'{what} failed: {(result.stderr or result.stdout).strip()[-2000:]}')


def build_parallel_n64(archive_path: Path, target: Path):
    """ParaLLEl N64 for Intel Macs, built from its pinned source archive into the new folder ``target``
    (see PARALLEL_N64_COMMIT). The result is kept in build/cache/built for the next time."""
    kept = BUILT / f'parallel_n64-x86_64-{PARALLEL_N64_RECIPE[:16]}' / PARALLEL_N64_LIBRARY
    if not kept.is_file():
        if not developer_tools():
            raise ValueError("building ParaLLEl N64 for Intel Macs needs Xcode's command line tools "
                             '(xcode-select --install)')
        BUILT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.parallel_n64-', dir=BUILT) as work:
            work = Path(work)
            nasm_archive, _ = cached(*NASM, BUILT.parent)
            nasm = _untar(nasm_archive, work / 'nasm')
            print('parallel_n64: building nasm (the recompiler\'s assembler)')
            _run(['./configure'], nasm, 'configuring nasm')
            _run(['make', f'-j{os.cpu_count() or 2}', 'nasm'], nasm, 'building nasm')
            source = _untar(archive_path, work / 'source')
            command = ['make', f'-j{os.cpu_count() or 2}', *PARALLEL_N64_MAKE, f'NASM={nasm / "nasm"}']
            if platform.machine().lower() == 'arm64':  # On Apple Silicon: built for Intel all the same
                sdk = subprocess.run(['xcrun', '--sdk', 'macosx', '--show-sdk-path'], capture_output=True,
                                     text=True, timeout=60).stdout.strip()
                command += ['CROSS_COMPILE=1', 'LIBRETRO_APPLE_PLATFORM=x86_64-apple-macos10.15',
                            f'LIBRETRO_APPLE_ISYSROOT={sdk}']
            print(f'parallel_n64: building commit {PARALLEL_N64_COMMIT[:7]} (a few minutes)')
            _run(command, source, 'building ParaLLEl N64')
            library = source / PARALLEL_N64_LIBRARY
            if 'x86_64' not in architectures(library):
                raise ValueError(f'the built {PARALLEL_N64_LIBRARY} is not for Intel Macs')
            kept.parent.mkdir(parents=True, exist_ok=True)
            partial = kept.with_name(kept.name + '.part')
            shutil.copyfile(library, partial)
            os.replace(partial, kept)
    target.mkdir(parents=True)
    shutil.copyfile(kept, target / PARALLEL_N64_LIBRARY)
    (target / PARALLEL_N64_LIBRARY).chmod(0o755)


def unpack(archive_path: Path, package: Package, target: Path):
    """Unpack a downloaded package into the new folder ``target``."""
    if package.kind == 'source':
        if package.check != PARALLEL_N64_LIBRARY:
            raise ValueError(f'no way to build {package.check} from source')
        build_parallel_n64(archive_path, target)
    elif package.kind == 'zip':
        extract(archive_path, target)
    elif package.kind == '7z':
        extract_7z(archive_path, target)
    elif package.kind == 'dmg':
        extract_dmg(archive_path, target)
    elif package.kind == 'file':
        target.mkdir(parents=True)
        shutil.copyfile(archive_path, target / package.check)
        (target / package.check).chmod(0o755)
    else:
        raise ValueError(f'unknown package kind {package.kind}')


def files(folder: Path):
    """(relative POSIX path, path, mode, link target or None) for everything in an unpacked package."""
    for path in sorted(folder.rglob('*')):
        relative = path.relative_to(folder).as_posix()
        if path.is_symlink():
            yield relative, path, 0o755, os.readlink(path)
        elif path.is_file():
            mode = stat.S_IMODE(path.stat().st_mode) if os.name != 'nt' else (
                0o755 if path.suffix in ('.exe', '.dll', '.AppImage') else 0o644)
            yield relative, path, mode, None


# ----- Checks ----------------------------------------------------------------

_MACHO_CPUS = {0x01000007: 'x86_64', 0x0100000c: 'arm64'}


def architectures(path):
    """The CPU architectures in a Windows (PE) or macOS (Mach-O) program or library."""
    with open(path, 'rb') as file:
        return header_architectures(file.read(4096))


def header_architectures(header: bytes):
    """architectures() for the first bytes of a file."""
    if len(header) < 8:
        return set()
    if header[:2] == b'MZ' and len(header) >= 0x40:
        offset, = struct.unpack_from('<I', header, 0x3C)
        if offset + 6 <= len(header) and header[offset:offset + 4] == b'PE\0\0':
            machine, = struct.unpack_from('<H', header, offset + 4)
            return {{0x8664: 'x86_64', 0xAA64: 'arm64'}.get(machine, hex(machine))}
        return set()
    magic, = struct.unpack_from('>I', header, 0)
    if magic in (0xcafebabe, 0xcafebabf):  # Universal: one slice per architecture
        count, = struct.unpack_from('>I', header, 4)
        size = 20 if magic == 0xcafebabe else 32
        cpus = [struct.unpack_from('>I', header, 8 + i * size)[0] for i in range(min(count, 8))]
        return {_MACHO_CPUS.get(cpu, hex(cpu)) for cpu in cpus}
    if header[:4] in (b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe'):
        cpu, = struct.unpack_from('<I', header, 4)
        return {_MACHO_CPUS.get(cpu, hex(cpu))}
    if header[:4] == b'\x7fELF' and len(header) >= 20:  # Linux
        machine, = struct.unpack_from('<H' if header[5] == 1 else '>H', header, 18)
        return {{0x3E: 'x86_64', 0xB7: 'arm64'}.get(machine, hex(machine))}
    return set()


# ----- Installing ------------------------------------------------------------

def install(name, package, force=False):
    if package.kind == 'source' and package.fallback is not None and not developer_tools():
        print(f"{name}: Xcode's command line tools aren't installed (xcode-select --install), so this is the "
              f"buildbot's build: online, its Nintendo 64 games drift from other computers'", file=sys.stderr)
        package = package.fallback
    target = EMULATORS / name
    marker = target / MARKER
    if not force and marker.is_file() and (target / package.check).is_file() and (
            package.sha256 is None or marker.read_text(encoding='ascii').strip() == installed_id(package)):
        update = ' (--force downloads the current build)' if package.sha256 is None else ''
        print(f'{name}: already installed ({package.what}){update}')
        return target
    EMULATORS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f'.{name}-', dir=EMULATORS) as scratch:
        scratch = Path(scratch)
        archive_path = scratch / f'download.{package.kind}'
        print(f'{name}: downloading {package.what}')
        digest = download(package.url, package.size, archive_path, package.sha256)
        unpacked = scratch / name
        unpack(archive_path, package, unpacked)
        program = unpacked / package.check
        if not program.is_file():
            raise ValueError(f'{name}: the archive has no {package.check}')
        if package.arch and package.arch not in architectures(program):
            raise ValueError(f'{name}: {package.check} is not built for {package.arch}')
        (unpacked / MARKER).write_text(installed_id(package, digest), encoding='ascii')
        replace(unpacked, target)
    if not package.sha256:
        print(f'{name}: SHA-256 of the archive is {digest} (unpinned nightly build)')
    print(f'{name}: installed in {target}')
    return target


def replace(new, target):
    """Swap in a fresh folder, keeping the old one until the new one is in place."""
    old = target.with_name(f'.{target.name}.old')
    if old.exists():
        shutil.rmtree(old)
    if target.exists():
        target.rename(old)
    try:
        new.rename(target)
    except OSError:
        if old.exists():
            old.rename(target)
        raise
    if old.exists():
        shutil.rmtree(old, ignore_errors=True)


def install_local_core(path, package):
    """Use a libretro core already on this computer (--mgba-core)."""
    path = Path(path).expanduser().resolve()
    if not path.is_file() or package.arch not in architectures(path):
        raise ValueError(f'{path} is not an mGBA core for this computer ({package.arch})')
    target = EMULATORS / 'mgba' / package.check
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target)
    print(f'mgba: copied {path} to {target}')


def main(argv=None):
    host = host_platform()
    choices = PLATFORMS.get(host, {})
    parser = argparse.ArgumentParser(description='Install Retro Pocket\'s emulators into emulators/')
    parser.add_argument('packages', nargs='*', metavar='package',
                        help=f'what to install (default: all of {", ".join(choices) or "none here"})')
    parser.add_argument('--force', action='store_true', help='download again even if installed')
    parser.add_argument('--mgba-core', help='use this mGBA libretro core instead of downloading one')
    args = parser.parse_args(argv)
    if host is None:
        print('There are no emulator packages for this computer; see README.md for what to install.',
              file=sys.stderr)
        return 2
    unknown = [name for name in args.packages if name not in choices]
    if unknown:
        parser.error(f'unknown package {", ".join(unknown)}; choose from {", ".join(choices)}')
    failed = []
    for name in args.packages or list(choices):
        try:
            if name == 'mgba' and args.mgba_core:
                install_local_core(args.mgba_core, choices[name])
            else:
                install(name, choices[name], args.force)
        except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
            print(f'{name}: FAILED: {exc}', file=sys.stderr)
            failed.append(name)
    if failed:
        print(f'Not installed: {", ".join(failed)}', file=sys.stderr)
        return 1
    extra = ('Dolphin (GameCube, Wii) and Mupen64Plus (Nintendo 64) come from your distribution'
             if host.startswith('linux') else 'Switch and Pokemon mini emulators are not installed automatically')
    print(f'Done. {extra}; see README.md.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
