"""Run with python tests/test_macros.py."""
import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Stub GUI and controller imports.
qt = types.ModuleType('PyQt6')
qt.QtCore = types.ModuleType('PyQt6.QtCore')
qt.QtCore.QThreadPool = mock.Mock
sys.modules.setdefault('PyQt6', qt)
sys.modules.setdefault('PyQt6.QtCore', qt.QtCore)
xinput = types.ModuleType('XInput')
for name in ('State', 'get_state', 'get_button_values', 'get_trigger_values', 'get_connected'):
    setattr(xinput, name, None)
sys.modules.setdefault('XInput', xinput)

import eddienput.eddiecontroller as ec

CONFIGS = ROOT / 'eddienput' / 'configs'
SYMBOLS = {'2': 'Down', '6': 'Right', 'LP': 'BtnX', 'MP': 'BtnY', 'HP': 'BtnB', 'beep1': 'low.wav'}
PP = 'LP+MP'
PPP = 'LP+MP+HP'
HELD_PPP = '[LP]+[MP]+[HP]'
TAP_PPP = [[('BtnX', 'tap'), ('BtnY', 'tap'), ('BtnB', 'tap')]]
PRESS_PPP = [[('BtnX', 'press'), ('BtnY', 'press'), ('BtnB', 'press')]]


class Writer:
    def __init__(self):
        self.text = ''

    def write(self, string):
        self.text += string

    def set_color(self, color):
        pass


def frames(script, macros):
    with mock.patch.object(ec, 'symbols_map', SYMBOLS), mock.patch.object(ec, 'macros_map', macros):
        return ec.string_to_frames(script)[:-1]


class ExpansionTests(unittest.TestCase):
    def test_a_name_inside_another_name_in_either_order(self):
        for macros in ({'PP': PP, 'PPP': PPP}, {'PPP': PPP, 'PP': PP}):
            self.assertEqual(frames('PPP', macros), TAP_PPP)
            self.assertEqual(frames('PP', macros), [[('BtnX', 'tap'), ('BtnY', 'tap')]])

    def test_a_bracketed_macro_in_either_order(self):
        for macros in ({'PPP': PPP, '[PPP]': HELD_PPP}, {'[PPP]': HELD_PPP, 'PPP': PPP}):
            self.assertEqual(frames('[PPP]', macros), PRESS_PPP)
            self.assertEqual(frames('PPP', macros), TAP_PPP)

    def test_a_bracketed_macro_does_not_need_the_plain_one(self):
        self.assertEqual(frames('[PPP]', {'[PPP]': HELD_PPP}), PRESS_PPP)

    def test_brackets_around_a_plain_macro(self):
        self.assertEqual(frames('[PPP]', {'PPP': PPP}), [[('BtnX', 'press'), ('BtnY', 'press'), ('BtnB', 'press')]])
        self.assertEqual(frames(']PPP[', {'PPP': PPP}), [[('BtnX', 'release'), ('BtnY', 'release'), ('BtnB', 'release')]])

    def test_macros_can_use_macros_defined_in_any_order(self):
        for macros in ({'PPP': 'PP+HP', 'PP': PP}, {'PP': PP, 'PPP': 'PP+HP'}):
            self.assertEqual(frames('PPP', macros), TAP_PPP)

    def test_a_macro_joined_with_a_symbol(self):
        self.assertEqual(frames('6+PP', {'PP': PP}), [[('Right', 'tap'), ('BtnX', 'tap'), ('BtnY', 'tap')]])

    def test_a_motion_splits_into_frames(self):
        self.assertEqual(frames('QCF+LP', {'QCF': '2 6'}), [[('Down', 'tap')], [('Right', 'tap'), ('BtnX', 'tap')]])

    def test_symbols_containing_a_macro_name_are_left_alone(self):
        self.assertEqual(frames('beep1', {'1': '2+6'}), [[('low.wav', 'tap')]])

    def test_waits_are_not_macros(self):
        self.assertEqual(frames('W2', {'2': '6'}), [[], []])

    def test_macro_values_can_wait(self):
        self.assertEqual(frames('X', {'X': 'LP W2'}), [[('BtnX', 'tap')], [], []])

    def test_a_macro_name_starting_with_w(self):
        self.assertEqual(frames('Wave', {'Wave': 'LP'}), [[('BtnX', 'tap')]])

    def test_held_macros_can_be_combined(self):
        macros = {'A': 'LP+MP', 'B': 'HP'}
        for script in ('[A+B]', '[A]+[B]'):
            self.assertEqual(frames(script, macros), PRESS_PPP)
        self.assertEqual(frames(']A+B[', macros), frames(']A[+]B[', macros))

    def test_a_combined_hold_can_be_a_macro_name(self):
        self.assertEqual(frames('[LP+MP]', {'[LP+MP]': '[HP]'}), [[('BtnB', 'press')]])

    def test_a_wait_without_a_number_is_only_valid_in_macros(self):
        for script in ('W', 'LP W 6', 'LP+W', '[W]'):
            with self.subTest(script=script), self.assertRaisesRegex(ValueError, 'Invalid symbol: W$'):
                frames(script, {})
        self.assertEqual(frames('X', {'X': 'LP W'}), [[('BtnX', 'tap')], []])

    def test_an_empty_playback_is_one_empty_frame(self):
        self.assertEqual(frames('', {}), [[]])

    def test_long_waits_cannot_be_combined(self):
        macros = {'X': 'LP W5'}
        for script in ('W5+LP', 'LP+W5', '[LP+W5]', '[W5]', 'X+MP'):
            with self.subTest(script=script), self.assertRaisesRegex(ValueError, 'W5 cannot be combined'):
                frames(script, macros)
        self.assertEqual(frames('LP+W1', macros), [[('BtnX', 'tap')]])

    def test_circular_macros_are_invalid(self):
        with self.assertRaisesRegex(ValueError, 'Invalid symbol'):
            frames('A', {'A': 'B', 'B': 'A'})


class MacroNameTests(unittest.TestCase):
    def test_valid_names(self):
        ec.validate_macro_names(['PP', '[PP]', ']PP[', '[LP+MP]', '*236', '5'], SYMBOLS)

    def test_names_that_are_not_a_single_command(self):
        for name in ('LP+LK', '[A]+[B]', '6 6', ' PP', '', '[PP'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                ec.validate_macro_names([name], SYMBOLS)

    def test_symbols_cannot_be_remapped(self):
        for name in ('LP', '[LP]', ']LP[', '2'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'already defined as a symbol'):
                ec.validate_macro_names([name], SYMBOLS)


class ShippedConfigTests(unittest.TestCase):
    def test_macro_names_are_valid(self):
        for path in CONFIGS.glob('*.json'):
            with self.subTest(config=path.name):
                config = json.loads(path.read_text())
                ec.validate_macro_names(
                    config['Macros'], {*config['Symbols'], *config['P1_directions'], *config['P2_directions']})

    def test_shipped_playbacks_load(self):
        previous = ec.playbacks_file
        self.addCleanup(setattr, ec, 'playbacks_file', previous)
        for path in (ROOT / 'eddienput' / 'playbacks').glob('*.txt'):
            writer = Writer()
            ec.playbacks_file = str(path)
            with self.subTest(playback=path.name), contextlib.chdir(ROOT / 'eddienput'), \
                    mock.patch.object(ec, 'writer', writer), contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(ec.load_playbacks(), writer.text)

    def expand(self, config, script):
        config = json.loads((CONFIGS / config).read_text())
        symbols = {**config['P2_directions'], **config['Symbols']}
        with mock.patch.object(ec, 'symbols_map', symbols), mock.patch.object(ec, 'macros_map', config['Macros']):
            return ec.string_to_frames(script)[:-1], symbols

    def test_long_motions(self):
        moves, symbols = self.expand('sf.json', '*236236')
        expected = [[(symbols[symbol], 'tap')] for symbol in '236236']
        self.assertEqual(moves, expected)
        moves, symbols = self.expand('sf.json', '*6246')
        self.assertEqual(moves, [[(symbols[symbol], 'tap')] for symbol in '63214' + '6'])

    def test_keyboard_diagonals_inside_motions(self):
        moves, symbols = self.expand('gg_keyboard.json', '*236')
        self.assertEqual(moves, [[(symbols['2'], 'tap')],
                                 [(symbols['2'], 'tap'), (symbols['6'], 'tap')],
                                 [(symbols['6'], 'tap')]])

    def test_keyboard_neutral_releases_both_directions(self):
        moves, symbols = self.expand('gg_keyboard.json', '5')
        self.assertEqual(moves, [[(symbols['2'], 'release'), (symbols['4'], 'release')]])

    def test_every_macro_expands_or_is_rejected(self):
        for path in CONFIGS.glob('*.json'):
            for macro in json.loads(path.read_text())['Macros']:
                with self.subTest(config=path.name, macro=macro):
                    try:
                        self.expand(path.name, macro)
                    except ValueError:
                        pass


class LoadTests(unittest.TestCase):
    def load(self, line, macros=None):
        previous = ec.playbacks_file
        writer = Writer()
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(ec, 'writer', writer):
            config = Path(directory) / 'config.json'
            config.write_text(json.dumps({
                'Symbols': {'LP': 'BtnX', 'MP': 'BtnY', 'HP': 'BtnB'},
                'P1_directions': {'2': {'Dpad': 'down'}},
                'P2_directions': {'2': {'Dpad': 'down'}},
                'Macros': {'PP': PP, 'PPP': PPP, 'QCF': '2 3 6', 'BAD': 'LP+NOPE', '5': ']1[',
                           **(macros or {})},
            }))
            playback = Path(directory) / 'playback.txt'
            playback.write_text(str(config) + '\n\n' + line + '\n')
            ec.playbacks_file = str(playback)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    return ec.load_playbacks(), writer.text
            finally:
                ec.playbacks_file = previous

    def assert_rejected(self, line, message):
        loaded, output = self.load(line)
        self.assertFalse(loaded)
        self.assertIn('Line 3 : ' + message, output)

    def test_valid_macros_load(self):
        self.assertTrue(self.load('PPP W2 [PP] ]PP[')[0])

    def test_a_macro_using_an_unknown_symbol_is_reported(self):
        self.assert_rejected('BAD', 'Invalid symbol: NOPE')

    def test_a_multi_frame_macro_in_brackets_is_reported(self):
        self.assert_rejected('[QCF]', 'Did not find matching ]')

    def test_a_release_macro_in_brackets_is_reported(self):
        self.assert_rejected('[5]', 'Invalid symbol: ]1[')

    def test_an_unknown_symbol_is_reported(self):
        self.assert_rejected('PPPP', 'Invalid symbol: PPPP')

    def test_a_mistyped_wait_is_reported(self):
        self.assert_rejected('LP W 2', 'Invalid symbol: W')

    def test_an_invalid_macro_name_is_reported(self):
        for name in ('LP', 'LP+MP'):
            loaded, output = self.load('HP', {name: 'HP'})
            self.assertFalse(loaded)
            self.assertIn('Invalid macro name', output)
            self.assertIn(name, output)

    def test_an_unclosed_bracket_is_reported(self):
        self.assert_rejected('[LP', 'Did not find matching ]')


if __name__ == '__main__':
    unittest.main()
