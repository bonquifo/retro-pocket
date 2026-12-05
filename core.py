"""In-process ctypes frontend for libretro cores.

Retro Pocket plays these systems in its own window, through one libretro core
each, loaded into the player process:

    mGBA          Game Boy, Game Boy Color, Game Boy Advance
    Gambatte      Game Boy and Game Boy Color over a link cable (multiplayer)
    gpSP          Game Boy Advance over a link cable (multiplayer)
    Mesen         NES
    Snes9x        Super NES
    parallel_n64  Nintendo 64 netplay (software rendering, no GPU needed)

A core is a shared library with process-global state, so each library file is
loaded at most once per process. Saves are kept per game in ``cartridge.sav``
in the format mGBA writes, whichever core plays the game, so a game linked
with Gambatte or gpSP keeps one save with its mGBA single-player sessions.
"""

from array import array
import ctypes as C
import os
from pathlib import Path
import struct
import sys
import tempfile
from threading import Lock
import time

from compat import EMULATORS, MACOS, WINDOWS, applications, data_home, program_files

if WINDOWS:
    from _ctypes import FreeLibrary as _unload
else:
    from _ctypes import dlclose as _unload


class _GameInfo(C.Structure):
    _fields_ = [('path', C.c_char_p), ('data', C.c_void_p),
                ('size', C.c_size_t), ('meta', C.c_char_p)]


class _SystemInfo(C.Structure):
    _fields_ = [('library_name', C.c_char_p), ('library_version', C.c_char_p),
                ('valid_extensions', C.c_char_p), ('need_fullpath', C.c_bool),
                ('block_extract', C.c_bool)]


class _Geometry(C.Structure):
    _fields_ = [('base_width', C.c_uint), ('base_height', C.c_uint),
                ('max_width', C.c_uint), ('max_height', C.c_uint),
                ('aspect_ratio', C.c_float)]


class _Timing(C.Structure):
    _fields_ = [('fps', C.c_double), ('sample_rate', C.c_double)]


class _AVInfo(C.Structure):
    _fields_ = [('geometry', _Geometry), ('timing', _Timing)]


class _Variable(C.Structure):
    _fields_ = [('key', C.c_char_p), ('value', C.c_char_p)]


class _Message(C.Structure):
    _fields_ = [('msg', C.c_char_p), ('frames', C.c_uint)]


_Environment = C.CFUNCTYPE(C.c_bool, C.c_uint, C.c_void_p)
_Video = C.CFUNCTYPE(None, C.c_void_p, C.c_uint, C.c_uint, C.c_size_t)
_AudioSample = C.CFUNCTYPE(None, C.c_int16, C.c_int16)
_AudioBatch = C.CFUNCTYPE(C.c_size_t, C.c_void_p, C.c_size_t)
_InputPoll = C.CFUNCTYPE(None)
_InputState = C.CFUNCTYPE(C.c_int16, C.c_uint, C.c_uint, C.c_uint, C.c_uint)

# The netpacket interface (RETRO_ENVIRONMENT_SET_NETPACKET_INTERFACE): how a
# core such as gpSP exchanges link-cable traffic with other players' cores.
_NetSend = C.CFUNCTYPE(None, C.c_int, C.c_void_p, C.c_size_t, C.c_uint16)
_NetPollReceive = C.CFUNCTYPE(None)
_NetStart = C.CFUNCTYPE(None, C.c_uint16, _NetSend, _NetPollReceive)
_NetReceive = C.CFUNCTYPE(None, C.c_void_p, C.c_size_t, C.c_uint16)
_NetStop = C.CFUNCTYPE(None)
_NetPoll = C.CFUNCTYPE(None)
_NetConnected = C.CFUNCTYPE(C.c_bool, C.c_uint16)
_NetDisconnected = C.CFUNCTYPE(None, C.c_uint16)


class _NetpacketCallbacks(C.Structure):
    _fields_ = [('start', C.c_void_p), ('receive', C.c_void_p), ('stop', C.c_void_p),
                ('poll', C.c_void_p), ('connected', C.c_void_p), ('disconnected', C.c_void_p),
                ('protocol_version', C.c_char_p)]


# Environment commands (libretro.h). The experimental and private flags are masked off.
_FLAGS = 0x10000 | 0x20000
_GET_CAN_DUPE = 3
_SET_MESSAGE = 6
_SET_PERFORMANCE_LEVEL = 8
_GET_SYSTEM_DIRECTORY = 9
_SET_PIXEL_FORMAT = 10
_SET_INPUT_DESCRIPTORS = 11
_GET_VARIABLE = 15
_SET_VARIABLES = 16
_GET_VARIABLE_UPDATE = 17
_SET_SUPPORT_NO_GAME = 18
_GET_LIBRETRO_PATH = 19
_GET_INPUT_DEVICE_CAPABILITIES = 24
_GET_CORE_ASSETS_DIRECTORY = 30
_GET_SAVE_DIRECTORY = 31
_SET_SYSTEM_AV_INFO = 32
_SET_SUBSYSTEM_INFO = 34
_SET_CONTROLLER_INFO = 35
_SET_MEMORY_MAPS = 36
_SET_GEOMETRY = 37
_GET_USERNAME = 38
_GET_LANGUAGE = 39
_SET_SUPPORT_ACHIEVEMENTS = 42
_SET_SERIALIZATION_QUIRKS = 44
_GET_AUDIO_VIDEO_ENABLE = 47
_GET_FASTFORWARDING = 49
_GET_TARGET_REFRESH_RATE = 50
_GET_INPUT_BITMASKS = 51
_GET_MESSAGE_INTERFACE_VERSION = 59
_SET_MESSAGE_EXT = 60
_GET_INPUT_MAX_USERS = 61
_SET_CONTENT_INFO_OVERRIDE = 65
_SET_NETPACKET_INTERFACE = 78
_ACCEPTED = {_SET_PERFORMANCE_LEVEL, _SET_INPUT_DESCRIPTORS, _SET_SUPPORT_NO_GAME, _SET_SUBSYSTEM_INFO,
             _SET_CONTROLLER_INFO, _SET_MEMORY_MAPS, _SET_SUPPORT_ACHIEVEMENTS, _SET_CONTENT_INFO_OVERRIDE}

_RGB1555, _XRGB8888, _RGB565 = range(3)
_JOYPAD, _ANALOG = 1, 5
_DEVICE_MASK = 0xff
_JOYPAD_MASK = 256  # RETRO_DEVICE_ID_JOYPAD_MASK: every button in one call
_SAVE_RAM, _RTC = 0, 1
_GBA_RTC_TAG = b'RPGBArtc'
_MBC3_FOOTER = struct.Struct('<10IQ')
_LOADED = set()  # Library files loaded in this process: one instance each
_LOADED_LOCK = Lock()
# RetroPad button IDs (RETRO_DEVICE_ID_JOYPAD_*), by the names Retro Pocket uses.
BUTTON_IDS = {'b': 0, 'y': 1, 'select': 2, 'start': 3, 'up': 4, 'down': 5, 'left': 6, 'right': 7,
              'a': 8, 'x': 9, 'l': 10, 'r': 11, 'l2': 12, 'r2': 13, 'l3': 14, 'r3': 15}
_BUTTON_IDS = BUTTON_IDS  # Earlier name
ANALOG_MAX = 0x7fff

# Core names (the <name>_libretro file) and what they play.
CORES = {
    'mgba': 'Game Boy, Game Boy Color and Game Boy Advance',
    'gambatte': 'Game Boy and Game Boy Color link play',
    'gpsp': 'Game Boy Advance link play',
    'mesen': 'NES',
    'snes9x': 'Super NES',
    'parallel_n64': 'Nintendo 64 netplay',
}
_SUFFIX = '.dll' if WINDOWS else '.dylib' if MACOS else '.so'


def _installed_cores(name='mgba'):
    """Fixed places a libretro core is installed to, never PATH."""
    filename = f'{name}_libretro{_SUFFIX}'
    if WINDOWS:
        roots = [EMULATORS / name]
        appdata = os.environ.get('APPDATA')
        if appdata and Path(appdata).is_absolute():
            roots.append(Path(appdata) / 'RetroArch' / 'cores')
        roots += [root / 'RetroArch' / 'cores' for root in program_files()]
        roots += [Path(r'C:\RetroArch-Win64\cores'),
                  *(root / 'Steam' / 'steamapps' / 'common' / 'RetroArch' / 'cores' for root in program_files())]
        return [root / filename for root in roots]
    if MACOS:
        roots = [EMULATORS / name, data_home() / 'RetroArch' / 'cores',
                 *(apps / 'RetroArch.app' / 'Contents' / 'Resources' / 'cores' for apps in applications())]
        return [root / filename for root in roots]
    return ([EMULATORS / name / filename] + sorted(Path('/usr/lib').glob(f'*/libretro/{filename}')) +
            [Path('/usr/lib/libretro') / filename])


def _override(name):
    """The environment variable naming a core: RETRO_POCKET_CORE for mGBA, else RETRO_POCKET_<NAME>_CORE."""
    return 'RETRO_POCKET_CORE' if name == 'mgba' else f'RETRO_POCKET_{name.upper()}_CORE'


def locate_core(path=None, name='mgba'):
    path = path or os.getenv(_override(name))
    candidates = [Path(path).expanduser()] if path else _installed_cores(name)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate.resolve())
    what = CORES.get(name, name)
    if name != 'mgba':
        hint = ('run setup.cmd' if WINDOWS else 'run setup.command' if MACOS else 'run ./setup.sh')
        raise OSError(f'The {name} core ({what}) was not found. To install it, {hint}, '
                      f'or set {_override(name)} to its path.')
    if WINDOWS:
        raise OSError('mGBA core not found. Run setup.cmd, or pass '
                      '--core C:\\path\\to\\mgba_libretro.dll.')
    if MACOS:
        raise OSError('mGBA core not found. Run setup.command, or pass '
                      '--core /path/to/mgba_libretro.dylib.')
    raise OSError('mGBA core not found. Run ./setup.sh, install libretro-mgba, '
                  'or pass --core /path/to/mgba_libretro.so.')


def native_path(path) -> bytes:
    """A path as a core's C code opens it (fopen with a char*).

    Windows C runtimes read char* paths in the ANSI code page, not UTF-8: a
    folder named with other characters would not open. Its 8.3 short name
    (plain ASCII) is used then, where the volume keeps them.
    """
    text = str(path)
    if not WINDOWS:
        return os.fsencode(text)
    try:
        return text.encode('mbcs', 'strict')
    except UnicodeEncodeError:
        pass
    buffer = C.create_unicode_buffer(32768)
    length = C.windll.kernel32.GetShortPathNameW(text, buffer, len(buffer))
    short = buffer.value if 0 < length < len(buffer) else text
    return short.encode('mbcs', 'replace')


def _rgb16_table(pixel_format):
    green_bits = 6 if pixel_format == _RGB565 else 5
    green_mask = (1 << green_bits) - 1
    five = [(n << 3) | (n >> 2) for n in range(32)]
    green = [(n << 2) | (n >> 4) for n in range(64)] if green_bits == 6 else five
    return tuple(bytes((five[p >> (green_bits + 5)], green[(p >> 5) & green_mask],
                        five[p & 31])) for p in range(1 << (green_bits + 10)))


_RGB16 = {fmt: _rgb16_table(fmt) for fmt in (_RGB1555, _RGB565)}


def _channel_tables(pixel_format):
    """Byte tables that convert a whole 16-bit frame with C-level translate().

    Red depends only on a pixel's high byte and blue only on its low byte.
    Green's index is split across both bytes with no overlapping bits, so the
    two halves can be OR-ed and then expanded. Values match ``_rgb16_table``.
    """
    five = [(n << 3) | (n >> 2) for n in range(32)]
    if pixel_format == _RGB565:
        green = [(n << 2) | (n >> 4) for n in range(64)]
        red_hi = bytes(five[h >> 3] for h in range(256))
        green_hi = bytes((h & 7) << 3 for h in range(256))
    else:  # 0RRRRRGG GGGBBBBB; the unused top bit is ignored
        green = five
        red_hi = bytes(five[(h >> 2) & 31] for h in range(256))
        green_hi = bytes((h & 3) << 3 for h in range(256))
    green_lo = bytes(n >> 5 for n in range(256))
    blue_lo = bytes(five[n & 31] for n in range(256))
    green_expand = bytes(green[n] if n < len(green) else 0 for n in range(256))
    return red_hi, green_hi, green_lo, blue_lo, green_expand


_CHANNELS = {fmt: _channel_tables(fmt) for fmt in (_RGB1555, _RGB565)}


def _convert16(raw, pixel_format):
    """Pack native-endian 16-bit pixels as RGB bytes."""
    red_hi, green_hi, green_lo, blue_lo, green_expand = _CHANNELS[pixel_format]
    low, high = (raw[0::2], raw[1::2]) if sys.byteorder == 'little' else (raw[1::2], raw[0::2])
    count = len(low)
    green = (int.from_bytes(high.translate(green_hi), 'little')
             | int.from_bytes(low.translate(green_lo), 'little')).to_bytes(count, 'little')
    rgb = bytearray(count * 3)
    rgb[0::3] = high.translate(red_hi)
    rgb[1::3] = green.translate(green_expand)
    rgb[2::3] = low.translate(blue_lo)
    return bytes(rgb)


# How each pixel format's bits sit in a native-endian pixel: (bits per pixel, R, G, B masks).
# A pygame surface with these masks shows a frame's bytes as they are, with no conversion.
PIXEL_MASKS = {
    _RGB1555: (16, 0x7c00, 0x03e0, 0x001f),
    _RGB565: (16, 0xf800, 0x07e0, 0x001f),
    _XRGB8888: (32, 0xff0000, 0x00ff00, 0x0000ff),
}


def _rgb_frame(rows, width, height, fmt):
    if fmt == _XRGB8888:
        pixels = bytearray(width * height * 3)
        offsets = (2, 1, 0) if sys.byteorder == 'little' else (1, 2, 3)
        for channel, offset in enumerate(offsets):
            pixels[channel::3] = rows[offset::4]
        return bytes(pixels)
    return _convert16(rows, fmt)


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(dir=path.parent, prefix='.save-', delete=False)
    temporary = Path(file.name)
    try:
        with file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# GBA savestate versions whose hardware block keeps the RTC control byte at
# 0x2ac, seven latched BCD time bytes at 0x2b0 and the GPIO device mask at
# 0x2b7: v7 (mGBA 0.10, Ubuntu's core) through v11 (the libretro buildbot's
# Windows core, from mGBA 0.11's development line).
_GBA_RTC_STATE_VERSIONS = range(7, 12)


def _gba_clock(state):
    # RTC control, seven latched BCD time bytes, and the GPIO device mask
    # (bit 0 indicates an RTC).
    if len(state) < 0x2b8 or state[2:4] != b'\x00\x01':
        return False
    version = int.from_bytes(state[:2], 'little')
    return version in _GBA_RTC_STATE_VERSIONS and state[0x2b7] & 1


def _mbc3_state(state):
    return len(state) >= 0x18c and state[:4] == b'\x03\x00\x40\x00'


def mbc3_to_base_time(footer: bytes) -> int:
    """Gambatte's clock (the time at which the counter read zero) from an mGBA MBC3 footer."""
    fields = _MBC3_FOOTER.unpack(footer)
    seconds, minutes, hours, days_low, days_high = fields[:5]
    elapsed = (seconds % 60 + 60 * (minutes % 60) + 3600 * (hours % 24)
               + 86400 * ((days_low & 0xff) | (days_high & 1) << 8))
    return max(0, fields[-1] - elapsed)


def base_time_to_mbc3(base_time: int, now=None) -> bytes:
    """An mGBA MBC3 footer showing Gambatte's clock at ``now``."""
    now = int(time.time() if now is None else now)
    elapsed = max(0, now - base_time)
    days = elapsed // 86400
    regs = (elapsed % 60, elapsed // 60 % 60, elapsed // 3600 % 24, days & 0xff,
            (days >> 8) & 1 | (0x80 if days > 511 else 0))
    return _MBC3_FOOTER.pack(*regs, *regs, now)


class Core:
    """Run one ROM in one libretro core; call ``save()`` before ``close()``.

    ``rom`` is the game's bytes (or None, for a core that opens ``path``
    itself). ``save_format`` says how ``save_dir/cartridge.sav`` is read and
    written: 'mgba' (mGBA's own battery and clock layout), 'gambatte' and
    'gpsp' (the same file, converted for those cores), 'raw' (the core's
    battery memory as it is) or None (nothing is loaded or saved).

    Consume audio by reading and clearing ``audio``. Use this object serially
    from one thread and give each ROM its own save directory.
    """

    def __init__(self, rom: bytes | None, retro_path: str, save_dir: Path, *, path: Path | None = None,
                 options: dict | None = None, save_format: str | None = 'mgba', username: str = 'Player'):
        self.audio = bytearray()
        self.messages = []
        self._frame = None       # (raw bytes, width, height, pitch, pixel format) of the last frame
        self._rgb = None         # Its RGB conversion, made on demand
        self._pixel_format = _RGB1555  # libretro's default until negotiated
        self._pressed = {}       # port -> RetroPad button IDs held
        self._analog = {}        # (port, stick, axis) -> -32768..32767
        directory = Path(save_dir).resolve()
        self._directory = native_path(directory)
        self._save_path = directory / 'cartridge.sav'
        self._save_format = save_format
        self._ran = False  # Whether a frame has run (ParaLLEl N64 can't unload before one)
        self._save_length = None  # Bytes the save file had when loaded (gpSP keeps its length)
        self._save_tail = b''     # A GBA clock footer kept as it was (gpSP)
        self._rom = None if rom is None else bytes(rom)  # Borrowed by the core via a pointer
        self._rom_path = native_path(Path(path).resolve()) if path is not None else None
        self._username = username.encode('utf-8', 'replace')[:64] or b'Player'
        self._options = {str(k).encode(): str(v).encode() for k, v in (options or {}).items()}
        self._option_values = {}  # key -> c_char_p kept alive while the core may read it
        self._defaults = {}
        self._quirks = 0
        self.netpacket = None     # The core's netpacket callbacks, when it offers them
        self._net_callbacks = ()
        self.on_netpacket = None  # (flags, data, client_id) for each packet the core sends
        self.on_netpacket_poll = None  # Delivers waiting packets when the core asks
        self._initialized = self._loaded = False
        self._lib = None
        self._key = str(Path(retro_path).resolve()).casefold() if WINDOWS else str(Path(retro_path).resolve())
        with _LOADED_LOCK:
            self._owns_slot = self._key not in _LOADED
            if self._owns_slot:
                _LOADED.add(self._key)
        if not self._owns_slot:
            raise RuntimeError('This libretro core is already open in this process')
        try:
            self._open(retro_path)
        except BaseException:
            self.close()
            raise

    def _open(self, retro_path):
        try:
            self._lib = C.CDLL(retro_path)
        except OSError as exc:
            # Windows loader errors ("%1 is not a valid Win32 application") omit the file.
            if str(retro_path) in str(exc):
                raise
            raise OSError(f'{retro_path}: {exc}') from exc
        self._retro_path = native_path(retro_path)
        if self._bind('api_version', C.c_uint)() != 1:
            raise RuntimeError('Unsupported libretro API version')
        info = _SystemInfo()
        self._bind('get_system_info', None, C.POINTER(_SystemInfo))(C.byref(info))
        self.library_name = (info.library_name or b'').decode('utf-8', 'replace')
        self.library_version = (info.library_version or b'').decode('utf-8', 'replace')
        need_fullpath = bool(info.need_fullpath)
        callbacks = (
            ('environment', _Environment(self._environment)),
            ('video_refresh', _Video(self._video)),
            ('audio_sample', _AudioSample(self._audio_sample)),
            ('audio_sample_batch', _AudioBatch(self._audio_batch)),
            ('input_poll', _InputPoll(lambda: None)),
            ('input_state', _InputState(self._input_state)),
        )
        self._callbacks = callbacks  # libretro keeps these function pointers
        for name in ('init', 'deinit', 'unload_game', 'run', 'reset'):
            self._bind(name, None)
        load_game = self._bind('load_game', C.c_bool, C.POINTER(_GameInfo))
        get_av = self._bind('get_system_av_info', None, C.POINTER(_AVInfo))
        self._bind('get_memory_size', C.c_size_t, C.c_uint)
        self._bind('get_memory_data', C.c_void_p, C.c_uint)
        self._bind('serialize_size', C.c_size_t)
        self._bind('serialize', C.c_bool, C.c_void_p, C.c_size_t)
        self._bind('unserialize', C.c_bool, C.c_void_p, C.c_size_t)
        self._bind('set_controller_port_device', None, C.c_uint, C.c_uint)
        # The environment comes before retro_init and the other callbacks after it,
        # as RetroArch does: some cores (Mesen) only make their video and audio parts in retro_init.
        environment, others = callbacks[0], callbacks[1:]
        self._bind('set_environment', None, type(environment[1]))(environment[1])
        self._lib.retro_init()
        self._initialized = True
        for suffix, callback in others:
            self._bind('set_' + suffix, None, type(callback))(callback)
        if need_fullpath and self._rom_path is None:
            raise ValueError(f'{self.library_name or "This core"} opens the game by its path; none was given')
        data = C.cast(C.c_char_p(self._rom), C.c_void_p).value if self._rom is not None and not need_fullpath else None
        size = len(self._rom) if data is not None else 0
        game = _GameInfo(self._rom_path, data, size, None)
        if not load_game(C.byref(game)):
            raise ValueError(f'{self.library_name or "The core"} could not load the ROM')
        self._loaded = True
        for port in range(4):  # A standard pad in every port (some cores default to none)
            self._lib.retro_set_controller_port_device(port, _JOYPAD)
        av = _AVInfo()
        get_av(C.byref(av))
        self._set_av(av)
        self._gba = (av.geometry.base_width, av.geometry.base_height) == (240, 160)
        self._restore_save()

    def _set_av(self, av):
        self.fps = av.timing.fps or 60.0
        self.sample_rate = av.timing.sample_rate or 44100.0
        self.geometry = (av.geometry.base_width, av.geometry.base_height, av.geometry.aspect_ratio)

    def _bind(self, name, result, *arguments):
        function = getattr(self._lib, 'retro_' + name)
        function.restype = result
        function.argtypes = arguments
        return function

    # ----- Environment -------------------------------------------------------

    def _environment(self, command, data):
        try:
            return self._answer(command & ~_FLAGS, data)
        except Exception as exc:  # A Python error must never unwind into C.
            print(f'libretro environment call {command}: {exc}', file=sys.stderr)
            return False

    def _answer(self, command, data):
        if command == _SET_PIXEL_FORMAT:
            fmt = C.c_int.from_address(data).value
            if fmt not in (_RGB1555, _XRGB8888, _RGB565):
                return False
            self._pixel_format = fmt
        elif command in (_GET_CAN_DUPE, _GET_VARIABLE_UPDATE, _GET_FASTFORWARDING):
            if data:
                C.c_bool.from_address(data).value = command == _GET_CAN_DUPE
        elif command in (_GET_SYSTEM_DIRECTORY, _GET_SAVE_DIRECTORY, _GET_CORE_ASSETS_DIRECTORY):
            C.cast(data, C.POINTER(C.c_char_p))[0] = self._directory
        elif command == _GET_LIBRETRO_PATH:
            C.cast(data, C.POINTER(C.c_char_p))[0] = self._retro_path
        elif command == _GET_USERNAME:
            C.cast(data, C.POINTER(C.c_char_p))[0] = self._username
        elif command == _GET_LANGUAGE:
            C.c_uint.from_address(data).value = 0  # English
        elif command == _SET_VARIABLES:
            self._read_variables(data)
        elif command == _GET_VARIABLE:
            return self._get_variable(data)
        elif command in (_SET_SYSTEM_AV_INFO, _SET_GEOMETRY):
            if command == _SET_SYSTEM_AV_INFO:
                self._set_av(C.cast(data, C.POINTER(_AVInfo)).contents)
            else:
                geometry = C.cast(data, C.POINTER(_Geometry)).contents
                self.geometry = (geometry.base_width, geometry.base_height, geometry.aspect_ratio)
        elif command == _GET_AUDIO_VIDEO_ENABLE:
            if data:
                C.c_int.from_address(data).value = 3
        elif command == _GET_TARGET_REFRESH_RATE:
            C.c_float.from_address(data).value = 60.0
        elif command == _GET_INPUT_BITMASKS:
            pass  # input_state answers RETRO_DEVICE_ID_JOYPAD_MASK
        elif command == _GET_INPUT_MAX_USERS:
            C.c_uint.from_address(data).value = 4
        elif command == _GET_INPUT_DEVICE_CAPABILITIES:
            C.c_uint64.from_address(data).value = (1 << _JOYPAD) | (1 << _ANALOG)
        elif command == _GET_MESSAGE_INTERFACE_VERSION:
            C.c_uint.from_address(data).value = 0
        elif command in (_SET_MESSAGE, _SET_MESSAGE_EXT):
            message = C.cast(data, C.POINTER(C.c_char_p))[0]
            if message:
                self.messages.append(message.decode('utf-8', 'replace'))
                del self.messages[:-8]
        elif command == _SET_SERIALIZATION_QUIRKS:
            self._quirks = C.c_uint64.from_address(data).value
        elif command == _SET_NETPACKET_INTERFACE:
            self._set_netpacket(data)
        elif command not in _ACCEPTED:
            return False
        return True

    def _read_variables(self, data):
        """Remember each option's default: the first value in "Description; a|b|c"."""
        variables = C.cast(data, C.POINTER(_Variable))
        index = 0
        while variables[index].key:
            key, value = variables[index].key, variables[index].value or b''
            values = value.partition(b';')[2].strip()
            self._defaults[key] = values.split(b'|')[0]
            index += 1

    def _get_variable(self, data):
        variable = C.cast(data, C.POINTER(_Variable)).contents
        key = variable.key
        value = self._options.get(key, self._defaults.get(key))
        if value is None:
            variable.value = None
            return False
        kept = self._option_values.get(key)
        if kept is None or kept.value != value:
            kept = self._option_values[key] = C.c_char_p(value)
        C.cast(data, C.POINTER(C.c_void_p))[1] = C.cast(kept, C.c_void_p).value
        return True

    # ----- Video, audio and input ---------------------------------------------

    def _video(self, data, width, height, pitch):
        if not data:  # NULL means repeat the previous frame
            return
        fmt = self._pixel_format
        bytes_per_pixel = 4 if fmt == _XRGB8888 else 2
        row_bytes = width * bytes_per_pixel
        if pitch < row_bytes or pitch % bytes_per_pixel:
            return
        # One copy of the whole frame, padding and all: drawing reads it in place.
        self._frame = (C.string_at(data, pitch * (height - 1) + row_bytes), width, height, pitch, fmt)
        self._rgb = None

    def _audio_sample(self, left, right):
        self.audio.extend(array('h', (left, right)).tobytes())

    def _audio_batch(self, data, frames):
        self.audio.extend(C.string_at(data, frames * 4))
        return frames

    def _input_state(self, port, device, index, button):
        device &= _DEVICE_MASK
        if device == _JOYPAD:
            held = self._pressed.get(port, ())
            if button == _JOYPAD_MASK:
                return sum(1 << b for b in held if b < 16)
            return int(button in held)
        if device == _ANALOG:
            return self._analog.get((port, index, button), 0)
        return 0

    def set_input(self, port, buttons=(), analog=None):
        """Hold RetroPad ``buttons`` (names from BUTTON_IDS) on ``port``; ``analog`` maps (stick, axis) -> value."""
        self._pressed[port] = {BUTTON_IDS[name] for name in buttons if name in BUTTON_IDS}
        for key in [key for key in self._analog if key[0] == port]:
            del self._analog[key]
        for (stick, axis), value in (analog or {}).items():
            self._analog[(port, stick, axis)] = max(-0x8000, min(ANALOG_MAX, int(value)))

    def run(self, buttons: set[str]) -> tuple[int, int, bytes] | None:
        """Advance one frame with ``buttons`` held on the first pad; return the latest RGB image."""
        self.set_input(0, buttons)
        self.advance()
        return self.frame_rgb()

    def advance(self):
        """Run one emulated frame with the inputs set by set_input()."""
        if not self._loaded:
            raise RuntimeError('Core is closed')
        self._lib.retro_run()
        self._ran = True

    def frame(self):
        """The last frame as (bytes, width, height, pitch, pixel format), or None."""
        return self._frame

    def frame_rgb(self):
        """The last frame as (width, height, packed RGB bytes), or None."""
        if self._frame is None:
            return None
        if self._rgb is None:
            raw, width, height, pitch, fmt = self._frame
            row_bytes = width * (4 if fmt == _XRGB8888 else 2)
            rows = raw if pitch == row_bytes else b''.join(
                raw[y * pitch:y * pitch + row_bytes] for y in range(height))
            self._rgb = (width, height, _rgb_frame(rows, width, height, fmt))
        return self._rgb

    def reset(self):
        self._lib.retro_reset()

    # ----- Savestates ----------------------------------------------------------

    def serialize(self) -> bytes:
        """The whole machine state, for netplay (the same core restores it anywhere)."""
        return self._serialize()

    def unserialize(self, state: bytes):
        buffer = C.create_string_buffer(bytes(state), len(state))
        if not self._lib.retro_unserialize(buffer, len(state)):
            raise RuntimeError(f'{self.library_name or "The core"} could not restore the game state')

    # ----- Netpacket (link-cable play through the frontend) ----------------------

    def _set_netpacket(self, data):
        callbacks = C.cast(data, C.POINTER(_NetpacketCallbacks)).contents
        if not callbacks.start or not callbacks.receive:
            raise ValueError('incomplete netpacket interface')
        self.netpacket = {
            'start': _NetStart(callbacks.start), 'receive': _NetReceive(callbacks.receive),
            'stop': _NetStop(callbacks.stop) if callbacks.stop else None,
            'poll': _NetPoll(callbacks.poll) if callbacks.poll else None,
            'connected': _NetConnected(callbacks.connected) if callbacks.connected else None,
            'disconnected': _NetDisconnected(callbacks.disconnected) if callbacks.disconnected else None,
            'version': (callbacks.protocol_version or b'').decode('utf-8', 'replace'),
        }

    def netpacket_start(self, client_id):
        """Begin a link session: 0 for the host, 1.. for a connected guest."""
        def send(flags, buffer, length, target):
            if self.on_netpacket is not None:
                payload = C.string_at(buffer, length) if buffer and length else b''
                try:
                    self.on_netpacket(flags, payload, target)
                except Exception as exc:  # Never unwind into C
                    print(f'netpacket send: {exc}', file=sys.stderr)

        def poll_receive():
            if self.on_netpacket_poll is not None:
                try:
                    self.on_netpacket_poll()
                except Exception as exc:
                    print(f'netpacket poll: {exc}', file=sys.stderr)

        self._net_callbacks = (_NetSend(send), _NetPollReceive(poll_receive))
        self.netpacket['start'](client_id, *self._net_callbacks)

    def netpacket_receive(self, payload: bytes, client_id: int):
        buffer = C.create_string_buffer(payload, len(payload))
        self.netpacket['receive'](C.cast(buffer, C.c_void_p), len(payload), client_id)

    def netpacket_poll(self):
        if self.netpacket and self.netpacket['poll']:
            self.netpacket['poll']()

    def netpacket_connected(self, client_id) -> bool:
        callback = self.netpacket and self.netpacket['connected']
        return bool(callback(client_id)) if callback else True

    def netpacket_disconnected(self, client_id):
        callback = self.netpacket and self.netpacket['disconnected']
        if callback:
            callback(client_id)

    def netpacket_stop(self):
        if self.netpacket and self.netpacket['stop'] and self._net_callbacks:
            self.netpacket['stop']()
        self._net_callbacks = ()

    # ----- Battery saves -----------------------------------------------------------

    def _memory(self, region):
        size = self._lib.retro_get_memory_size(region)
        return (self._lib.retro_get_memory_data(region), size) if size else (None, 0)

    def _read_save(self):
        try:
            with self._save_path.open('rb') as file:
                return file.read(128 * 1024 + _MBC3_FOOTER.size + 1)
        except FileNotFoundError:
            return b''

    def _restore_save(self):
        if self._save_format is None:
            return
        data = self._read_save()
        self._save_length = len(data)
        if self._save_format == 'mgba':
            self._restore_mgba(data)
            return
        ram, ram_size = self._memory(_SAVE_RAM)
        if self._save_format == 'gpsp' and len(data) % 256 == 16 and data.endswith(_GBA_RTC_TAG):
            data, self._save_tail = data[:-16], data[-16:]
            self._save_length = len(data)
        if self._save_format == 'gambatte':
            rtc, rtc_size = self._memory(_RTC)
            if rtc and rtc_size == 8:
                footer = data[-_MBC3_FOOTER.size:] if len(data) >= _MBC3_FOOTER.size else b''
                if len(data) % 1024 == _MBC3_FOOTER.size:
                    data = data[:-_MBC3_FOOTER.size]
                    base = mbc3_to_base_time(footer)
                else:
                    base = int(time.time())  # A new clock, as mGBA starts one
                C.c_uint64.from_address(rtc).value = base
        if ram and data:
            C.memmove(ram, data, min(len(data), ram_size))

    def _restore_mgba(self, data):
        ram, ram_size = self._memory(_SAVE_RAM)
        rtc, rtc_size = self._memory(_RTC)
        gba_footer = b''
        if self._gba and len(data) % 256 == 16 and data.endswith(_GBA_RTC_TAG):
            data, gba_footer = data[:-16], data[-16:-8]
        if ram and data:
            C.memmove(ram, data, min(len(data), ram_size))
        if rtc:
            footer = data[ram_size:ram_size + rtc_size]
            if len(footer) != rtc_size and rtc_size == _MBC3_FOOTER.size:
                # Without a footer, the core reads its erased (0xff) backing
                # buffer as clock registers and a timestamp on the first run.
                footer = _MBC3_FOOTER.pack(*([0] * 10), int(time.time()))
            if len(footer) == rtc_size:
                C.memmove(rtc, footer, rtc_size)
                if not ram_size and rtc_size == _MBC3_FOOTER.size:
                    # GBLoadSave skips the native footer reader on RTC-only
                    # cartridges that have no external RAM.
                    state = bytearray(self._serialize())
                    if _mbc3_state(state):
                        fields = _MBC3_FOOTER.unpack(footer)
                        state[0x17f:0x184] = bytes(x & 0xff for x in fields[5:10])
                        struct.pack_into('<Q', state, 0x184, fields[-1])
                        self._restore_clock_state(state)
        if gba_footer:
            # Patch only the clock registers in a fresh state. Never load a
            # disk-backed CPU state or rewind gameplay to restore a battery.
            state = bytearray(self._serialize())
            if _gba_clock(state):
                state[0x2ac] = gba_footer[7]
                state[0x2b0:0x2b7] = gba_footer[:7]
                self._restore_clock_state(state)

    def _restore_clock_state(self, state):
        native = (C.c_char * len(state)).from_buffer(state)
        if not self._lib.retro_unserialize(native, len(state)):
            raise RuntimeError('mGBA could not restore the cartridge clock')

    def _serialize(self):
        size = self._lib.retro_serialize_size()
        state = C.create_string_buffer(size)
        if not size or not self._lib.retro_serialize(state, size):
            raise RuntimeError(f'{self.library_name or "The core"} could not snapshot the game state')
        return state.raw

    def save(self):
        """Atomically replace this game's cartridge save (RAM plus clock)."""
        if not self._loaded:
            raise RuntimeError('Core is closed')
        if self._save_format is None:
            return
        if self._save_format == 'mgba':
            data = self._mgba_save()
        else:
            ram, ram_size = self._memory(_SAVE_RAM)
            data = C.string_at(ram, ram_size) if ram else b''
            if self._save_format == 'gpsp':
                # gpSP shows 128 KiB whatever the cartridge has; keep the size mGBA wrote.
                if self._save_length:
                    data = data[:self._save_length]
                data += self._save_tail
            elif self._save_format == 'gambatte':
                rtc, rtc_size = self._memory(_RTC)
                if rtc and rtc_size == 8:
                    data += base_time_to_mbc3(C.c_uint64.from_address(rtc).value)
        if data:
            _atomic_write(self._save_path, data)

    def _mgba_save(self):
        ram, ram_size = self._memory(_SAVE_RAM)
        rtc, rtc_size = self._memory(_RTC)
        data = C.string_at(ram, ram_size) if ram else b''
        if rtc and rtc_size == _MBC3_FOOTER.size:
            # The mGBA 0.10 GB state stores the live MBC3 registers and last
            # latch at 0x17f and 0x184. RETRO_MEMORY_RTC only exposes the
            # backing footer, which is stale until the core flushes it.
            state = self._serialize()
            if _mbc3_state(state):
                regs = state[0x17f:0x184]
                last_latch, = struct.unpack_from('<Q', state, 0x184)
                data += _MBC3_FOOTER.pack(*regs, *regs, last_latch)
            else:
                data += C.string_at(rtc, rtc_size)
        elif rtc:
            data += C.string_at(rtc, rtc_size)
        elif self._gba:
            # mGBA 0.10 does not export GBA GPIO RTC via RETRO_MEMORY_RTC.
            # Preserve the registers it emulates; the running clock uses host time.
            state = self._serialize()
            if _gba_clock(state):
                data += state[0x2b0:0x2b7] + state[0x2ac:0x2ad] + _GBA_RTC_TAG
        return data

    def close(self):
        """Release the native game and core; safe to call repeatedly."""
        if not self._owns_slot:
            return
        try:
            try:
                self.netpacket_stop()
            except Exception:
                pass
            if self._loaded:
                if not self._ran:  # Closed before its first frame: some cores crash unloading then
                    self._pressed.clear()
                    self._analog.clear()
                    self._lib.retro_run()
                self._loaded = False
                self._lib.retro_unload_game()
            if self._initialized:
                self._initialized = False
                self._lib.retro_deinit()
        finally:
            try:
                if self._lib is not None:
                    # mGBA 0.10's deinit frees a buffer without clearing its
                    # static pointer. Start with fresh globals on each load.
                    _unload(self._lib._handle)
                    self._lib = None
            finally:
                self._callbacks = ()
                self._net_callbacks = ()
                self.netpacket = None
                self._rom = None
                self._owns_slot = False
                with _LOADED_LOCK:
                    _LOADED.discard(self._key)
