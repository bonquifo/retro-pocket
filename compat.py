"""Operating-system differences, kept in one place: Linux, macOS and Windows.

Everything else imports these helpers instead of testing the platform itself.
"""
import os
from pathlib import Path
import plistlib
import shutil
import stat
import subprocess
import sys

WINDOWS = sys.platform == 'win32'
MACOS = sys.platform == 'darwin'
APP_DIR = Path(__file__).resolve().parent
# Where tools/install_emulators.py installs emulators and libretro cores (on
# Linux, the cores and AppImages; other emulators come from the distribution).
EMULATORS = APP_DIR / 'emulators'

# Exit code given to every process of a game when the user confirms Force close
# on Windows (DBG_TERMINATE_PROCESS). POSIX uses SIGKILL instead.
TERMINATED = 0x40010004
# Windows exception codes a crashed emulator exits with (NTSTATUS values).
_EXCEPTIONS = {
    0xC0000005: 'ACCESS_VIOLATION', 0xC000001D: 'ILLEGAL_INSTRUCTION',
    0xC0000017: 'NO_MEMORY', 0xC0000094: 'INTEGER_DIVIDE_BY_ZERO', 0xC00000FD: 'STACK_OVERFLOW',
    0xC0000135: 'DLL_NOT_FOUND', 0xC0000139: 'ENTRYPOINT_NOT_FOUND', 0xC0000142: 'DLL_INIT_FAILED',
    0xC000013A: 'CONTROL_C_EXIT', 0xC0000374: 'HEAP_CORRUPTION', 0xC0000409: 'STACK_BUFFER_OVERRUN',
    0xC0000420: 'ASSERTION_FAILURE', 0x80000003: 'BREAKPOINT',
}


def program_files():
    """Fixed Windows install roots (never PATH): Program Files and the per-user Programs folder."""
    roots = [os.environ.get(name) for name in ('ProgramFiles', 'ProgramW6432', 'ProgramFiles(x86)')]
    local = os.environ.get('LOCALAPPDATA')
    if local:
        roots.append(str(Path(local) / 'Programs'))
    return tuple(dict.fromkeys(Path(root) for root in roots if root and Path(root).is_absolute()))


def applications():
    """Fixed macOS install roots (never PATH): /Applications and ~/Applications."""
    return (Path('/Applications'), Path.home() / 'Applications')


def app_executable(path):
    """The program inside a macOS app bundle (``X.app``), or ``path`` itself.

    Lets settings name either ``/Applications/melonDS.app`` or the file in
    ``Contents/MacOS``.
    """
    path = Path(path)
    if path.suffix.lower() != '.app' or not path.is_dir():
        return path
    try:
        with (path / 'Contents' / 'Info.plist').open('rb') as file:
            name = plistlib.load(file).get('CFBundleExecutable')
    except (OSError, ValueError, plistlib.InvalidFileException):
        name = None
    return path / 'Contents' / 'MacOS' / (name if isinstance(name, str) and name else path.stem)


def bundle_of(executable):
    """The ``X.app`` folder holding ``X.app/Contents/MacOS/<program>``, else None."""
    executable = Path(executable)
    contents = executable.parent.parent
    if executable.parent.name == 'MacOS' and contents.name == 'Contents' and contents.parent.suffix == '.app':
        return contents.parent
    return None


OUR_BUILD = 'RETRO-POCKET-BUILD.txt'  # In Retro Pocket's own builds of an emulator: what it is, its source


def our_build(executable) -> bool:
    """Whether ``executable`` is Retro Pocket's own build of its emulator (built in .github/workflows,
    such as melonds.yml), which hosts or joins an online room by itself: its package has OUR_BUILD
    beside the program or app."""
    executable = Path(executable)
    return ((bundle_of(executable) or executable).parent / OUR_BUILD).is_file()


def is_executable(path) -> bool:
    """An absolute path to a program this platform can start directly.

    A macOS ``.app`` folder is not one: resolve it with app_executable() first.
    """
    path = Path(path)
    if not path.is_absolute() or not path.is_file():
        return False
    if WINDOWS:
        # CreateProcess starts .exe images directly. A .bat or .cmd file would
        # go through cmd.exe, which re-parses arguments such as ROM paths.
        return path.suffix.lower() == '.exe'
    return os.access(path, os.X_OK)


def exit_reason(code):
    """A name for a Windows exception or force-close exit code, else None."""
    if not WINDOWS or code is None:
        return None
    code &= 0xFFFFFFFF
    if code == TERMINATED:
        return 'force closed'
    if code in _EXCEPTIONS:
        return f'{_EXCEPTIONS[code]}, 0x{code:08X}'
    if code >= 0xC0000000:
        return f'Windows exception 0x{code:08X}'
    return None


def _usable(stream):
    try:
        stream.flush()
        stream.fileno()
        return True
    except (AttributeError, OSError, ValueError):
        return False


def popen(argv, **kwargs) -> subprocess.Popen:
    """Start a child that is part of the game: on Windows, with no console window.

    The worker, the integrated player and the emulators run without a
    console, so a console program (Python, Mupen64Plus) would otherwise open
    a new console window, and its output would never reach the launch log.
    Standard output and error are therefore passed on explicitly.
    """
    if WINDOWS:
        kwargs['creationflags'] = kwargs.get('creationflags', 0) | subprocess.CREATE_NO_WINDOW
        kwargs.setdefault('stdin', subprocess.DEVNULL)
        for name, stream in (('stdout', sys.stdout), ('stderr', sys.stderr)):
            if name not in kwargs and _usable(stream):
                kwargs[name] = stream
    return subprocess.Popen(argv, **kwargs)


def appimage_env(env=None):
    """The environment to start a Linux AppImage in.

    An AppImage mounts itself with FUSE 2, which some distributions no longer
    install (Ubuntu 24.04 calls it libfuse2t64); without it, it unpacks
    itself into a temporary folder instead.
    """
    import ctypes.util
    env = dict(os.environ if env is None else env)
    if ctypes.util.find_library('fuse') is None:
        env['APPIMAGE_EXTRACT_AND_RUN'] = '1'
    return env


def update_ini(path: Path, values: dict) -> None:
    """Set ``values`` ({section: {key: value}}) in an INI file (or a simple TOML file, with
    values written as TOML), keeping everything else in it."""
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines() if path.is_file() else []
    pending = {section: dict(keys) for section, keys in values.items()}
    output, section = [], None

    def add_missing(name):
        output.extend(f'{key} = {value}' for key, value in pending.pop(name, {}).items())

    for line in lines:
        stripped = line.strip()
        if stripped.startswith('[') and stripped.endswith(']'):
            add_missing(section)
            section = stripped[1:-1]
        elif section in pending and '=' in line:
            key = line.split('=', 1)[0].strip()
            if key in pending[section]:
                line = f'{key} = {pending[section].pop(key)}'
        output.append(line)
    add_missing(section)
    for name, keys in pending.items():
        output.append(f'[{name}]')
        output.extend(f'{key} = {value}' for key, value in keys.items())
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text('\n'.join(output) + '\n', encoding='utf-8')
    temporary.replace(path)


def link_or_copy(source: Path, target: Path) -> None:
    """Publish ``source`` at ``target`` as a hard link (a copy across volumes).

    Unchanged targets are left alone; a stale file or symlink is replaced,
    never written through.
    """
    try:
        if os.path.samefile(source, target):
            return
        theirs, ours = source.stat(), target.lstat()
        if not target.is_symlink() and (theirs.st_size, theirs.st_mtime_ns) == (ours.st_size, ours.st_mtime_ns):
            return  # A copy made earlier (copy2 keeps the modification time).
    except FileNotFoundError:
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f'.{target.name}.{os.getpid()}.link')
    temporary.unlink(missing_ok=True)
    try:
        try:
            os.link(source, temporary)
        except OSError:
            shutil.copy2(source, temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _leads_further_in(relative: str, text: str) -> bool:
    """Whether a symbolic link at ``relative`` holding ``text`` leads only further into the folder
    it is in. Every link of a copy keeping to this, no path through them leaves that folder."""
    parts = text.replace('\\', '/').split('/')
    return len(Path(relative).parts) > 1 and not os.path.isabs(text) and not text.startswith(('/', '\\')) \
        and all(part not in ('', '.', '..') for part in parts)


def bundle_files(bundle: Path):
    """What a macOS app bundle is made of, for private_install: its files as (relative name, path)
    pairs and its symbolic links (as in Qt's frameworks: ``Versions/Current -> A``) as (relative
    name, link text) pairs, the names starting with the bundle's own (``X.app/Contents/...``).
    Links leading anywhere but further into their folder are left out."""
    bundle = Path(bundle)
    files, links = [], []
    for folder, folders, names in os.walk(bundle):  # Never goes through links to folders
        for name in folders + names:
            path = Path(folder) / name
            relative = path.relative_to(bundle.parent).as_posix()
            if path.is_symlink():
                text = os.readlink(path)
                if _leads_further_in(relative, text):
                    links.append((relative, text))
            elif name in names and path.is_file():
                files.append((relative, path))
    return sorted(files), sorted(links)


def _place_link(text: str, path: Path) -> None:
    """A symbolic link at ``path`` holding ``text``, replacing a stale file or link (never a folder)."""
    try:
        if os.readlink(path) == text:
            return
    except FileNotFoundError:
        pass
    except OSError:  # Something other than a link
        if path.is_dir():
            raise ValueError(f'A folder is where the emulator has a link: {path}') from None
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{os.getpid()}.link')
    temporary.unlink(missing_ok=True)
    try:
        os.symlink(text, temporary, target_is_directory=(path.parent / text).is_dir())  # Windows asks
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def private_install(files, target: Path, limit=1000, links=()) -> None:
    """Give a game its own portable copy of an emulator, made of hard links.

    ``files`` are (relative name, source path) pairs. Windows emulators keep
    their settings next to their executable (portable mode), so each game
    runs a linked copy whose folder holds that game's own settings and saves;
    some macOS ones look beside their app. Links cost no disk space; files are
    only copied when the data directory is on another drive. ``links`` are
    (relative name, link text) pairs for the symbolic links a macOS app holds
    (bundle_files), made after the files; each must lead further into its folder.
    """
    files, links = list(files), list(links)
    if len(files) + len(links) > limit:
        raise ValueError(f'{target.name}: the emulator folder holds {len(files) + len(links)} files; '
                         'install the emulator into a folder of its own')
    for relative, _ in files + links:
        if Path(relative).is_absolute() or '..' in Path(relative).parts:
            raise ValueError(f'Unsafe emulator file name: {relative}')
    for relative, text in links:
        if not _leads_further_in(relative, text):
            raise ValueError(f'Unsafe emulator link: {relative} -> {text}')
    for relative, source in files:
        link_or_copy(Path(source), target / relative)
    for relative, text in links:
        _place_link(text, target / relative)


def is_link(path: Path) -> bool:
    """A symlink, or on Windows a directory junction: both lead outside the tree."""
    if Path(path).is_symlink():
        return True
    if WINDOWS:
        try:
            return os.lstat(path).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
        except OSError:
            return False
    return False


# ----- Processes ------------------------------------------------------------

def launch_owner() -> int:
    """What a launch snapshot records as its owner: the process group, or the worker's PID on Windows."""
    return os.getpid() if WINDOWS else os.getpgrp()


def owner_alive(owner: int) -> bool:
    """Whether the process group (Windows: process) that made a launch snapshot still runs."""
    if WINDOWS:
        return _win.process_alive(owner)
    try:
        os.killpg(owner, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Job:
    """A Windows Job Object: the game's whole process tree, like a POSIX process group.

    Processes started by a process in the job join it, so the worker, the
    integrated player and the emulator can be closed together. Closing the
    handle does not end them; closing the library leaves the game running.
    """

    def __init__(self, process: subprocess.Popen):
        self.handle = _win.create_job()
        self.process = process
        try:
            _win.assign(self.handle, process)
        except OSError:
            _win.close(self.handle)
            self.handle = None
            raise

    def pids(self):
        return _win.job_pids(self.handle) if self.handle else {self.process.pid}

    def close_windows(self):
        """Ask every window of the game to close, as clicking its close button does."""
        return _win.close_windows(self.pids())

    def terminate(self):
        _win.terminate_job(self.handle, TERMINATED)

    def close(self):
        if self.handle:
            _win.close(self.handle)
            self.handle = None

    __del__ = close


def kill_tree(pid: int) -> None:
    """Fallback when a process could not join a job: end it and its descendants."""
    system = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'taskkill.exe'
    subprocess.run([str(system), '/F', '/T', '/PID', str(pid)], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
                   creationflags=subprocess.CREATE_NO_WINDOW)


# ----- Files ----------------------------------------------------------------

def lock_exclusive(file) -> None:
    """Hold an exclusive lock on an open file; BlockingIOError if another process holds it.

    The lock ends when the file is closed or the process exits.
    """
    if WINDOWS:
        import msvcrt
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise BlockingIOError(*exc.args) from None
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def rotational(path) -> bool:
    """True if ``path`` is on a spinning disk; False if it is solid state or unknown."""
    if WINDOWS:
        return _win.seek_penalty(path)
    try:
        device = os.stat(path).st_dev
        base = Path(f'/sys/dev/block/{os.major(device)}:{os.minor(device)}')
        for queue in (base / 'queue' / 'rotational', base.parent / 'queue' / 'rotational',
                      base.resolve().parent / 'queue' / 'rotational'):
            if queue.is_file():
                return queue.read_text().strip() == '1'
    except (AttributeError, OSError, ValueError):
        pass
    return False


def gamepad_connected() -> bool:
    """Whether a game controller is plugged in (Windows: joystick API; Linux: evdev)."""
    if WINDOWS:
        return _win.joystick_connected()
    try:
        return any(Path('/dev/input/by-id').glob('*-event-joystick'))
    except OSError:
        return False


def https_context():
    """TLS settings for downloads, or None for Python's defaults.

    Python builds for macOS (python.org, and the standalone build inside the
    app) don't use the system's certificate store, so certifi's is used there.
    """
    try:
        import certifi
        import ssl
    except ImportError:
        return None
    return ssl.create_default_context(cafile=certifi.where())


def data_home() -> Path:
    """Where this platform keeps per-user application data (Retro Pocket adds its own folder)."""
    if WINDOWS:
        local = Path(os.environ.get('LOCALAPPDATA', ''))
        return local if local.is_absolute() else Path.home() / 'AppData' / 'Local'
    if MACOS:
        return Path.home() / 'Library' / 'Application Support'
    return Path.home() / '.local' / 'share'


def system_scale() -> float:
    """Windows display scaling (1.5 at 150%); 1.0 elsewhere or when unknown."""
    if not WINDOWS:
        return 1.0
    return _win.system_scale()


if WINDOWS:
    import _win32 as _win  # noqa: E402  (ctypes bindings, Windows only)
