#!/usr/bin/env python3
"""Turn a checked build into the installer people double-click.

    python tools/build_installers.py dist/Retro-Pocket-Windows.zip              # ...-Windows-Setup.exe
    python tools/build_installers.py dist/Retro-Pocket-macOS-Intel.zip          # ...-macOS-Intel.dmg
    python tools/build_installers.py dist/Retro-Pocket-Linux.tar.gz             # ...-Linux.run

The installer holds the same files as the archive, which stays in releases:
installed copies update from it (updater.py). The Windows installer needs
Inno Setup 6 and the Mac disk image needs macOS; the Linux one builds anywhere.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle  # noqa: E402
import updater  # noqa: E402

TOOLS = bundle.ROOT / 'tools'


def inno_compiler():
    found = shutil.which('iscc')
    for base in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
        folder = os.environ.get(base)
        for sub in ('Inno Setup 6', 'Programs/Inno Setup 6'):
            if not found and folder and (Path(folder) / sub / 'ISCC.exe').is_file():
                found = str(Path(folder) / sub / 'ISCC.exe')
    if not found:
        raise SystemExit('Inno Setup 6 is needed: https://jrsoftware.org/isdl.php')
    return found


def windows(archive: Path, work: Path):
    updater._unzip(archive, work)
    source = work / 'Retro Pocket'
    # A release version is 1.2.0; a development build's 1.2.0-3-gabc1234 is fine for Inno too.
    subprocess.run([inno_compiler(), '/Qp', f'/DSource={source}', f'/DVersion={bundle.version()}',
                    f'/O{archive.parent}', str(TOOLS / 'installer.iss')], check=True)
    return archive.parent / 'Retro-Pocket-Windows-Setup.exe'


def macos(archive: Path, work: Path):
    # ditto, not zipfile: it keeps the app's links, permissions and signatures.
    subprocess.run(['/usr/bin/ditto', '-x', '-k', str(archive), str(work)], check=True)
    (work / 'Applications').symlink_to('/Applications')
    output = archive.with_suffix('.dmg')
    create = ['/usr/bin/hdiutil', 'create', '-volname', 'Retro Pocket', '-srcfolder', str(work),
              '-format', 'UDZO', '-ov', str(output)]
    # "Resource busy" happens while macOS still scans what was just unpacked: try again.
    for _ in range(5):
        if not subprocess.run(create).returncode:
            return output
        time.sleep(15)
    subprocess.run(create, check=True)
    return output


def linux(archive: Path, work: Path):
    output = archive.parent / 'Retro-Pocket-Linux.run'
    stub = (TOOLS / 'linux_installer.sh').read_bytes().replace(b'\r\n', b'\n')
    output.write_bytes(stub + archive.read_bytes())
    output.chmod(0o755)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build the installer for one build.')
    parser.add_argument('archive', type=Path)
    archive = parser.parse_args(argv).archive.resolve()
    make = linux if archive.name.endswith('.tar.gz') else macos if 'macOS' in archive.name else windows
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        output = make(archive, Path(work))
    print(f'{output} ({output.stat().st_size // 1024} KB)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
