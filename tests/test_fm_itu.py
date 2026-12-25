# =============================================================================
# SYNWAVE - tests/test_fm_itu.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Occupancy, the mask of ITU-R SM.1268 and the deviation history, on SYNTHETIC signals only."""
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import receiver  # noqa: E402
from synwave_analyzer.fm_itu import FmMonitor, mask_result, occupied, rbw_spectra, view_of  # noqa: E402
from synwave_analyzer.scene import Scene  # noqa: E402
from synwave_analyzer.service import API, Analyzer  # noqa: E402

RATE = 1_024_000.0
VIEW = view_of(RATE, -100_000.0)


def carrier(deviation_hz, tone_hz=1000.0, count=102_400, offset_hz=-100_000.0):
    """A SYNTHETIC FM carrier with one tone."""
    at = np.arange(count) / RATE
    phase = 2.0 * math.pi * offset_hz * at - deviation_hz / tone_hz * np.cos(2.0 * math.pi * tone_hz * at)
    return np.exp(1j * phase)


class SpectrumTest(unittest.TestCase):
    def test_a_station_within_its_deviation_passes_the_mask(self):
        offsets, top, mean = rbw_spectra(carrier(40_000.0), RATE, -100_000.0)
        found = mask_result(offsets, top, 0.1, VIEW)
        self.assertIs(found["passed"], True)
        self.assertFalse(found["complete"])
        self.assertGreater(found["worst_margin_db"], -0.01)
        width = occupied(offsets, mean, VIEW)["obw_99_hz"]
        self.assertTrue(70_000 < width < 110_000, width)

    def test_twice_the_deviation_fails_it(self):
        offsets, top, _ = rbw_spectra(carrier(150_000.0), RATE, -100_000.0)
        found = mask_result(offsets, top, 400.0, VIEW)
        self.assertIs(found["passed"], False)
        self.assertTrue(found["complete"])
        self.assertLess(found["worst_margin_db"], 0.0)

    def test_noise_near_the_limit_gives_no_verdict(self):
        noise = np.random.default_rng(1).normal(size=(2, 102_400)) * 0.05
        offsets, top, _ = rbw_spectra(carrier(40_000.0) + noise[0] + 1j * noise[1], RATE, -100_000.0)
        self.assertIsNone(mask_result(offsets, top, 0.1, VIEW)["passed"])

    def test_what_is_not_in_view_is_not_judged(self):
        offsets, top, _ = rbw_spectra(carrier(40_000.0, offset_hz=450_000.0), RATE, 450_000.0)
        self.assertEqual(mask_result(offsets, top, 0.1, view_of(RATE, 450_000.0))["reason"], "out_of_view")


class HistoryTest(unittest.TestCase):
    def test_statistics_and_lines_of_each_interval(self):
        with tempfile.TemporaryDirectory() as folder:
            monitor = FmMonitor(10.0, folder)
            mpx = 60_000.0 * np.sin(np.linspace(0.0, 500.0, 25_600))
            figures = {"mpx_power_dbr": 1.0, "pilot_deviation_hz": 6750.0, "rds_deviation_hz": None}
            window = {"power_dbr": 0.5, "complete": True}
            for when in (0.0, 1.0, 11.0):
                monitor.add(when, mpx, 256_000.0, figures, window, {"frequency_hz": 98_000_000, "simulated": True})
            found = monitor.statistics()
            self.assertEqual(found["samples"], 3 * 25_600)
            self.assertEqual(found["over_77k_fraction"], 0.0)
            self.assertIsNone(found["deviation_passed"], "fifteen minutes were not observed")
            self.assertIs(found["mpx_passed"], False)
            self.assertAlmostEqual(found["distribution"]["share_at_or_above"][0], 1.0)
            monitor.add(12.0, mpx * 1.5, 256_000.0, figures, None, {"frequency_hz": 98_000_000, "simulated": True})
            self.assertIs(monitor.statistics()["deviation_passed"], False)
            monitor.flush()
            lines = [json.loads(line) for line in next(Path(folder).glob("fm-*.jsonl")).read_text().splitlines()]
            self.assertEqual([line["blocks"] for line in lines], [2, 2])
            self.assertEqual(lines[0]["mpx_power_dbr"], 1.0)
            monitor.reset(history=True)
            self.assertEqual(monitor.document()["series"], [])
            self.assertEqual(monitor.statistics()["samples"], 0)


class ServiceTest(unittest.TestCase):
    def test_off_as_it_comes_and_switched_on_at_run_time(self):
        config = receiver.load(block_seconds=0.3, listen_port=0)
        self.assertFalse(config.fm_itu or config.fm_history)
        scene = Scene(config.frequency_hz)
        analyzer = Analyzer(config, lambda: scene.block(config), scene=scene)
        self.assertTrue(analyzer.step())
        self.assertNotIn("itu", analyzer.answer(API + "/fm")["fm"])
        self.assertEqual(analyzer.answer(API + "/fm/history")["fm_history"]["series"], [])
        analyzer.set_options({"features": {"fm_itu": True, "fm_history": True}})
        self.assertTrue(analyzer.step())
        fm = analyzer.answer(API + "/fm")["fm"]
        self.assertEqual(fm["itu"]["mask"]["standard"], "ITU-R SM.1268 Annex 1")
        self.assertGreater(fm["itu"]["occupancy"]["obw_99_hz"], 20_000)
        history = analyzer.answer(API + "/fm/history")["fm_history"]
        self.assertTrue(history["enabled"])
        self.assertEqual(history["series"][-1]["simulated"], True)
        self.assertGreater(history["statistics"]["samples"], 0)
        json.dumps(history, allow_nan=False)
        analyzer.set_options({"features": {"fm_history": False}})
        self.assertEqual(analyzer.fm_monitor.statistics()["samples"], 0)


if __name__ == "__main__":
    unittest.main()
