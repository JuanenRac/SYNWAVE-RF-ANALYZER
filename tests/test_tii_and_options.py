# =============================================================================
# SYNWAVE - tests/test_tii_and_options.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""TII (EN 300 401 clause 14.8), the curves of the masks, the switches and the simulated faults. All synthetic."""
from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))

from synwave_analyzer import receiver  # noqa: E402
from synwave_analyzer.config import ConfigError  # noqa: E402
from synwave_analyzer.dab import tii  # noqa: E402
from synwave_analyzer.dab.tables import CARRIERS  # noqa: E402
from synwave_analyzer.scene import FAULTS, TRANSMITTERS, Scene  # noqa: E402
from synwave_analyzer.service import Analyzer, NotTunable, retuned  # noqa: E402

FM = receiver.load()
DAB = retuned(FM, {"frequency_hz": 227_360_000})


def measured(config, fault="none"):
    scene = Scene(FM.frequency_hz)
    scene.fault = fault
    return Analyzer(config, lambda: scene.block(config), scene=scene).process(scene.block(config))


class Identification(unittest.TestCase):
    def test_the_patterns_are_the_seventy_words_with_four_ones(self):
        self.assertEqual(len(tii.PATTERNS), 70)
        self.assertEqual((tii.PATTERNS[0], tii.PATTERNS[1], tii.PATTERNS[-1]), (0b00001111, 0b00010111, 0b11110000))

    def test_the_carriers_of_the_first_and_last_identifier(self):
        # Main 0 is 00001111: the last four of the eight groups; sub 0 starts each block of 384 carriers.
        found = tii.carriers(0, 0)
        self.assertEqual(len(found), 16)
        self.assertEqual(found[:4], [-768 + 48 * b for b in (4, 5, 6, 7)])
        self.assertEqual(found[-1], 385 + 48 * 7)
        self.assertEqual(max(tii.carriers(69, 23)), 385 + 46 + 48 * 3)
        for main, sub in ((70, 0), (0, 24), (-1, 0)):
            self.assertRaises(ValueError, tii.carriers, main, sub)

    def test_every_identifier_is_read_back_from_its_own_symbol(self):
        for main, sub in ((0, 0), (33, 11), (69, 23)):
            values = [0j] * CARRIERS
            for k, value in tii.symbol(main, sub).items():
                values[tii.index_of(k)] = value
            found = tii.detect(values)
            self.assertEqual([(f["main_id"], f["sub_id"]) for f in found], [(main, sub)])
            self.assertAlmostEqual(found[0]["delay_us"], 0.0, places=1)

    def test_two_patterns_on_one_comb_are_not_told_apart(self):
        values = [0j] * CARRIERS
        for main in (0, 69):
            for k, value in tii.symbol(main, 5).items():
                values[tii.index_of(k)] = value
        self.assertEqual([(f["main_id"], f["sub_id"]) for f in tii.detect(values)], [(None, 5)])

    def test_silence_holds_no_transmitter(self):
        self.assertEqual(tii.detect([0j] * CARRIERS), [])


class Scenes(unittest.TestCase):
    def test_the_two_transmitters_of_the_simulated_network_are_found_with_level_and_delay(self):
        report = measured(DAB)["dab"]
        self.assertTrue(report["simulated"])
        found = report["tii"]["transmitters"]
        self.assertEqual([(f["main_id"], f["sub_id"]) for f in found], [(t[0], t[1]) for t in TRANSMITTERS])
        self.assertAlmostEqual(found[1]["level_db"], -12.0, delta=1.0)
        self.assertAlmostEqual(found[1]["delay_us"] - found[0]["delay_us"], 40.0, delta=3.0)
        self.assertGreater(report["mer_db"], 30.0)
        self.assertLess(report["impulse_response"]["outside_guard_db"], -30.0)
        self.assertEqual(len(report["mask"]["trace"]["offset_hz"]), len(report["mask"]["trace"]["level_db"]))
        self.assertLessEqual(len(report["mask"]["trace"]["offset_hz"]), 301)

    def test_without_identification_none_is_listed(self):
        self.assertEqual(measured(DAB, "no_tii")["dab"]["tii"]["transmitters"], [])

    def test_the_simulated_faults_show_in_the_figures(self):
        self.assertLess(measured(DAB, "weak_signal")["dab"]["mer_db"], 15.0)
        self.assertGreater(measured(DAB, "echo")["dab"]["impulse_response"]["outside_guard_db"], -10.0)
        self.assertFalse(measured(DAB, "spectral_regrowth")["dab"]["mask"]["masks"]["other_cases"]["passed"])
        self.assertAlmostEqual(measured(DAB, "frequency_error")["dab"]["sync"]["frequency_offset_hz"], 2000.0, delta=50.0)
        self.assertGreater(measured(FM, "over_deviation")["fm"]["peak_deviation_hz"], 80_000.0)
        self.assertFalse(measured(FM, "spectral_regrowth")["fm"]["mask"]["passed"])
        self.assertAlmostEqual(measured(FM, "frequency_error")["fm"]["carrier_offset_hz"], 3000.0, delta=50.0)

    def test_without_a_fault_the_fm_station_is_within_its_mask(self):
        report = measured(FM)["fm"]
        self.assertTrue(report["mask"]["passed"])
        self.assertTrue(report["mask"]["trace"]["offset_hz"])


class Switches(unittest.TestCase):
    def analyzer(self, config=DAB):
        scene = Scene(FM.frequency_hz)
        return Analyzer(config, lambda: scene.block(config), tuner=lambda c: lambda: scene.block(c), scene=scene)

    def test_a_part_switched_off_is_null(self):
        analyzer = self.analyzer()
        analyzer.set_options({"features": {"dab_tii": False, "dab_constellation": False, "dab_impulse_response": False,
                                           "dab_mask": False}})
        self.assertTrue(analyzer.step())
        report = analyzer.answer("/api/v1/analyzer/dab")["dab"]
        for name in ("tii", "constellation", "impulse_response", "mask"):
            self.assertIsNone(report[name], name)

    def test_the_fm_figures_can_be_switched_off(self):
        analyzer = Analyzer(FM, lambda: Scene(FM.frequency_hz).block(FM))
        self.assertTrue(analyzer.answer("/api/v1/analyzer")["options"]["features"]["fm_figures"])
        analyzer.set_options({"features": {"fm_figures": False}})
        self.assertTrue(analyzer.step())
        self.assertEqual(analyzer.answer("/api/v1/analyzer/fm")["fm"], {"status": "off"})

    def test_a_fault_is_put_in_the_synthetic_signal_and_said(self):
        analyzer = self.analyzer()
        answer = analyzer.set_options({"simulation_fault": "no_tii"})
        self.assertEqual(answer["simulation"], {"available": True, "fault": "no_tii", "faults": list(FAULTS)})
        self.assertTrue(analyzer.step())
        self.assertEqual(analyzer.answer("/api/v1/analyzer/dab")["dab"]["tii"]["transmitters"], [])

    def test_what_is_not_understood_is_refused(self):
        for body in ({}, {"other": 1}, {"features": {"nope": True}}, {"features": {"fm_mask": 1}}, {"simulation_fault": "fire"}):
            self.assertRaises(ConfigError, self.analyzer().set_options, body)

    def test_nothing_but_a_synthetic_signal_takes_a_fault(self):
        analyzer = Analyzer(DAB, lambda: None)
        self.assertRaises(NotTunable, analyzer.set_options, {"simulation_fault": "echo"})
        self.assertFalse(analyzer._options()["simulation"]["available"])
        off = self.analyzer(replace(DAB, simulation_faults=False))
        self.assertRaises(NotTunable, off.set_options, {"simulation_fault": "echo"})

    def test_tuning_to_dab_takes_the_width_dab_needs_and_back(self):
        self.assertEqual(DAB.sample_rate_hz, 2_048_000)
        self.assertEqual(retuned(DAB, {"frequency_hz": FM.frequency_hz}).sample_rate_hz, 1_024_000)


if __name__ == "__main__":
    unittest.main()
