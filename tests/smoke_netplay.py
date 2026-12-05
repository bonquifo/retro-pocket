"""Online play with real cores, on this computer: a room, and one process per player.

    python tests/smoke_netplay.py lockstep ROM CORE PLATFORM [FRAMES] [PLAYERS]
    python tests/smoke_netplay.py link GAMBATTE_CORE

lockstep runs every seat with random input as fast as the inputs arrive and
compares the seats' state checksums (every netplay.CHECK_EVERY frames) and
final states: they must be identical, without resynchronisations. link runs
two small generated Game Boy programs that pass bytes over the link cable
through the room (no game needed). Reads ROMs in place; writes only to temp
folders.
"""
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def serial_rom(master: bool) -> bytes:
    """A Game Boy ROM that transfers bytes over the link cable forever, as games do.

    The master (internal clock) sends 0x42, the other side 0x99. The serial
    interrupt stores what arrived at C000, counts transfers at C001 and starts
    the next one. (Gambatte garbles a byte that is read mid-transfer, so this
    waits for the interrupt, like real games.)
    """
    rom = bytearray(32 * 1024)
    send, control = (0x42, 0x81) if master else (0x99, 0x80)
    rom[0x40] = 0xD9                                    # VBlank: reti
    rom[0x58:0x5B] = bytes((0xC3, 0x00, 0x02))          # Serial: jp $0200
    rom[0x100:0x104] = bytes((0x00, 0xC3, 0x50, 0x01))  # nop; jp $0150
    rom[0x134:0x13F] = b'LINKTEST'.ljust(11, b'\0')
    main = bytes((0xF3, 0x31, 0xFE, 0xFF, 0xAF, 0xEA, 0x00, 0xC0, 0xEA, 0x01, 0xC0, 0xE0, 0x0F, 0x3E, 0x09,
                  0xE0, 0xFF, 0x3E, send, 0xE0, 0x01, 0x3E, control, 0xE0, 0x02, 0xFB, 0x18, 0xFE))
    handler = bytes((0xF5, 0xE5, 0xF0, 0x01, 0xEA, 0x00, 0xC0, 0x21, 0x01, 0xC0, 0x34, 0x3E, send, 0xE0, 0x01,
                     0x3E, control, 0xE0, 0x02, 0xE1, 0xF1, 0xD9))
    rom[0x150:0x150 + len(main)] = main
    rom[0x200:0x200 + len(handler)] = handler
    checksum = 0
    for value in rom[0x134:0x14D]:
        checksum = (checksum - value - 1) & 0xFF
    rom[0x14D] = checksum
    return bytes(rom)


def room(game, players):
    """A hub with the host and guests joined and the game started: (hub, guests, settings per seat)."""
    import lobby
    hub = lobby.Hub('Host', game, upnp=False).start()
    guests = [lobby.Guest(('127.0.0.1', hub.port), f'Guest {i}', game) for i in range(1, players)]
    deadline = time.monotonic() + 10
    while len(hub.state()['members']) < players:
        if time.monotonic() > deadline:
            raise SystemExit('The guests could not join the room')
        time.sleep(0.05)
    settings = [hub.start_game()]
    for guest in guests:
        while not guest.started:
            time.sleep(0.05)
        settings.append(guest.online_settings(guest.started.popleft()))
    return hub, guests, settings


def players(arguments, settings):
    processes = [subprocess.Popen([sys.executable, __file__, *arguments, json.dumps(s)], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                                  env=dict(os.environ, RETRO_POCKET_NETPLAY_LOG='1'))
                 for s in settings]
    return [p.communicate(timeout=900)[0] for p in processes]


def lockstep(rom, core, platform, frames='1800', count='2'):
    game = {'id': 'smoke', 'title': 'Smoke test', 'platform': platform, 'players': int(count)}
    hub, guests, settings = room(game, int(count))
    outputs = players(['_lockstep', rom, core, platform, frames], settings)
    hub.close()
    checks, finals = {}, set()
    for output in outputs:
        for line in output.splitlines():
            if line.startswith('netplay: seat'):
                words = line.split()
                checks.setdefault(int(words[4]), set()).add(words[6])
            elif line.startswith('FINAL'):
                print(line)
                finals.add(line.split()[5])
            elif 'drifted' in line or 'resynchron' in line or 'Traceback' in line or 'Error' in line:
                print(line)
    differing = sorted(frame for frame, values in checks.items() if len(values) > 1)
    print(f'{len(checks)} checkpoints, {len(differing)} differing {differing[:10]}; final states {len(finals)}')
    return 0 if checks and not differing and len(finals) == 1 else 1


def _lockstep_player(rom, core_path, platform, frames, online):
    import handheld_player
    import netplay
    online = json.loads(online)
    rng = random.Random(online['slot'])
    names = ['a', 'b', 'x', 'y', 'up', 'down', 'left', 'right', 'start', 'l', 'r']
    session = netplay.connect(online)
    with tempfile.TemporaryDirectory() as saves:
        core = handheld_player.open_core(Path(rom), Path(core_path), Path(saves), platform, online, session)
        session.start(core)
        started, tick, pressed, analog = time.monotonic(), 0, frozenset(), {}
        while session.frame < int(frames) and time.monotonic() - started < 600:
            tick += 1
            if tick % 7 == 0:
                pressed = frozenset(name for name in names if rng.random() < 0.15)
                analog = {(0, 0): rng.randint(-0x7fff, 0x7fff), (0, 1): rng.randint(-0x7fff, 0x7fff)}
            ran = False
            for _ in range(session.frames_due()):
                inputs = session.exchange((pressed, analog))
                if inputs is None:
                    break
                for port, (buttons, sticks) in inputs.items():
                    core.set_input(port, buttons, sticks)
                core.advance()
                session.after_frame(core)
                ran = True
            if not ran:
                time.sleep(0.001)
        print(f'FINAL seat {session.slot} frame {session.frame} state {zlib.crc32(core.serialize()):08x} '
              f'{session.frame / (time.monotonic() - started):.0f} fps', flush=True)
        end = time.monotonic() + 3  # The others may still need this seat's last inputs
        while time.monotonic() < end:
            session.poll()
            time.sleep(0.01)
        session.close()
        core.close()


def link(core):
    game = {'id': 'pokemon-red', 'title': 'Link test', 'platform': 'GB', 'players': 2}
    hub, guests, settings = room(game, 2)
    outputs = players(['_link', core], settings)
    hub.close()
    results = [next((line for line in output.splitlines() if line.startswith('seat ')), output[-300:])
               for output in outputs]
    print('\n'.join(results))
    ok = results[0].startswith('seat 0 got 99') and results[1].startswith('seat 1 got 42')
    return 0 if ok else 1


def _link_player(core_path, online):
    import ctypes
    import handheld_player
    import netplay
    online = json.loads(online)
    session = netplay.connect(online)
    with tempfile.TemporaryDirectory() as folder:
        rom = Path(folder, 'link.gb')
        rom.write_bytes(serial_rom(master=online['slot'] == 0))
        core = handheld_player.open_core(rom, Path(core_path), Path(folder), 'GB', online, session)
        session.start(core)
        ram, _ = core._memory(2)  # Work RAM: C000 and C001
        seen = None
        started = time.monotonic()
        while time.monotonic() - started < 5:  # Both sides run on: neither leaves while the other reads
            session.frames_due()
            core.set_input(0)
            core.advance()
            data = ctypes.string_at(ram, 2)
            if seen is None and data[1] >= 10:
                seen = data[0]
            time.sleep(1 / 120)
        result = f'{seen:02x} after 10 transfers' if seen is not None else 'nothing'
        print(f'seat {session.slot} got {result}', flush=True)
        session.close()
        core.close()


if __name__ == '__main__':
    command, *rest = sys.argv[1:] or ['help']
    if command == 'lockstep' and len(rest) >= 3:
        sys.exit(lockstep(*rest))
    if command == 'link' and len(rest) == 1:
        sys.exit(link(*rest))
    if command == '_lockstep':
        _lockstep_player(*rest)
    elif command == '_link':
        _link_player(*rest)
    else:
        print(__doc__)
        sys.exit(2)
