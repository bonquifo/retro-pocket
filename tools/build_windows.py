#!/usr/bin/env python3
"""Build Retro Pocket for Windows: one folder with everything in it, zipped.

    python tools/build_windows.py            # dist/Retro-Pocket-Windows.zip

Runs on any OS. Every part is downloaded (pinned by size and SHA-256, except
the mGBA core's nightly build) and written straight into the zip:

    Retro Pocket/
      Retro Pocket.cmd     starts the library (no console window)
      app.py ...           Retro Pocket and its catalogue
      frontend/ui/catalog/ the library page (shown in Edge WebView2, which Windows 10 and 11 have)
      python/              relocatable CPython 3.12 with pygame-ce and pywebview
      emulators/           libretro cores, melonDS, DeSmuME, Mupen64Plus, Azahar, Dolphin, Cemu
      roms/                put your game dumps here

Unzip it anywhere and double-click "Retro Pocket.cmd": no Python, setup or
administrator rights needed. Downloads are cached in build/cache/.
"""
import argparse
from pathlib import Path, PurePosixPath
import struct
import sys
import tarfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle  # noqa: E402
import install_emulators as emulators  # noqa: E402

FOLDER = 'Retro Pocket'
ZIP_NAME = 'Retro-Pocket-Windows.zip'
PYTHON = ('https://github.com/astral-sh/python-build-standalone/releases/download/20261124/'
          'cpython-3.12.16%2B20261124-x86_64-pc-windows-msvc-install_only.tar.gz', 47497711,
          '8152ff5b6c6c044ddbbaa3531dda59cb9ce5bd6cb670d4c9ac2e3ab91afa8778')
# Python packages, at the versions requirements.txt pins (resolved on PyPI at build time).
# pywebview reaches WebView2 through pythonnet, which loads .NET with clr_loader (cffi).
# Online rooms' encryption comes from cryptography (OpenSSL), which needs cffi's backend too.
WHEELS = [('pygame-ce', ['*-cp312-cp312-win_amd64.whl']), *bundle.WEBVIEW_WHEELS,
          ('pythonnet', ['*-none-any.whl']), ('clr_loader', ['*-py3-none-any.whl']),
          ('cffi', ['*-cp312-cp312-win_amd64.whl']), ('pycparser', ['*-py3-none-any.whl']),
          ('cryptography', ['*-cp311-abi3-win_amd64.whl'])]
SYSTEM = {'sys_platform': 'win32', 'platform_machine': 'AMD64'}  # For the pins that differ between systems
SITE_PACKAGES = 'python/Lib/site-packages/'
# Parts of the standalone Python Retro Pocket doesn't use.
PYTHON_EXCLUDE = ('include/', 'libs/', 'Scripts/', 'tcl/', 'Lib/test/', 'Lib/idlelib/', 'Lib/turtledemo/',
                  'Lib/tkinter/', 'Lib/ensurepip/_bundled/', 'Lib/site-packages/pip/', 'Lib/site-packages/pip-')
LAUNCHER = ('@echo off\r\n'
            'rem Start Retro Pocket without a console window. Options are passed on (see app.py --help).\r\n'
            'start "" "%~dp0python\\pythonw.exe" "%~dp0app.py" %*\r\n')
# pywebview looks for its WebView2 loader for every kind of Windows when it loads, and uses this one's.
OTHER_WINDOWS = tuple(SITE_PACKAGES + f'webview/lib/runtimes/{kind}/' for kind in ('win-arm64', 'win-x86'))
REQUIRED = ('Retro Pocket.cmd', 'app.py', '_win32.py', 'updater.py', 'webui.py', 'build-info.json', 'catalog.json',
            'python/python.exe', 'python/pythonw.exe',
            'python/Lib/os.py', SITE_PACKAGES + 'pygame/__init__.py', 'roms/README.txt',
            *(name for name, _ in bundle.page_files()),
            SITE_PACKAGES + 'webview/__init__.py', SITE_PACKAGES + 'webview/platforms/edgechromium.py',
            SITE_PACKAGES + 'webview/lib/runtimes/win-x64/native/WebView2Loader.dll',
            SITE_PACKAGES + 'webview/lib/Microsoft.Web.WebView2.WinForms.dll',
            SITE_PACKAGES + 'proxy_tools/__init__.py', SITE_PACKAGES + 'bottle.py',
            SITE_PACKAGES + 'typing_extensions.py', SITE_PACKAGES + 'pythonnet/runtime/Python.Runtime.dll',
            SITE_PACKAGES + 'clr_loader/ffi/dlls/amd64/ClrLoader.dll', SITE_PACKAGES + 'pycparser/__init__.py',
            SITE_PACKAGES + '_cffi_backend.cp312-win_amd64.pyd', SITE_PACKAGES + 'cryptography/__init__.py',
            SITE_PACKAGES + 'cryptography/hazmat/bindings/_rust.pyd',
            *(f'emulators/{name}/{package.check}' for name, package in emulators.PLATFORMS['windows-x86_64'].items()))


def add_python(out: bundle.Archive, archive: Path):
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            path = PurePosixPath(member.name)
            if path.parts[0] != 'python' or member.isdir():
                continue
            relative = str(PurePosixPath(*path.parts[1:]))
            if relative.startswith(PYTHON_EXCLUDE) or '/__pycache__/' in f'/{relative}':
                continue
            if member.isfile() or member.islnk():
                bundle.add_python_file(out, f'python/{relative}', tar.extractfile(member).read())


def _pe_machine(header: bytes):
    if header[:2] != b'MZ' or len(header) < 0x40:
        return None
    offset, = struct.unpack_from('<I', header, 0x3C)
    if offset + 6 > len(header) or header[offset:offset + 4] != b'PE\0\0':
        return None
    return struct.unpack_from('<H', header, offset + 4)[0]


def _dotnet(header: bytes):
    """Whether a Windows library is a .NET assembly (it has a CLR header): .NET runs it on any processor."""
    offset, = struct.unpack_from('<I', header, 0x3C)
    optional = offset + 24
    if optional + 2 > len(header):
        return False
    magic, = struct.unpack_from('<H', header, optional)
    directories = optional + {0x10b: 96, 0x20b: 112}.get(magic, len(header))
    if directories + 15 * 8 > len(header):
        return False
    rva, size = struct.unpack_from('<II', header, directories + 14 * 8)  # The CLR runtime header
    return bool(rva and size)


def verify(zip_path: Path):
    """Everything is in place, and every program and library is 64-bit x86 Windows code."""
    problems = []
    with zipfile.ZipFile(zip_path) as archive:
        names = {info.filename[len(FOLDER) + 1:]: info for info in archive.infolist()}
        for name, info in names.items():
            if name.lower().endswith(('.exe', '.dll', '.pyd')):
                with archive.open(info) as file:
                    header = file.read(4096)
                machine = _pe_machine(header)
                if machine is None:
                    problems.append(f'not a Windows binary: {name}')
                elif machine != 0x8664 and not _dotnet(header) and not name.startswith(OTHER_WINDOWS):
                    problems.append(f'not a 64-bit x86 Windows binary: {name}')
        problems += [f'missing {name}' for name in REQUIRED if name not in names]
    if problems:
        raise ValueError(f'{zip_path.name}:\n  ' + '\n  '.join(problems[:40]))


def build(output: Path):
    output.mkdir(parents=True, exist_ok=True)
    zip_path = output / ZIP_NAME
    print(f'{FOLDER} {bundle.version()} (Windows):')
    python, _ = emulators.cached(*PYTHON, bundle.CACHE)
    wheels = [emulators.cached(*bundle.pypi_wheel(package, patterns, SYSTEM), bundle.CACHE)[0]
              for package, patterns in WHEELS]
    sources = [(emulators.cached(*bundle.pypi_source(package), bundle.CACHE)[0], packages)
               for package, packages in bundle.WEBVIEW_SOURCES]
    partial = zip_path.with_name(zip_path.name + '.part')
    out = bundle.Archive(partial, FOLDER)
    try:
        out.file('Retro Pocket.cmd', LAUNCHER.encode())
        out.file('build-info.json', bundle.build_info('windows', ZIP_NAME))
        out.file('roms/README.txt', bundle.ROMS_README.replace('\n', '\r\n').encode())
        for name, path in bundle.retro_pocket_files():
            bundle.add_python_file(out, name, path.read_bytes())
        for name, path in bundle.page_files():
            out.file(name, path.read_bytes())
        add_python(out, python)
        for wheel in wheels:
            bundle.add_wheel(out, wheel, SITE_PACKAGES, bundle.PYGAME_EXCLUDE)
        for source, packages in sources:
            bundle.add_source_package(out, source, SITE_PACKAGES, packages)
        bundle.add_emulators(out, 'windows-x86_64', 'emulators')
    finally:
        out.close()
    verify(partial)
    partial.replace(zip_path)
    print(f'  {zip_path} ({zip_path.stat().st_size // (1024 * 1024)} MB, {len(out.names)} files, checked)')
    return zip_path


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build the self-contained Windows version.')
    parser.add_argument('--output', type=Path, default=bundle.ROOT / 'dist')
    build(parser.parse_args(argv).output.resolve())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
