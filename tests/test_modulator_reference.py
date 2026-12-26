# =============================================================================
# SYNWAVE - tests/test_modulator_reference.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The DAB modulator of this package against the reference DAB modulator of SYNWAVE, `synwave-dabmod` of SYNWAVE-RF, on
the same ETI(NI): transmission modes, oversampling, symbol window, a recording that loops and the TII of two transmitters.

Skipped unless the environment variable SYNWAVE_DABMOD names that program. SYNTHETIC samples; nothing is transmitted.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))

import numpy as np  # noqa: E402

from synwave_analyzer.dab import eti, modulator, pattern, tables  # noqa: E402

PROGRAM = os.environ.get("SYNWAVE_DABMOD", "")
#: (main id, sub id, level in dB, delay in microseconds)
TRANSMITTERS = ((12, 3, 0.0, 0.0), (40, 9, -6.0, 20.0))


@unittest.skipUnless(PROGRAM, "SYNWAVE_DABMOD does not name synwave-dabmod of SYNWAVE-RF")
class ReferenceModulatorTest(unittest.TestCase):
    def compare(self, mode=1, frames=16, oversample=1, window=None, transmitters=()):
        stream = pattern.eti_stream(frames, mode)
        samples_of_window = round(64 * tables.MODES[mode].guard / tables.MODES[1].guard) if window is None else window
        options = ["--loop", "--no-fir", "--level", str(modulator.RMS), "--window", str(samples_of_window),
                   "--rate", str(tables.SAMPLE_RATE_HZ * oversample), "--no-report"]
        for main, sub, level_db, delay_us in transmitters:
            options += ["--tii", f"{main}:{sub}:{level_db}:{delay_us}"]
        with tempfile.TemporaryDirectory() as folder:
            source, output = Path(folder) / "in.eti", Path(folder) / "out.cf32"
            source.write_bytes(stream)
            done = subprocess.run([PROGRAM, str(source), str(output), *options], capture_output=True, text=True,
                                  timeout=300, check=False)
            self.assertEqual(done.returncode, 0, done.stderr)
            theirs = np.fromfile(output, dtype="<c8").astype(np.complex128)
        ours = np.array(modulator.modulate(eti.read_stream(stream), oversample, window, transmitters))
        self.assertEqual(len(ours), len(theirs))
        difference = float(np.sqrt(np.sum(np.abs(ours - theirs) ** 2) / np.sum(np.abs(ours) ** 2)))
        self.assertLess(difference, 1e-5, f"mode {mode}, oversampling {oversample}, window {samples_of_window}")

    def test_every_transmission_mode(self):
        for mode in (1, 2, 3, 4):
            with self.subTest(mode=mode):
                self.compare(mode=mode)

    def test_oversampling_and_rectangular_symbols(self):
        self.compare(oversample=2, window=0, frames=8)
        self.compare(oversample=4, frames=8)

    def test_two_transmitters_in_the_null_symbol(self):
        self.compare(transmitters=TRANSMITTERS)


if __name__ == "__main__":
    unittest.main()
