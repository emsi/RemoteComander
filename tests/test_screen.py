"""Contrast checks for terminal text, including the password dialog."""
import curses
import unittest

from remotecomander.screen import PALETTE_256, PALETTE_ANSI


def luminance(index):
    """Relative luminance of an xterm color cube or grayscale entry."""
    if index < 232:
        levels = (0, 95, 135, 175, 215, 255)
        rgb = [levels[(index - 16) // step % 6] for step in (36, 6, 1)]
    else:
        rgb = [8 + 10 * (index - 232)] * 3

    def linear(channel):
        x = channel / 255
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4

    r, g, b = map(linear, rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


class ContrastTests(unittest.TestCase):
    def test_indexed_text_contrast(self):
        for role, pair in PALETTE_256.items():
            with self.subTest(role=role):
                self.assertTrue(all(16 <= i <= 255 for i in pair))
                dark, light = sorted(map(luminance, pair))
                self.assertGreaterEqual((light + 0.05) / (dark + 0.05), 7)

    def test_basic_terminal_dialog_uses_black_and_white(self):
        self.assertEqual(PALETTE_ANSI.keys(), PALETTE_256.keys())
        for role in ("title", "input", "box"):
            self.assertEqual(set(PALETTE_ANSI[role]), {curses.COLOR_BLACK, curses.COLOR_WHITE})
