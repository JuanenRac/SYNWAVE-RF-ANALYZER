# =============================================================================
# SYNWAVE - tests/test_iq_spectrum.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""IQ recordings, spectrum, waterfall and channel figures. Every sample here is SYNTHETIC."""
import cmath
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import iq  # noqa: E402
from synwave_analyzer.measure import MeasureError, fft  # noqa: E402
from synwave_analyzer.spectrum import channel, power_spectrum, waterfall  # noqa: E402

RATE = 1_024_000.0


def carrier(offset_hz, count, amplitude=0.5):
    return [amplitude * cmath.exp(2j * math.pi * offset_hz * i / RATE) for i in range(count)]


class IqTest(unittest.TestCase):
    def test_every_format_gives_back_what_was_written(self):
        samples = carrier(12345.0, 200)
        for fmt, tolerance in (("cu8", 0.01), ("cs8", 0.01), ("cs16", 1e-4), ("cf32", 1e-6)):
            read, clipped = iq.decode(iq.encode(samples, fmt), fmt)
            self.assertEqual(clipped, 0.0, fmt)
            self.assertLess(max(abs(a - b) for a, b in zip(samples, read)), tolerance, fmt)

    def test_the_ends_of_the_range_count_as_clipped(self):
        _, clipped = iq.decode(bytes([0, 255, 128, 128]), "cu8")
        self.assertEqual(clipped, 0.5)

    def test_refused_bytes(self):
        for data, fmt in ((b"", "cu8"), (b"\x01", "cu8"), (b"\x00\x00", "wav")):
            with self.assertRaises(MeasureError):
                iq.decode(data, fmt)
        with self.assertRaises(MeasureError):
            iq.decode(b"\xff" * 8, "cf32")  # not a number

    def test_a_file_keeps_its_origin_and_an_unknown_one_is_not_called_real_or_simulated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.cu8"
            data = iq.encode(carrier(0.0, 100), "cu8")
            iq.write_file(path, data, RATE, 98e6, "synthetic")
            block = iq.read_file(path, max_samples=10, offset=95)
            self.assertEqual((block.origin, block.simulated, block.center_hz, len(block.samples)), ("synthetic", True, 98e6, 5))
            iq.sidecar(path).unlink()
            with self.assertRaises(MeasureError):
                iq.read_file(path)
            block = iq.read_file(path, RATE)
            self.assertEqual((block.origin, block.simulated, block.center_hz), ("recording", None, None))
            iq.sidecar(path).write_text('{"sample_rate_hz": "x"}', encoding="utf-8")
            with self.assertRaises(MeasureError):
                iq.read_file(path)


class SpectrumTest(unittest.TestCase):
    def test_a_carrier_reads_its_level_and_place(self):
        spectrum = power_spectrum(carrier(100_000.0, 8192), RATE)
        figures = channel(spectrum, 100_000.0, 200_000.0)
        self.assertAlmostEqual(figures.power_dbfs, 20 * math.log10(0.5), delta=0.05)
        self.assertLess(abs(figures.peak_offset_hz), spectrum.bin_hz)
        self.assertLess(figures.occupied_bandwidth_hz, 5 * spectrum.bin_hz)
        self.assertLess(figures.floor_dbfs_per_bin, -90.0)

    def test_negative_frequencies_are_below_the_tuned_one(self):
        spectrum = power_spectrum(carrier(-256_000.0, 4096), RATE)
        strongest = max(range(len(spectrum.power)), key=spectrum.power.__getitem__)
        self.assertEqual(spectrum.first_offset_hz + strongest * spectrum.bin_hz, -256_000.0)

    def test_the_waterfall_keeps_the_order_in_time(self):
        rows = waterfall(carrier(-100_000.0, 4096) + carrier(100_000.0, 4096), RATE, 2)
        peaks = [r.first_offset_hz + r.bin_hz * max(range(len(r.power)), key=r.power.__getitem__) for r in rows]
        self.assertEqual([round(p / 1000) for p in peaks], [-100, 100])

    def test_refused_input(self):
        for call in (
            lambda: power_spectrum(carrier(0.0, 100), RATE),
            lambda: power_spectrum(carrier(0.0, 2048), RATE, size=1000),
            lambda: waterfall(carrier(0.0, 2048), RATE, 4),
            lambda: channel(power_spectrum(carrier(0.0, 1024), RATE), 2e6, 1000.0),
        ):
            with self.assertRaises(MeasureError):
                call()

    def test_the_fft_matches_the_direct_sum(self):
        values = [complex(math.sin(i * 0.7), math.cos(i * 1.3)) for i in range(32)]
        direct = [sum(v * cmath.exp(-2j * math.pi * k * n / 32) for n, v in enumerate(values)) for k in range(32)]
        self.assertLess(max(abs(a - b) for a, b in zip(fft(values), direct)), 1e-9)
        self.assertEqual(fft([3.0]), [3 + 0j])


if __name__ == "__main__":
    unittest.main()
