# =============================================================================
# SYNWAVE - tests/test_levels.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer.levels import levels  # noqa: E402


class LevelsTest(unittest.TestCase):
    def test_empty_block_has_no_level(self):
        self.assertIsNone(levels([]))

    def test_sine_wave(self):
        rms, peak = levels([math.sin(2 * math.pi * n / 64) for n in range(640)])
        self.assertAlmostEqual(rms, math.sqrt(0.5), places=6)
        self.assertAlmostEqual(peak, 1.0, places=6)


if __name__ == "__main__":
    unittest.main()
