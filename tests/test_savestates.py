"""Save states (savestates.py) and the built-in player's side of the library's commands (handheld_player)."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
os.environ.setdefault('SDL_AUDIODRIVER', 'dummy')

import handheld_player  # noqa: E402
import savestates  # noqa: E402


class SlotFileTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'saves' / 'game'

    def test_four_slots_and_nothing_else(self):
        self.assertEqual(savestates.slot_path(self.folder, 0), self.folder / 'states' / 'slot1.state')
        self.assertEqual(savestates.slot_path(self.folder, 3), self.folder / 'states' / 'slot4.state')
        for bad in (-1, 4, 1.0, '1', None, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                savestates.slot_path(self.folder, bad)

    def test_slots_say_when_each_was_saved(self):
        self.assertEqual(savestates.slots(self.folder), [None] * 4)
        savestates.write_file(savestates.slot_path(self.folder, 2), b'state')
        times = savestates.slots(self.folder)
        self.assertEqual([t is None for t in times], [True, True, False, True])
        self.assertAlmostEqual(times[2], time.time(), delta=60)

    def test_a_state_loads_only_into_the_core_that_made_it(self):
        data = savestates.pack('mgba', 'GBA', b'\x00\x01machine\n\xff')
        self.assertTrue(data.startswith(savestates.MAGIC))
        self.assertEqual(savestates.unpack(data, 'mgba'), b'\x00\x01machine\n\xff')
        with self.assertRaisesRegex(ValueError, 'another emulator'):
            savestates.unpack(data, 'snes9x')
        with self.assertRaisesRegex(ValueError, "isn't a Retro Pocket save state"):
            savestates.unpack(b'RIFF something else', 'mgba')
        with self.assertRaisesRegex(ValueError, 'damaged'):
            savestates.unpack(savestates.MAGIC + b'{not json}\nrest', 'mgba')
        with self.assertRaisesRegex(ValueError, 'damaged'):  # No end to the header within MAX_HEADER
            savestates.unpack(savestates.MAGIC + b'x' * (savestates.MAX_HEADER + 10), 'mgba')
        with self.assertRaisesRegex(ValueError, 'another emulator'):  # A header that isn't an object
            savestates.unpack(savestates.MAGIC + b'["mgba"]\nrest', 'mgba')

    def test_json_files_are_replaced_whole_and_read_safely(self):
        path = self.folder / savestates.CONTROL
        self.assertIsNone(savestates.read_json(path))
        savestates.write_json(path, {'seq': 1, 'command': 'save', 'slot': 0})
        self.assertEqual(savestates.read_json(path), {'seq': 1, 'command': 'save', 'slot': 0})
        savestates.write_json(path, {'seq': 2})
        self.assertEqual(savestates.read_json(path), {'seq': 2})
        self.assertEqual([p.name for p in self.folder.iterdir()], [savestates.CONTROL])  # No temporary left
        path.write_text('[1, 2]')
        self.assertIsNone(savestates.read_json(path))
        path.write_text('{"half')
        self.assertIsNone(savestates.read_json(path))

    def test_clear_forgets_commands_and_answers_but_keeps_states(self):
        savestates.write_json(self.folder / savestates.CONTROL, {'seq': 5})
        savestates.write_json(self.folder / savestates.REPLY, {'seq': 5})
        savestates.write_file(savestates.slot_path(self.folder, 0), b'state')
        savestates.clear(self.folder)
        savestates.clear(self.folder)  # Nothing there: still fine
        self.assertFalse((self.folder / savestates.CONTROL).exists())
        self.assertFalse((self.folder / savestates.REPLY).exists())
        self.assertTrue(savestates.slot_path(self.folder, 0).is_file())


class ControlTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def command(self, seq, command='save', slot=0):
        savestates.write_json(self.folder / savestates.CONTROL, {'seq': seq, 'command': command, 'slot': slot})

    def test_a_command_from_before_the_game_started_is_never_acted_on(self):
        self.command(7)
        control = handheld_player.Control(self.folder, 'mgba', 'GB')
        self.assertIsNone(control.poll(1.0))
        self.command(8, 'load', 1)
        self.assertEqual(control.poll(2.0), {'seq': 8, 'command': 'load', 'slot': 1})
        self.assertIsNone(control.poll(3.0))  # Taken once

    def test_looks_for_commands_a_few_times_a_second(self):
        control = handheld_player.Control(self.folder, 'mgba', 'GB')
        self.assertIsNone(control.poll(10.0))
        self.command(1)
        self.assertIsNone(control.poll(10.0 + control.EVERY / 2))
        self.assertEqual(control.poll(10.0 + control.EVERY)['seq'], 1)

    def test_bad_numbers_count_as_no_command(self):
        control = handheld_player.Control(self.folder, 'mgba', 'GB')
        for seq in (-1, '3', 2.5, None, True):
            savestates.write_json(self.folder / savestates.CONTROL, {'seq': seq, 'command': 'save', 'slot': 0})
            self.assertIsNone(control.poll(time.monotonic() + 100), repr(seq))
            control.next_check = 0

    def test_reply_says_whether_states_can_be_used(self):
        handheld_player.Control(self.folder, 'mgba', 'GB').reply(3, True, 'Saved to slot 1')
        self.assertEqual(savestates.read_json(self.folder / savestates.REPLY), {
            'seq': 3, 'ok': True, 'message': 'Saved to slot 1', 'ready': True, 'states': True, 'pid': os.getpid()})
        handheld_player.Control(self.folder, 'mgba', 'GB', states=False).reply(0)
        self.assertFalse(savestates.read_json(self.folder / savestates.REPLY)['states'])


class FakeCore:
    def __init__(self):
        self.machine, self.resets = b'first', 0

    def serialize(self):
        return self.machine

    def unserialize(self, data):
        self.machine = bytes(data)

    def reset(self):
        self.resets += 1


class FakeWindow:
    focused = 0

    def focus(self):
        self.focused += 1


class PlayerCommandTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.player = self.make_player(states=True)
        self.enterContext(patch.object(handheld_player.traceback, 'print_exc'))  # Expected failures, quietly

    def make_player(self, states, core_name='mgba'):
        player = handheld_player.Player.__new__(handheld_player.Player)  # Without its window and core
        player.core, player.window = FakeCore(), FakeWindow()
        player.control = handheld_player.Control(self.folder, core_name, 'GBA', states=states)
        player.held_keys, player.held_mouse = {'a'}, {1}
        return player

    def test_save_then_load_brings_the_game_back(self):
        player = self.player
        self.assertEqual(player.command({'command': 'save', 'slot': 1}), (True, 'Saved to slot 2'))
        data = savestates.slot_path(self.folder, 1).read_bytes()
        self.assertEqual(savestates.unpack(data, 'mgba'), b'first')
        self.assertEqual(json.loads(data[len(savestates.MAGIC):].split(b'\n')[0])['platform'], 'GBA')
        player.core.machine = b'later'
        self.assertEqual(player.command({'command': 'load', 'slot': 1}), (True, 'Loaded slot 2'))
        self.assertEqual(player.core.machine, b'first')
        self.assertEqual((player.held_keys, player.held_mouse), (set(), set()))  # No key stays held

    def test_empty_slots_bad_slots_and_other_cores(self):
        player = self.player
        self.assertEqual(player.command({'command': 'load', 'slot': 0}), (False, 'Slot 1 is empty'))
        ok, message = player.command({'command': 'save', 'slot': 9})
        self.assertFalse(ok)
        self.assertIn('no save slot', message)
        savestates.write_file(savestates.slot_path(self.folder, 3), savestates.pack('snes9x', 'SNES', b'x'))
        ok, message = player.command({'command': 'load', 'slot': 3})
        self.assertFalse(ok)
        self.assertIn('another emulator', message)
        self.assertEqual(player.core.machine, b'first')

    def test_reset_focus_and_unknown_commands(self):
        player = self.player
        self.assertEqual(player.command({'command': 'reset'}), (True, 'Game reset'))
        self.assertEqual(player.core.resets, 1)
        self.assertEqual(player.command({'command': 'focus'}), (True, ''))
        self.assertEqual(player.window.focused, 1)
        self.assertEqual(player.command({'command': 'eject'}),
                         (False, "Retro Pocket's game window doesn't know that command"))

    def test_online_play_takes_focus_only(self):
        player = self.make_player(states=False)
        for command in ({'command': 'save', 'slot': 0}, {'command': 'load', 'slot': 0}, {'command': 'reset'}):
            self.assertEqual(player.command(command), (False, "Save states aren't available during online play"))
        self.assertEqual(player.core.resets, 0)
        self.assertFalse(savestates.slot_path(self.folder, 0).exists())
        self.assertEqual(player.command({'command': 'focus'}), (True, ''))

    def test_take_commands_answers_the_library(self):
        player = self.player
        player.note, player.note_until = '', 0
        savestates.write_json(self.folder / savestates.CONTROL, {'seq': 1, 'command': 'save', 'slot': 0})
        player.take_commands()
        reply = savestates.read_json(self.folder / savestates.REPLY)
        self.assertEqual((reply['seq'], reply['ok'], reply['message']), (1, True, 'Saved to slot 1'))
        self.assertEqual(player.note, 'Saved to slot 1')  # Also shown in the game's window


if __name__ == '__main__':
    unittest.main()
