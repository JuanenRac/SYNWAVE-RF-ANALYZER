# =============================================================================
# SYNWAVE - tests/test_base_features.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Signal list, traces, signal to noise, DAB impulse response and constellation, sweep and log. All on SYNTHETIC signals."""
import cmath
import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import logbook, receiver  # noqa: E402
from synwave_analyzer.__main__ import main  # noqa: E402
from synwave_analyzer.dab import eti, modulator, pattern  # noqa: E402
from synwave_analyzer.dab.receiver import analyse as dab_analyse  # noqa: E402
from synwave_analyzer.measure import MeasureError  # noqa: E402
from synwave_analyzer.scene import synthetic_block  # noqa: E402
from synwave_analyzer.service import Analyzer  # noqa: E402
from synwave_analyzer.signals import band_of, detect  # noqa: E402
from synwave_analyzer.spectrum import channel, power_spectrum  # noqa: E402
from synwave_analyzer.sweep import sweep  # noqa: E402

FM = receiver.load(block_seconds=0.3, listen_port=0)
DAB = receiver.load(receiver.DEFAULT_PATH.with_name("dab_receiver.json"), listen_port=0)
BLOCK = synthetic_block(FM)


class DetectorTest(unittest.TestCase):
    def test_bands_and_blocks_are_named(self):
        self.assertEqual(band_of(98e6), ("fm_broadcast", None))
        self.assertEqual(band_of(227_360_000), ("dab_band_iii", "12C"))
        self.assertEqual(band_of(228_200_000), ("dab_band_iii", None))
        self.assertEqual(band_of(400e6), (None, None))

    def test_the_station_is_listed_and_noise_alone_is_not(self):
        result = Analyzer(FM, lambda: BLOCK).process(BLOCK)
        self.assertEqual(len(result["signals"]), 1)
        signal = result["signals"][0]
        self.assertEqual((signal["band"], signal["partial"]), ("fm_broadcast", False))
        self.assertAlmostEqual(signal["frequency_hz"], 98e6, delta=20_000)
        noise = synthetic_block(FM, level=0.0, noise=0.1, count=100_000)
        self.assertEqual(Analyzer(FM, lambda: noise).process(noise)["signals"], [])
        self.assertEqual(detect(0.0, 1000.0, [], 1.5, 10.0, 0.0), [])

    def test_the_estimated_signal_to_noise_of_a_known_signal(self):
        # Carrier 0.5 (power 0.25); noise 0.005 in I and Q over 1.024 MHz, so 9.8e-6 in the 200 kHz channel: 44.1 dB.
        spectrum = power_spectrum(BLOCK.samples, BLOCK.sample_rate_hz, 1024, 64)
        self.assertAlmostEqual(channel(spectrum, -250_000.0, 200_000.0).snr_estimate_db, 44.1, delta=1.0)
        self.assertIsNone(channel(spectrum, 200_000.0, 100_000.0).snr_estimate_db)
        self.assertIsNone(channel(spectrum, 0.0, 1_024_000.0).snr_estimate_db)

    def test_settings_without_the_new_keys_are_still_read(self):
        raw = json.loads(receiver.DEFAULT_PATH.read_text(encoding="utf-8"))
        del raw["detect_threshold_db"], raw["detect_min_width_hz"]
        self.assertEqual(receiver.parse(raw).detect_threshold_db, 10.0)


class DabExpertTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clean = modulator.modulate(eti.read_stream(pattern.eti_stream(12)), 1, 64)

    def report(self, samples):
        report = dab_analyse(samples, 2_048_000.0)
        self.assertEqual(report["status"], "ok")
        return report

    def test_signal_to_noise_follows_the_noise_that_was_added(self):
        for added in (15.0, 25.0):
            noisy = modulator.impair(self.clean, 2_048_000.0, added)
            self.assertAlmostEqual(self.report(noisy)["snr_db"], added, delta=1.0)
        self.assertIsNone(self.report(self.clean)["snr_db"])

    def test_an_echo_shows_in_the_impulse_response(self):
        echo = [v + (0.5 * self.clean[i - 100] if i >= 100 else 0j) for i, v in enumerate(self.clean)]
        response = self.report(echo)["impulse_response"]
        levels = response["level_db"]
        main_path = round(-response["first_us"] / response["step_us"])
        self.assertEqual(levels[main_path], 0.0)
        self.assertAlmostEqual(levels[main_path + 100], -6.0, delta=0.5)
        self.assertLess(levels[main_path + 50], -20.0)

    def test_the_constellation_sits_on_the_four_points(self):
        points = self.report(self.clean)["constellation"]
        self.assertEqual((len(points["i"]), len(points["q"])), (384, 384))
        for i, q in zip(points["i"], points["q"]):
            turns = (cmath.phase(complex(i, q)) / (cmath.pi / 4.0)) % 2.0
            self.assertAlmostEqual(turns, 1.0, delta=0.1)

    def test_the_synthetic_source_in_band_iii_is_a_multiplex(self):
        block = synthetic_block(DAB)
        analyzer = Analyzer(DAB, lambda: block)
        self.assertTrue(analyzer.step())
        answer = analyzer.answer("/api/v1/analyzer/dab")
        self.assertEqual((answer["simulated"], answer["dab"]["status"]), (True, "ok"))
        self.assertAlmostEqual(answer["dab"]["snr_db"], 50.0, delta=1.0)
        self.assertEqual([m["passed"] for m in answer["dab"]["mask"]["masks"].values()], [True, True])
        self.assertEqual(analyzer.answer("/api/v1/analyzer")["signals"][0]["dab_block"], "12C")
        with self.assertRaises(MeasureError):
            synthetic_block(replace(DAB, sample_rate_hz=1_024_000, channel_width_hz=200_000.0), count=1000)


class TraceAndLogTest(unittest.TestCase):
    def test_max_hold_and_average_start_again_with_another_tuning(self):
        weak = synthetic_block(FM, level=0.05)
        blocks = [BLOCK, weak, replace(weak, center_hz=98.3e6)]
        analyzer = Analyzer(FM, lambda: blocks.pop(0))
        analyzer.step()
        analyzer.step()
        spectrum = analyzer.answer("/api/v1/analyzer/spectrum")["spectrum"]
        self.assertEqual(spectrum["trace_blocks"], 2)
        strongest = max(range(len(spectrum["levels"])), key=spectrum["levels"].__getitem__)
        self.assertGreater(spectrum["max_hold"][strongest], spectrum["average"][strongest] + 2.0)
        self.assertGreater(spectrum["average"][strongest], spectrum["levels"][strongest] + 10.0)
        analyzer.step()
        self.assertEqual(analyzer.answer("/api/v1/analyzer/spectrum")["spectrum"]["trace_blocks"], 1)

    def test_one_line_for_each_block_and_for_each_failure(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "history.csv"
        blocks = [BLOCK]

        def source():
            if not blocks:
                raise MeasureError("receiver gone")
            return blocks.pop()

        analyzer = Analyzer(FM, source, clock=lambda: 0.0)
        analyzer.log = path
        analyzer.step()
        analyzer.step()
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual((rows[0]["time_utc"], rows[0]["simulated"], rows[0]["signals"]), ("1970-01-01T00:00:00Z", "True", "1"))
        self.assertEqual((rows[1]["error"], rows[1]["power_dbfs"]), ("receiver gone", ""))
        self.assertEqual(logbook.row(0.0, {"fm": {"rds": {"ps": "=1+1"}}}, None)["rds_ps"], "'=1+1")
        analyzer.log = Path(folder.name)
        blocks.append(BLOCK)
        analyzer.step()
        self.assertIn("log cannot be written", analyzer.answer("/api/v1/analyzer")["error"])


class SweepTest(unittest.TestCase):
    @staticmethod
    def tuned(settings, center):
        return synthetic_block(replace(settings, frequency_hz=FM.frequency_hz), count=32_768, center_hz=center)

    def test_the_station_is_found_at_its_frequency_across_several_tunings(self):
        found = sweep(FM, 96e6, 100e6, self.tuned)
        self.assertGreater(found.tunings, 4)
        self.assertEqual((found.simulated, len(found.power)), (True, 4000))
        signals = found.signals(FM)
        self.assertEqual(len(signals), 1)
        self.assertAlmostEqual(signals[0]["frequency_hz"], 98e6, delta=30_000)
        lines = found.csv().splitlines()
        self.assertEqual((lines[0], lines[1].split(",")[0], lines[1].split(",")[2]),
                         ("frequency_hz,level_dbfs,simulated", "96000000", "true"))

    def test_refused_bands(self):
        for start, stop in ((100e6, 90e6), (1e6, 2e6), (24e6, 1700e6)):
            with self.assertRaises(MeasureError):
                sweep(FM, start, stop, self.tuned)

    def test_the_command_line(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        out = Path(folder.name) / "band.csv"
        printed = io.StringIO()
        with redirect_stdout(printed), redirect_stderr(printed):
            self.assertEqual(main(["sweep", str(out), "--start", "97e6", "--stop", "99e6", "--synthetic", "--seconds", "0.05"]), 0)
        self.assertTrue(json.loads(printed.getvalue())["simulated"])
        self.assertTrue(out.read_text(encoding="utf-8").startswith("frequency_hz,"))


if __name__ == "__main__":
    unittest.main()
