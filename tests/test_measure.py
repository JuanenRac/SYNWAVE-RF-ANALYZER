# =============================================================================
# SYNWAVE - tests/test_measure.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import json
import math
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import config as configuration  # noqa: E402
from synwave_analyzer.measure import MeasureError, fft, measure  # noqa: E402
from synwave_analyzer.synth import synthesize  # noqa: E402

CONFIG = configuration.load()
BIN = CONFIG.bin_hz


class FftTest(unittest.TestCase):
    def test_matches_the_definition(self):
        values = [math.sin(n) + 0.5 * math.cos(3 * n) for n in range(16)]
        direct = [sum(v * complex(math.cos(2 * math.pi * k * n / 16), -math.sin(2 * math.pi * k * n / 16)) for n, v in enumerate(values)) for k in range(16)]
        for a, b in zip(fft(values), direct):
            self.assertAlmostEqual(abs(a - b), 0.0, places=9)

    def test_refuses_a_length_that_is_not_a_power_of_two(self):
        with self.assertRaises(MeasureError):
            fft([0.0] * 12)


class ConfigTest(unittest.TestCase):
    def raw(self):
        return json.loads(configuration.DEFAULT_PATH.read_text(encoding="utf-8"))

    def test_the_shipped_file_loads(self):
        self.assertEqual(CONFIG.block_size, 4096)
        self.assertAlmostEqual(BIN, 192000.0 / 4096)

    def test_a_missing_or_unknown_key_is_refused(self):
        raw = self.raw()
        del raw["coverage_factor"]
        with self.assertRaisesRegex(configuration.ConfigError, "missing"):
            configuration.parse(raw)
        raw = self.raw()
        raw["gain"] = 1
        with self.assertRaisesRegex(configuration.ConfigError, "unknown"):
            configuration.parse(raw)

    def test_values_out_of_range_are_refused(self):
        for key, value in (("block_size", 1000), ("sample_rate_hz", 0), ("coverage_factor", 0.5), ("harmonics_count", -1), ("block_size", 4096.5)):
            raw = self.raw()
            raw[key] = value
            with self.assertRaises(configuration.ConfigError, msg=key):
                configuration.parse(raw)

    def test_a_text_or_a_boolean_is_not_a_number(self):
        for value in ("48000", True, None):
            raw = self.raw()
            raw["sample_rate_hz"] = value
            with self.assertRaises(configuration.ConfigError):
                configuration.parse(raw)

    def test_a_missing_file_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(configuration.ConfigError):
            configuration.load(Path(folder) / "none.json")

    def test_the_parameters_change_the_measurement(self):
        raw = self.raw()
        raw["sample_rate_hz"] = 96000.0
        other = configuration.parse(raw)
        result = measure(synthesize(other, 10000.0, -3.0), other)
        self.assertAlmostEqual(result.frequency_hz, 10000.0, delta=other.bin_hz * 0.05)


class LevelTest(unittest.TestCase):
    def test_level_is_right_whatever_the_frequency_falls_between_bins(self):
        for step in range(0, 41):
            frequency = (300.0 + step * 0.025) * BIN
            result = measure(synthesize(CONFIG, frequency, -10.0, phase=step * 0.37), CONFIG)
            self.assertAlmostEqual(result.level_dbfs, -10.0, delta=0.01, msg=f"step {step}")

    def test_levels_from_full_scale_to_far_below(self):
        for level in (0.0, -6.0, -20.0, -60.0, -90.0):
            result = measure(synthesize(CONFIG, 20000.3, level), CONFIG)
            self.assertAlmostEqual(result.level_dbfs, level, delta=0.01)
            self.assertAlmostEqual(result.total_power_dbfs, level, delta=0.05)

    def test_a_tone_of_twice_the_amplitude_reads_six_decibels_more(self):
        low = measure(synthesize(CONFIG, 33333.0, -20.0), CONFIG)
        high = measure(synthesize(CONFIG, 33333.0, -14.0), CONFIG)
        self.assertAlmostEqual(high.level_dbfs - low.level_dbfs, 6.0, delta=0.01)

    def test_full_scale_follows_the_configuration(self):
        raw = json.loads(configuration.DEFAULT_PATH.read_text(encoding="utf-8"))
        raw["full_scale_amplitude"] = 2.0
        other = configuration.parse(raw)
        self.assertAlmostEqual(measure(synthesize(other, 20000.0, -6.0), other).level_dbfs, -6.0, delta=0.01)


class FrequencyTest(unittest.TestCase):
    def test_frequency_within_the_declared_uncertainty(self):
        for step in range(0, 61):
            frequency = (50.0 + step * 37.31) * BIN / 5.0
            result = measure(synthesize(CONFIG, frequency, -12.0, phase=step), CONFIG)
            self.assertLessEqual(abs(result.frequency_hz - frequency), result.frequency_uncertainty_hz, msg=f"{frequency}")
            self.assertLess(abs(result.frequency_hz - frequency), 0.03 * BIN)

    def test_uncertainty_is_not_declared_larger_than_it_has_to_be(self):
        result = measure(synthesize(CONFIG, 40000.0, -12.0), CONFIG)
        self.assertLess(result.frequency_uncertainty_hz, 0.1 * BIN)
        self.assertLess(result.level_uncertainty_db, 0.2)


class HarmonicsTest(unittest.TestCase):
    def test_harmonics_levels_and_distortion(self):
        harmonics = [-40.0, -50.0, -60.0]
        result = measure(synthesize(CONFIG, 12345.6, -6.0, harmonics_dbc=harmonics), CONFIG)
        found = {h.order: h for h in result.harmonics}
        for order, expected in zip((2, 3, 4), harmonics):
            self.assertAlmostEqual(found[order].level_dbc, expected, delta=0.05)
            self.assertTrue(found[order].significant)
            self.assertAlmostEqual(found[order].frequency_hz, order * 12345.6, delta=order * 0.05 * BIN)
        expected_thd = 10 * math.log10(sum(10 ** (d / 10) for d in harmonics))
        self.assertAlmostEqual(result.thd_db, expected_thd, delta=0.1)

    def test_a_clean_tone_has_no_significant_harmonic(self):
        result = measure(synthesize(CONFIG, 12345.6, -6.0, noise_rms=1e-5), CONFIG)
        self.assertTrue(result.harmonics)
        self.assertFalse(any(h.significant for h in result.harmonics))
        self.assertLess(result.thd_db, -80.0)

    def test_harmonics_beyond_the_top_of_the_spectrum_are_not_evaluated(self):
        result = measure(synthesize(CONFIG, 40000.0, -6.0), CONFIG)
        self.assertEqual([h.order for h in result.harmonics], [2])
        self.assertEqual(result.harmonics_not_evaluated, [3, 4, 5, 6])

    def test_no_harmonic_to_judge_gives_no_distortion_figure(self):
        result = measure(synthesize(CONFIG, 60000.0, -6.0), CONFIG)
        self.assertIsNone(result.thd_db)
        self.assertEqual(result.harmonics_not_evaluated, [2, 3, 4, 5, 6])

    def test_the_number_of_harmonics_is_configurable(self):
        raw = json.loads(configuration.DEFAULT_PATH.read_text(encoding="utf-8"))
        raw["harmonics_count"] = 2
        other = configuration.parse(raw)
        result = measure(synthesize(other, 10000.0, -6.0, harmonics_dbc=[-45.0]), other)
        self.assertEqual([h.order for h in result.harmonics], [2, 3])

    def test_harmonic_uncertainty_grows_as_it_sinks_into_noise(self):
        result = measure(synthesize(CONFIG, 12345.6, -6.0, harmonics_dbc=[-40.0, -80.0], noise_rms=3e-5, seed=5), CONFIG)
        second, third = result.harmonics[0], result.harmonics[1]
        self.assertLess(second.uncertainty_db, third.uncertainty_db)


class NoiseAndUncertaintyTest(unittest.TestCase):
    def test_noise_density_follows_the_noise_that_was_put_in(self):
        for sigma in (1e-4, 1e-3, 1e-2):
            result = measure(synthesize(CONFIG, 12345.6, -6.0, noise_rms=sigma, seed=11), CONFIG)
            expected = 10 * math.log10(2 * sigma * sigma / CONFIG.sample_rate_hz / 0.5)
            self.assertAlmostEqual(result.noise_density_dbfs_per_hz, expected, delta=0.5)

    def test_error_stays_inside_the_declared_uncertainty_over_many_seeds(self):
        for noise, level in ((1e-3, -10.0), (1e-2, -10.0), (1e-2, -30.0)):
            for seed in range(1, 25):
                frequency = (400.0 + seed * 0.173) * BIN
                result = measure(synthesize(CONFIG, frequency, level, noise_rms=noise, seed=seed, phase=seed), CONFIG)
                self.assertLessEqual(abs(result.level_dbfs - level), result.level_uncertainty_db, msg=f"{noise} {level} {seed}")
                self.assertLessEqual(abs(result.frequency_hz - frequency), result.frequency_uncertainty_hz, msg=f"{noise} {level} {seed}")

    def test_more_noise_declares_more_uncertainty(self):
        quiet = measure(synthesize(CONFIG, 20000.0, -20.0, noise_rms=1e-4, seed=2), CONFIG)
        loud = measure(synthesize(CONFIG, 20000.0, -20.0, noise_rms=3e-2, seed=2), CONFIG)
        self.assertGreater(loud.level_uncertainty_db, quiet.level_uncertainty_db)
        self.assertGreater(loud.frequency_uncertainty_hz, quiet.frequency_uncertainty_hz)

    def test_the_declared_systematic_terms_come_from_the_file(self):
        raw = json.loads(configuration.DEFAULT_PATH.read_text(encoding="utf-8"))
        raw["level_systematic_db"] = 0.5
        raw["coverage_factor"] = 3.0
        other = configuration.parse(raw)
        result = measure(synthesize(other, 20000.0, -20.0), other)
        self.assertAlmostEqual(result.level_uncertainty_db, 1.5, delta=0.01)
        self.assertEqual(result.coverage_factor, 3.0)

    def test_the_reference_clock_adds_to_the_frequency_uncertainty(self):
        raw = json.loads(configuration.DEFAULT_PATH.read_text(encoding="utf-8"))
        raw["reference_clock_ppm"] = 50.0
        other = configuration.parse(raw)
        base = measure(synthesize(CONFIG, 60000.0, -20.0), CONFIG)
        worse = measure(synthesize(other, 60000.0, -20.0), other)
        self.assertGreater(worse.frequency_uncertainty_hz, base.frequency_uncertainty_hz)


class InputTest(unittest.TestCase):
    def test_same_seed_same_samples(self):
        self.assertEqual(synthesize(CONFIG, 1000.0, -6.0, noise_rms=1e-3, seed=9), synthesize(CONFIG, 1000.0, -6.0, noise_rms=1e-3, seed=9))
        self.assertNotEqual(synthesize(CONFIG, 1000.0, -6.0, noise_rms=1e-3, seed=9), synthesize(CONFIG, 1000.0, -6.0, noise_rms=1e-3, seed=10))

    def test_a_block_of_the_wrong_length_or_with_bad_values_is_refused(self):
        with self.assertRaises(MeasureError):
            measure([0.0] * 100, CONFIG)
        block = synthesize(CONFIG, 1000.0, -6.0)
        block[5] = float("nan")
        with self.assertRaises(MeasureError):
            measure(block, CONFIG)

    def test_silence_has_no_tone(self):
        with self.assertRaises(MeasureError):
            measure([0.0] * CONFIG.block_size, CONFIG)

    def test_the_result_is_marked_as_simulated_and_serialises(self):
        result = measure(synthesize(CONFIG, 20000.0, -6.0, harmonics_dbc=[-50.0]), CONFIG)
        self.assertTrue(result.simulated)
        self.assertEqual(json.loads(json.dumps(result.to_dict()))["simulated"], True)
        self.assertEqual(result.to_dict(), asdict(result))


if __name__ == "__main__":
    unittest.main()
