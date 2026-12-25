# =============================================================================
# SYNWAVE - tests/test_fm.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import math
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer.fm import MpxPowerWindow, analyse, demodulate, synthesize_fm  # noqa: E402
from synwave_analyzer.measure import MeasureError  # noqa: E402
from synwave_analyzer.rds import subcarrier_deviation  # noqa: E402

RATE = 256000.0
COUNT = 16385  # 16384 frequency values


def measured(**parts):
    return analyse(synthesize_fm(RATE, COUNT, **parts), RATE)


class FmTest(unittest.TestCase):
    def test_the_signal_of_the_generator_reads_as_the_generator_reads_it(self):
        # The simulated multiplex of SYNWAVE-BROADCAST: 1 kHz at 30 kHz left, 400 Hz at 15 kHz right, a pilot of
        # 6750 Hz and an RDS of 2000 Hz. Its own tests expect the same pilot, RDS and power under the same names.
        rate, count = 256000.0, 128001
        t = np.arange(count) / rate
        left, right = 30000.0 * np.sin(2 * np.pi * 1000.0 * t), 15000.0 * np.sin(2 * np.pi * 400.0 * t)
        audio = (left + right) / 2 + (left - right) / 2 * np.sin(2 * np.pi * 38000.0 * t)
        samples = synthesize_fm(rate, count, pilot_hz=6750.0, rds_hz=2000.0, extra=audio.tolist())
        m = analyse(samples, rate)
        self.assertAlmostEqual(m.pilot_deviation_hz, 6750.0, delta=100.0)
        self.assertAlmostEqual(m.pilot_frequency_hz, 19000.0, delta=0.2)
        self.assertAlmostEqual(m.mpx_power_dbr, 1.14, delta=0.1)
        self.assertGreater(m.peak_deviation_hz, 30000.0)
        self.assertLess(m.peak_deviation_hz, 40000.0)
        frequency = np.asarray(demodulate(samples, rate))
        self.assertAlmostEqual(subcarrier_deviation((frequency - m.carrier_offset_hz).tolist(), rate), 2000.0, delta=200.0)

    def test_the_power_window_averages_powers_and_keeps_the_last_sixty_seconds(self):
        window = MpxPowerWindow()
        first = window.add(30.0, 3.0103)
        self.assertEqual((first["covered_s"], first["complete"]), (30.0, False))
        second = window.add(30.0, 0.0)
        self.assertEqual((second["covered_s"], second["complete"]), (60.0, True))
        self.assertAlmostEqual(second["power_dbr"], 10.0 * math.log10(1.5), places=3)
        self.assertAlmostEqual(window.add(30.0, 0.0)["power_dbr"], 0.0, places=6)
        self.assertIsNone(MpxPowerWindow().add(1.0, None)["power_dbr"])

    def test_an_unmodulated_carrier_reads_its_offset_and_nothing_else(self):
        m = measured(offset_hz=1500.0)
        self.assertAlmostEqual(m.carrier_offset_hz, 1500.0, places=6)
        self.assertLess(m.peak_deviation_hz, 1e-3)
        self.assertLess(m.pilot_deviation_hz, 1e-3)
        self.assertFalse(m.over_deviation)

    def test_a_pilot_is_read_at_its_deviation_and_outside_the_other_bands(self):
        m = measured(pilot_hz=6750.0)
        self.assertAlmostEqual(m.pilot_deviation_hz, 6750.0, delta=10.0)
        self.assertAlmostEqual(m.peak_deviation_hz, 6750.0, delta=50.0)
        self.assertLess(m.stereo_band_rms_hz, 20.0)
        self.assertLess(m.rds_band_rms_hz, 20.0)

    def test_stereo_and_rds_fall_in_their_own_bands(self):
        # A product of two sines of amplitude A has an RMS of A / 2.
        stereo = measured(difference_hz=30000.0)
        self.assertAlmostEqual(stereo.stereo_band_rms_hz, 15000.0, delta=300.0)
        self.assertLess(stereo.rds_band_rms_hz, 50.0)
        self.assertLess(stereo.pilot_deviation_hz, 50.0)
        rds = measured(rds_hz=2000.0)
        self.assertAlmostEqual(rds.rds_band_rms_hz, 1000.0, delta=50.0)
        self.assertLess(rds.stereo_band_rms_hz, 20.0)

    def test_mpx_power_is_zero_dbr_for_a_tone_of_19_khz_deviation(self):
        m = measured(mono_hz=19000.0)
        self.assertAlmostEqual(m.mpx_power_dbr, 0.0, delta=0.05)
        self.assertFalse(m.bs412_window_complete)
        self.assertAlmostEqual(m.duration_s, 0.064)

    def test_over_deviation_is_flagged_above_75_khz(self):
        self.assertFalse(measured(mono_hz=74000.0).over_deviation)
        self.assertTrue(measured(mono_hz=76000.0).over_deviation)

    def test_refused_input(self):
        with self.assertRaises(MeasureError):
            demodulate([1 + 0j, 1 + 0j], 100000.0)
        with self.assertRaises(MeasureError):
            demodulate([1 + 0j], RATE)
        with self.assertRaises(MeasureError):
            demodulate([1 + 0j, 0j], RATE)
        with self.assertRaises(MeasureError):
            demodulate([1 + 0j, complex(math.nan, 0.0)], RATE)
        with self.assertRaises(MeasureError):
            analyse(synthesize_fm(RATE, 100), RATE)


if __name__ == "__main__":
    unittest.main()
