# =============================================================================
# SYNWAVE - tests/test_numpy_equivalence.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The measurements with numpy give the results of the plain Python they replaced.

The functions named plain_* are that code, kept here as the reference. reference_reports.json holds the whole reports it
gave for two SYNTHETIC blocks (tests/reference_case.py).
"""
import cmath
import json
import math
import random
import sys
import unittest
from operator import mul
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import reference_case  # noqa: E402
from synwave_analyzer import filters, fm, fm_report, measure, spectrum  # noqa: E402
from synwave_analyzer.dab import receiver as dab  # noqa: E402

RATE = 256000.0


def plain_dft(values):
    n = len(values)
    return [sum(v * cmath.exp(-2j * math.pi * (k * i % n) / n) for i, v in enumerate(values)) for k in range(n)]


def plain_decimate(samples, taps, factor):
    return [sum(map(mul, taps, samples[s : s + len(taps)])) for s in range(0, len(samples) - len(taps) + 1, factor)]


def plain_demodulate(samples, rate):
    scale = rate / (2.0 * math.pi)
    return [cmath.phase(b * a.conjugate()) * scale for a, b in zip(samples, samples[1:])]


def plain_pilot(mpx, rate):
    size = min(len(mpx), round(fm.PILOT_SEGMENT_S * rate))
    window = measure.hann(size)
    step = -2j * math.pi * fm.PILOT_HZ / rate
    sums = [sum(mpx[at + i] * window[i] * cmath.exp(step * (at + i)) for i in range(size))
            for at in range(0, len(mpx) - size + 1, size)]
    amplitude = 2.0 * sum(map(abs, sums)) / len(sums) / sum(window)
    turn = cmath.phase(sum(b * a.conjugate() for a, b in zip(sums, sums[1:])))
    return amplitude, fm.PILOT_HZ + turn * rate / (2.0 * math.pi * size)


def noise(count, seed):
    source = random.Random(seed)
    return [complex(source.gauss(0, 0.3), source.gauss(0, 0.3)) for _ in range(count)]


class EquivalenceTest(unittest.TestCase):
    def assertClose(self, got, want, tolerance=1e-9):
        self.assertEqual(len(got), len(want))
        self.assertLessEqual(max((abs(a - b) for a, b in zip(got, want)), default=0.0), tolerance)

    def test_fft(self):
        for size in (1, 2, 64, 256):
            values = noise(size, size)
            self.assertClose(measure.fft(values), plain_dft(values))

    def test_decimation_of_real_and_complex_samples_and_of_a_short_block(self):
        taps = filters.lowpass(2400.0, 48000.0, 33)
        values = noise(500, 1)
        for samples in (values, [v.real for v in values]):
            for factor in (1, 4):
                self.assertClose(filters.decimate(samples, taps, factor), plain_decimate(samples, taps, factor))
        self.assertIsInstance(filters.decimate(values, taps, 4)[0], complex)
        self.assertIsInstance(filters.decimate([v.real for v in values], taps, 4)[0], float)
        self.assertEqual(filters.decimate(values[:10], taps, 4), [])
        self.assertEqual(filters.decimate([], taps, 4), [])

    def test_fm_demodulation_and_pilot(self):
        samples = fm.synthesize_fm(RATE, 20000, pilot_hz=6750.0, mono_hz=20000.0, offset_hz=900.0)
        frequency = fm.demodulate(samples, RATE)
        self.assertClose(frequency, plain_demodulate(samples, RATE), 1e-7)
        self.assertClose(fm.pilot(frequency, RATE), plain_pilot(frequency, RATE), 1e-6)

    def test_averaged_spectrum(self):
        values = noise(1000, 2)
        got = spectrum.power_spectrum(values, RATE, 64, 5)
        window = measure.hann(64)
        total = sum(window)
        acc = [0.0] * 64
        for index in range(5):
            start = index * ((1000 - 64) // 4)
            out = plain_dft([s * w for s, w in zip(values[start : start + 64], window)])
            acc = [a + abs(v) ** 2 for a, v in zip(acc, out)]
        self.assertClose(got.power, [acc[(k + 32) % 64] / (5 * total * total) for k in range(64)], 1e-12)

    def test_composite_spectrum(self):
        mpx = [v.real * 1000 for v in noise(1024, 3)]
        got = fm_report.mpx_spectrum(mpx, RATE, size=256, max_hz=60000.0)
        window = measure.hann(256)
        outs = [plain_dft([v * w for v, w in zip(mpx[i * 256 : (i + 1) * 256], window)]) for i in range(4)]
        want = [round(2.0 * math.sqrt(sum(abs(out[k]) ** 2 for out in outs) / 4) / sum(window), 1) for k in range(61)]
        self.assertClose(got["deviation_hz"], want, 0.11)

    def test_dab_null_search_and_derotation(self):
        source = random.Random(4)
        frame = [complex(source.gauss(0, 0.2), 0.0) for _ in range(dab.TF + dab.SYMBOLS * dab.TS + dab.TNULL)]
        for i in range(5000, 5000 + dab.TNULL):
            frame[i] *= 0.01
        powers = [abs(v) ** 2 for v in frame]
        total = sum(powers[: dab.TNULL])
        best, at = total, 0
        for i in range(1, dab.TF + 1):
            total += powers[i + dab.TNULL - 1] - powers[i - 1]
            if total < best:
                best, at = total, i
        self.assertEqual(dab.find_null(frame)[0], at)
        step = cmath.exp(-2j * math.pi * 0.3 / dab.TU)
        turn = cmath.exp(-2j * math.pi * 0.3 * 100 / dab.TU)
        want = []
        for value in frame[100:400]:
            want.append(value * turn)
            turn *= step
        self.assertClose(dab._derotate(frame, 100, 300, 0.3), want)

    def test_dab_phase_drift_and_error_ratio(self):
        source = random.Random(5)
        reference = [value for _, value in dab.phase_reference()]
        level = []
        for n in range(dab.SYMBOLS):
            level.append([ref * dab._EIGHTHS[n % 8] * source.choice(dab._QUARTERS) * complex(source.gauss(1, 0.05),
                          source.gauss(0, 0.05)) if n else ref for ref in reference])
        signal = error = 0.0
        for carrier, ref in enumerate(reference):
            values = [s[carrier] * ref.conjugate() * dab._EIGHTHS[-n % 8] for n, s in enumerate(level)]
            angle = cmath.phase(sum((v / abs(v)) ** 4 for v in values)) / 4.0
            angle += round((cmath.phase(values[0]) - angle) / (math.pi / 2.0)) * (math.pi / 2.0)
            points = [dab._QUARTERS[round(cmath.phase(v * cmath.exp(-1j * angle)) / (math.pi / 2.0)) % 4] for v in values]
            gain = sum(v * p.conjugate() for v, p in zip(values, points)) / len(values)
            signal += abs(gain) ** 2 * len(values)
            error += sum(abs(v - gain * p) ** 2 for v, p in zip(values, points))
        want = 10.0 * math.log10(signal) - 10.0 * math.log10(error)
        self.assertAlmostEqual(dab.modulation_error_ratio_db(level), want, places=8)

        current, previous = level[2], level[1]
        halves = []
        raw = [b * a.conjugate() for a, b in zip(previous, current)]
        for part in (raw[:768], raw[768:]):
            halves.append(cmath.phase(-sum((v / abs(v)) ** 4 for v in part if v)) / 4.0)
        turn, slope = dab._turn_and_slope(raw)
        self.assertAlmostEqual(turn, sum(halves) / 2.0, places=10)
        self.assertAlmostEqual(slope, (halves[1] - halves[0]) / 768, places=12)

    def assertSameReport(self, got, want, path="report"):
        if isinstance(want, dict):
            self.assertEqual(sorted(got), sorted(want), path)
            for key in want:
                self.assertSameReport(got[key], want[key], f"{path}.{key}")
        elif isinstance(want, list):
            self.assertEqual(len(got), len(want), path)
            for index, (a, b) in enumerate(zip(got, want)):
                self.assertSameReport(a, b, f"{path}[{index}]")
        elif isinstance(want, float):
            # The spectrum levels and deviations are rounded in the report: one step of the rounding is allowed.
            self.assertAlmostEqual(got, want, delta=max(0.11 if "deviation_hz" in path else 0.011, abs(want) * 1e-9), msg=path)
        else:
            self.assertEqual(got, want, path)

    def test_whole_reports_of_an_fm_and_a_dab_block(self):
        reference = json.loads(reference_case.FILE.read_text(encoding="utf-8"))
        self.assertSameReport(reference_case.fm_case(), reference["fm"])
        self.assertSameReport(reference_case.dab_case(), reference["dab"])


if __name__ == "__main__":
    unittest.main()
