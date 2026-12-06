#!/usr/bin/env python3
"""Build Retro Pocket for Linux: a tarball to unpack and set up with the distribution's emulators.

    python tools/build_linux.py              # dist/Retro-Pocket-Linux.tar.gz

    retro-pocket/
      setup.sh            Python environment with pygame-ce, the libretro cores and AppImages
                          (tools/install_emulators.py); names missing emulator packages
      RetroPocket.sh      starts the library
      app.py ...          Retro Pocket, its catalogue, and the DeSmuME keyboard fix's source
      frontend/ui/catalog/ the library page (shown with the distribution's WebKitGTK, see setup.sh)
      net_shim.so         keeps the emulators' network play on this computer in online rooms
                          (netguard.py; built from net_shim.c when the build runs on Linux)
      roms/               put your game dumps here

Unlike the Windows and macOS builds this one carries neither emulators nor
its own Python: setup.sh downloads the emulators that run on any
distribution, and the distribution supplies the rest. Runs on any OS.
"""
import argparse
import io
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle  # noqa: E402

FOLDER = 'retro-pocket'
TAR_NAME = 'Retro-Pocket-Linux.tar.gz'
EXECUTABLE = {'setup.sh', 'RetroPocket.sh'}
EXTRA = ('ds_input_shim.c', 'net_shim.c', 'requirements.txt', 'setup.sh', 'RetroPocket.sh')
REQUIRED = ('app.py', 'updater.py', 'webui.py', 'build-info.json', 'catalog.json', 'ds_input_shim.c', 'net_shim.c',
            'netguard.py', 'requirements.txt', 'setup.sh', 'RetroPocket.sh', 'roms/README.txt',
            'tools/install_emulators.py', *(name for name, _ in bundle.page_files()))
OLDEST_GLIBC = (2, 17)  # The network helper loads into emulators on distributions this old


def _add(tar, name, data: bytes, mode):
    info = tarfile.TarInfo(f'{FOLDER}/{name}')
    info.size, info.mode, info.mtime = len(data), mode, int(time.time())
    tar.addfile(info, io.BytesIO(data))


def verify(path: Path, helper=False):
    with tarfile.open(path) as tar:
        members = {member.name[len(FOLDER) + 1:]: member for member in tar.getmembers()}
    problems = [f'missing {name}' for name in REQUIRED + (('net_shim.so',) if helper else ()) if name not in members]
    problems += [f'not executable: {name}' for name in EXECUTABLE if name in members and not members[name].mode & 0o111]
    problems += [f'Windows line endings would break {name}' for name in EXECUTABLE
                 if b'\r' in (bundle.ROOT / name).read_bytes()]
    if problems:
        raise ValueError(f'{path.name}:\n  ' + '\n  '.join(problems))


def network_helper(folder: Path) -> bytes:
    """net_shim.so, built from net_shim.c here (Linux, x86-64, with a C compiler), so players need none."""
    built = Path(folder) / 'net_shim.so'
    subprocess.run(['cc', '-shared', '-fPIC', '-O2', '-Wall', '-Werror', '-o', str(built),
                    str(bundle.ROOT / 'net_shim.c')], check=True)
    data = built.read_bytes()
    needs = max((tuple(map(int, found)) for found in re.findall(rb'GLIBC_(\d+)\.(\d+)', data)), default=(0, 0))
    if needs > OLDEST_GLIBC:
        raise ValueError(f'net_shim.so needs glibc {needs[0]}.{needs[1]}: it should load on {OLDEST_GLIBC}')
    return data


def build(output: Path, helper: bytes = None):
    output.mkdir(parents=True, exist_ok=True)
    path = output / TAR_NAME
    partial = path.with_name(path.name + '.part')
    with tarfile.open(partial, 'w:gz') as tar:
        for name, source in bundle.retro_pocket_files(exclude={'_win32.py'}, extra=EXTRA):
            _add(tar, name, source.read_bytes(), 0o755 if name in EXECUTABLE else 0o644)
        for name, source in bundle.page_files():
            _add(tar, name, source.read_bytes(), 0o644)
        # setup.sh installs the cores and AppImages with it, into emulators/.
        _add(tar, 'tools/install_emulators.py', (bundle.ROOT / 'tools' / 'install_emulators.py').read_bytes(), 0o644)
        _add(tar, 'build-info.json', bundle.build_info('linux', TAR_NAME), 0o644)
        _add(tar, 'roms/README.txt', bundle.ROMS_README.encode(), 0o644)
        if helper is not None:
            _add(tar, 'net_shim.so', helper, 0o644)
    verify(partial, helper=helper is not None)
    partial.replace(path)
    print(f'retro-pocket {bundle.version()} (Linux): {path} ({path.stat().st_size // 1024} KB, checked)')
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build the Linux tarball.')
    parser.add_argument('--output', type=Path, default=bundle.ROOT / 'dist')
    parser.add_argument('--without-network-helper', action='store_true',
                        help="leave out net_shim.so (players' computers then build it, with a C compiler)")
    args = parser.parse_args(argv)
    helper = None
    if not args.without_network_helper:
        if not sys.platform.startswith('linux'):
            parser.error('net_shim.so is built on Linux: run this there, or pass --without-network-helper')
        with tempfile.TemporaryDirectory() as folder:
            helper = network_helper(Path(folder))
    build(args.output.resolve(), helper)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
