"""Save states for the built-in player (handheld_player.py), and how the library asks for them.

Four slots per game, in ``saves/<game id>/states/slot1.state`` to ``slot4.state``:
a short header naming the core that made the state, then the core's own
serialized machine. A state only loads into the same core (``unpack``).

The library and the player talk through two small JSON files in the game's
save folder, so no network port or extra process is involved:

  - ``.player-control.json``: the library's latest command,
    ``{"seq": 3, "command": "save", "slot": 1}``. Commands are save, load,
    reset and focus (bring the game's window to the front).
  - ``.player-reply.json``: the player's answer, ``{"seq": 3, "ok": true,
    "message": "Saved to slot 2", "ready": true, "states": true, "pid": 1234}``.
    The player writes one with ``seq`` 0 as soon as the game runs; ``states``
    says whether it takes save state commands (not during online play).

The library deletes both files before it starts a game, and numbers its
commands from 1, so nothing left over from an earlier game is acted on.
"""
import json
import os
from pathlib import Path
import tempfile
import time

CONTROL = '.player-control.json'
REPLY = '.player-reply.json'
FOLDER = 'states'
SLOTS = 4
MAGIC = b'RETRO-POCKET-STATE 1\n'
MAX_HEADER = 4096
COMMANDS = ('save', 'load', 'reset', 'focus')


def slot_path(save_dir, slot: int) -> Path:
    if type(slot) is not int or not 0 <= slot < SLOTS:
        raise ValueError(f'There is no save slot {slot!r}')
    return Path(save_dir) / FOLDER / f'slot{slot + 1}.state'


def slots(save_dir):
    """When each slot was saved (seconds since the epoch), or None for an empty slot."""
    times = []
    for slot in range(SLOTS):
        try:
            times.append(slot_path(save_dir, slot).stat().st_mtime)
        except OSError:
            times.append(None)
    return times


def pack(core_name: str, platform, state: bytes) -> bytes:
    header = json.dumps({'core': core_name, 'platform': platform, 'saved': time.time()}).encode()
    return MAGIC + header + b'\n' + bytes(state)


def unpack(data: bytes, core_name: str) -> bytes:
    """The core's state from a slot file; ValueError when it isn't one, or another core made it."""
    if not data.startswith(MAGIC):
        raise ValueError("This isn't a Retro Pocket save state")
    end = data.find(b'\n', len(MAGIC), len(MAGIC) + MAX_HEADER)
    if end < 0:
        raise ValueError('This save state is damaged')
    try:
        header = json.loads(data[len(MAGIC):end])
    except ValueError:
        raise ValueError('This save state is damaged') from None
    if not isinstance(header, dict) or header.get('core') != core_name:
        raise ValueError('This save state was made by another emulator, so it can\'t be loaded here')
    return data[end + 1:]


def write_file(path: Path, data: bytes):
    """Replace ``path`` in one step; on Windows, retry while the other side has it open for a moment."""
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.rp-', delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(data)
        except BaseException:
            output.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        for attempt in range(40):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(0.025)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path: Path, data: dict):
    write_file(path, json.dumps(data).encode())


def read_json(path: Path):
    """The file's JSON object, or None when it is missing, being replaced or not an object."""
    try:
        with open(path, 'rb') as file:
            data = json.loads(file.read(64 * 1024))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def clear(save_dir):
    """Forget any command and answer left from an earlier game (the library, before a start)."""
    for name in (CONTROL, REPLY):
        try:
            (Path(save_dir) / name).unlink()
        except FileNotFoundError:
            pass
