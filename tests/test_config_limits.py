# =============================================================================
# SYNWAVE - tests/test_config_limits.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
# Limits and failures of the Python side: the configuration file at the edges of every range, values that are not
# finite, files that cannot be read, and blocks of samples that sit at the edges of the spectrum.
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import config as configuration  # noqa: E402
from synwave_analyzer.measure import MeasureError, fft, hann, measure  # noqa: E402
from synwave_analyzer.synth import PortableNoise, synthesize  # noqa: E402

CONFIG = configuration.load()
INT_KEYS = ("block_size", "main_lobe_half_width_bins", "harmonics_count", "harmonic_search_bins",
            "harmonic_edge_margin_bins", "noise_exclusion_bins", "noise_min_bins")


def raw() -> dict:
    return json.loads(configuration.DEFAULT_PATH.read_text(encoding="utf-8"))


def with_value(key: str, value: object) -> dict:
    data = raw()
    data[key] = value
    return data


class NonFiniteValuesTest(unittest.TestCase):
    def test_nan_and_infinity_are_a_config_error_in_every_key(self):
        for key in raw():
            for bad in (math.nan, math.inf, -math.inf):
                with self.subTest(key=key, value=bad), self.assertRaises(configuration.ConfigError):
                    configuration.parse(with_value(key, bad))

    def test_a_file_with_a_nan_or_infinity_token_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for token in ("NaN", "Infinity", "-Infinity"):
                for key in ("sample_rate_hz", "block_size", "coverage_factor"):
                    data = raw()
                    data[key] = 0
                    body = json.dumps(data).replace(f'"{key}": 0', f'"{key}": {token}')
                    path = Path(folder) / "analyzer.json"
                    path.write_text(body, encoding="utf-8")
                    with self.subTest(key=key, token=token), self.assertRaises(configuration.ConfigError):
                        configuration.load(path)


class RangeEdgesTest(unittest.TestCase):
    def test_the_smallest_accepted_values(self):
        for key, value in (("block_size", 64), ("main_lobe_half_width_bins", 2), ("harmonics_count", 0),
                           ("harmonic_search_bins", 0), ("harmonic_edge_margin_bins", 0), ("noise_min_bins", 1),
                           ("level_systematic_db", 0), ("frequency_systematic_bins", 0), ("reference_clock_ppm", 0),
                           ("coverage_factor", 1)):
            with self.subTest(key=key):
                self.assertEqual(getattr(configuration.parse(with_value(key, value)), key), value)

    def test_the_values_just_outside_are_refused(self):
        for key, value in (("block_size", 32), ("block_size", 0), ("block_size", -64), ("block_size", 96),
                           ("main_lobe_half_width_bins", 1), ("harmonics_count", -1), ("harmonic_search_bins", -1),
                           ("harmonic_edge_margin_bins", -1), ("noise_min_bins", 0), ("level_systematic_db", -0.001),
                           ("frequency_systematic_bins", -0.001), ("reference_clock_ppm", -0.001),
                           ("coverage_factor", 0.999), ("sample_rate_hz", 0), ("sample_rate_hz", -1.0),
                           ("full_scale_amplitude", 0), ("full_scale_amplitude", -1.0)):
            with self.subTest(key=key, value=value), self.assertRaises(configuration.ConfigError):
                configuration.parse(with_value(key, value))

    def test_the_noise_exclusion_cannot_be_narrower_than_the_main_lobe(self):
        data = raw()
        data["main_lobe_half_width_bins"] = 4
        data["noise_exclusion_bins"] = 4
        self.assertEqual(configuration.parse(data).noise_exclusion_bins, 4)
        data["noise_exclusion_bins"] = 3
        with self.assertRaises(configuration.ConfigError):
            configuration.parse(data)

    def test_a_whole_number_written_as_a_float_is_accepted_and_a_fraction_is_not(self):
        self.assertEqual(configuration.parse(with_value("block_size", 128.0)).block_size, 128)
        for key in INT_KEYS:
            with self.subTest(key=key), self.assertRaises(configuration.ConfigError):
                configuration.parse(with_value(key, raw()[key] + 0.5))

    def test_the_bin_width_follows_rate_and_block(self):
        data = raw()
        data["sample_rate_hz"] = 64000.0
        data["block_size"] = 64
        self.assertEqual(configuration.parse(data).bin_hz, 1000.0)


class UnreadableFilesTest(unittest.TestCase):
    def write(self, folder: str, text: str) -> Path:
        path = Path(folder) / "analyzer.json"
        path.write_text(text, encoding="utf-8")
        return path

    def test_text_that_is_not_json_or_not_an_object_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as folder:
            for text in ("", "{", "not json", "[]", "3", "null", '"x"'):
                with self.subTest(text=text), self.assertRaises(configuration.ConfigError):
                    configuration.load(self.write(folder, text))

    def test_a_folder_in_place_of_the_file_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(configuration.ConfigError):
            configuration.load(folder)

    def test_a_file_that_is_not_utf8_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "analyzer.json"
            path.write_bytes(b"\xff\xfe\x00{")
            with self.assertRaises(configuration.ConfigError):
                configuration.load(path)

    def test_the_shipped_file_round_trips_through_a_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(configuration.load(self.write(folder, json.dumps(raw()))), CONFIG)


class SpectrumEdgesTest(unittest.TestCase):
    def test_the_smallest_transforms(self):
        self.assertEqual(fft([3.0]), [3.0 + 0j])
        pair = fft([1.0, 2.0])
        self.assertAlmostEqual(abs(pair[0] - 3.0), 0.0)
        self.assertAlmostEqual(abs(pair[1] + 1.0), 0.0)
        for length in (0, 3, 6, 100):
            with self.subTest(length=length), self.assertRaises(MeasureError):
                fft([0.0] * length)

    def test_the_window_is_zero_at_the_start_and_symmetric(self):
        window = hann(8)
        self.assertEqual(window[0], 0.0)
        self.assertAlmostEqual(window[4], 1.0)
        for i in range(1, 8):
            self.assertAlmostEqual(window[i], window[8 - i])
        self.assertEqual(hann(1), [0.0])


class BlockLimitsTest(unittest.TestCase):
    def test_every_non_finite_value_is_refused_wherever_it_sits(self):
        base = synthesize(CONFIG, 1000.0, -6.0)
        for position in (0, 1, len(base) // 2, len(base) - 1):
            for bad in (math.nan, math.inf, -math.inf):
                block = list(base)
                block[position] = bad
                with self.subTest(position=position, value=bad), self.assertRaises(MeasureError):
                    measure(block, CONFIG)

    def test_a_block_of_the_wrong_length_is_refused_either_way(self):
        for length in (0, 1, CONFIG.block_size - 1, CONFIG.block_size + 1, 2 * CONFIG.block_size):
            with self.subTest(length=length), self.assertRaises(MeasureError):
                measure([0.1] * length, CONFIG)

    def test_a_tuple_is_measured_like_a_list(self):
        block = synthesize(CONFIG, 5000.0, -6.0)
        self.assertEqual(measure(tuple(block), CONFIG), measure(block, CONFIG))

    def test_a_tone_near_the_bottom_and_near_the_top_of_the_spectrum(self):
        bin_hz = CONFIG.bin_hz
        top = CONFIG.sample_rate_hz / 2.0
        for frequency in (CONFIG.main_lobe_half_width_bins * bin_hz + 5.3 * bin_hz, top - 12.3 * bin_hz):
            with self.subTest(frequency=frequency):
                result = measure(synthesize(CONFIG, frequency, -6.0), CONFIG)
                self.assertLess(abs(result.frequency_hz - frequency), result.frequency_uncertainty_hz)
                self.assertLess(abs(result.level_dbfs + 6.0), result.level_uncertainty_db)

    def test_a_tone_at_the_very_edge_is_refused_or_measured_never_a_crash(self):
        for frequency in (0.0, CONFIG.bin_hz, CONFIG.sample_rate_hz / 2.0 - CONFIG.bin_hz):
            with self.subTest(frequency=frequency):
                try:
                    result = measure(synthesize(CONFIG, frequency, -6.0, phase=0.3), CONFIG)
                except MeasureError:
                    continue
                self.assertTrue(math.isfinite(result.frequency_hz))
                self.assertTrue(math.isfinite(result.level_dbfs))

    def test_a_block_with_a_constant_value_is_refused_or_measured_never_a_crash(self):
        try:
            result = measure([0.25] * CONFIG.block_size, CONFIG)
        except MeasureError:
            return
        self.assertTrue(math.isfinite(result.total_power_dbfs))

    def test_a_much_larger_block_size_and_the_smallest_one(self):
        for size, rate in ((64, 6400.0), (8192, 192000.0)):
            data = raw()
            data["block_size"] = size
            data["sample_rate_hz"] = rate
            other = configuration.parse(data)
            frequency = other.bin_hz * (size // 8 + 0.4)
            result = measure(synthesize(other, frequency, -3.0), other)
            with self.subTest(size=size):
                self.assertLess(abs(result.frequency_hz - frequency), result.frequency_uncertainty_hz)

    def test_the_declared_uncertainty_is_always_finite_and_positive(self):
        for seed in range(1, 6):
            for noise in (0.0, 1e-4, 1e-2, 0.1):
                result = measure(synthesize(CONFIG, 12345.6, -10.0, harmonics_dbc=[-40.0], noise_rms=noise, seed=seed), CONFIG)
                with self.subTest(seed=seed, noise=noise):
                    self.assertTrue(math.isfinite(result.level_uncertainty_db) and result.level_uncertainty_db > 0.0)
                    self.assertTrue(math.isfinite(result.frequency_uncertainty_hz) and result.frequency_uncertainty_hz > 0.0)


class GeneratorLimitsTest(unittest.TestCase):
    def test_a_length_of_zero_gives_an_empty_block(self):
        self.assertEqual(synthesize(CONFIG, 1000.0, -6.0, length=0), [])

    def test_the_length_and_the_unknown_noise_source(self):
        self.assertEqual(len(synthesize(CONFIG, 1000.0, -6.0, length=10)), 10)
        with self.assertRaises(ValueError):
            synthesize(CONFIG, 1000.0, -6.0, noise_source="other")

    def test_the_portable_noise_wraps_the_seed_to_64_bits(self):
        self.assertEqual(PortableNoise(1 << 64).next_u64(), PortableNoise(0).next_u64())
        self.assertEqual(PortableNoise(-1).next_u64(), PortableNoise((1 << 64) - 1).next_u64())

    def test_the_uniform_stays_inside_the_open_interval(self):
        for seed in (0, 1, (1 << 64) - 1):
            noise = PortableNoise(seed)
            for _ in range(2000):
                value = noise.uniform()
                self.assertTrue(0.0 < value < 1.0)

    def test_a_zero_spread_gives_zero_noise_and_the_gaussian_is_always_finite(self):
        noise = PortableNoise(7)
        self.assertEqual(noise.gauss(0.0), 0.0)
        for _ in range(2000):
            self.assertTrue(math.isfinite(noise.gauss(1.0)))


if __name__ == "__main__":
    unittest.main()
