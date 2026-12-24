# =============================================================================
# SYNWAVE - tests/test_parity.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Python and C++ measure the same cases (tests/parity_cases.txt) and must give the same numbers.

The C++ side is the measure_cli program of the CMake build. Where it is not built (a plain Python checkout) the test is
skipped; under CI (the CI variable is set) a missing program is a failure, so the comparison cannot go quiet.
"""
import math
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
from synwave_analyzer import config as configuration  # noqa: E402
from synwave_analyzer.measure import MeasureError, measure  # noqa: E402
from synwave_analyzer.synth import PortableNoise, synthesize  # noqa: E402

CASES = ROOT / "tests" / "parity_cases.txt"
CONFIG = configuration.load()
# Same arithmetic in two languages: the figures agree to rounding, far inside these.
DB_TOLERANCE = 1e-6
HZ_TOLERANCE = 1e-6
RELATIVE_TOLERANCE = 1e-6


def find_program() -> Path | None:
    named = os.environ.get("SYNWAVE_MEASURE_CLI")
    if named:
        return Path(named)
    for pattern in ("build/measure_cli", "build/measure_cli.exe", "build/*/measure_cli", "build/*/measure_cli.exe"):
        for found in sorted(ROOT.glob(pattern)):
            if found.is_file():
                return found
    return None


def read_cases() -> list[dict]:
    cases = []
    for line in CASES.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, frequency, level, noise, phase, seed, harmonics = line.split()
        cases.append({
            "name": name,
            "frequency": float(frequency),
            "level": float(level),
            "noise": float(noise),
            "phase": float(phase),
            "seed": int(seed),
            "harmonics": [] if harmonics == "-" else [float(h) for h in harmonics.split(",")],
        })
    return cases


def parse_output(text: str) -> tuple[list[float], dict[str, dict]]:
    config: list[float] = []
    cases: dict[str, dict] = {}
    current: dict | None = None
    for line in text.splitlines():
        parts = line.split()
        if parts[0] == "config":
            config = [float(p) for p in parts[1:]]
        elif parts[0] == "case":
            current = cases.setdefault(parts[1], {"harmonics": {}})
        elif parts[0] == "error":
            current["error"] = " ".join(parts[1:])
        elif parts[0].startswith("harmonic_"):
            current["harmonics"][int(parts[0].split("_")[1])] = ([float(p) for p in parts[1:4]], parts[4] == "1")
        else:
            current[parts[0]] = parts[1] if parts[0] == "harmonics_not_evaluated" else (None if parts[1] == "none" else float(parts[1]))
    return config, cases


class PortableNoiseTest(unittest.TestCase):
    def test_first_output_of_splitmix64(self):
        self.assertEqual(PortableNoise(1).next_u64(), 0x910A2DEC89025CC1)

    def test_uniform_is_inside_the_open_interval_and_repeats(self):
        a, b = PortableNoise(3), PortableNoise(3)
        for _ in range(1000):
            value = a.uniform()
            self.assertTrue(0.0 < value < 1.0)
            self.assertEqual(value, b.uniform())

    def test_gaussian_has_the_requested_spread(self):
        noise = PortableNoise(42)
        values = [noise.gauss(2.0) for _ in range(20000)]
        mean = sum(values) / len(values)
        deviation = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
        self.assertAlmostEqual(mean, 0.0, delta=0.05)
        self.assertAlmostEqual(deviation, 2.0, delta=0.05)

    def test_the_portable_source_gives_the_same_block_every_time_and_measures(self):
        block = synthesize(CONFIG, 20000.0, -20.0, noise_rms=1e-3, seed=4, noise_source="portable")
        self.assertEqual(block, synthesize(CONFIG, 20000.0, -20.0, noise_rms=1e-3, seed=4, noise_source="portable"))
        self.assertNotEqual(block, synthesize(CONFIG, 20000.0, -20.0, noise_rms=1e-3, seed=4))
        self.assertAlmostEqual(measure(block, CONFIG).level_dbfs, -20.0, delta=0.05)

    def test_an_unknown_noise_source_is_refused(self):
        with self.assertRaises(ValueError):
            synthesize(CONFIG, 1000.0, -6.0, noise_source="other")

    def test_the_parity_cases_are_all_measurable(self):
        for case in read_cases():
            block = synthesize(CONFIG, case["frequency"], case["level"], harmonics_dbc=case["harmonics"], noise_rms=case["noise"],
                               phase=case["phase"], seed=case["seed"], noise_source="portable")
            try:
                measure(block, CONFIG)
            except MeasureError as error:
                self.fail(f"{case['name']}: {error}")


# A figure this low is the rounding of double precision, not the signal: two FFTs leave it slightly differently.
ROUNDING_FLOOR_DB = -180.0
ROUNDING_TOLERANCE_DB = 0.01


class ParityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        program = find_program()
        if program is None or not program.is_file():
            if os.environ.get("CI"):
                raise AssertionError("the C++ program measure_cli is not built: build with CMake before running the Python tests")
            raise unittest.SkipTest("measure_cli is not built (cmake -S . -B build; cmake --build build)")
        run = subprocess.run([str(program), str(CASES)], capture_output=True, text=True, check=False)
        if run.returncode != 0:
            raise AssertionError(f"measure_cli failed ({run.returncode}): {run.stderr}")
        cls.config, cls.cpp = parse_output(run.stdout)

    def test_the_default_parameters_are_the_ones_of_the_file(self):
        c = CONFIG
        expected = [c.sample_rate_hz, c.block_size, c.full_scale_amplitude, c.main_lobe_half_width_bins, c.harmonics_count,
                    c.harmonic_search_bins, c.harmonic_edge_margin_bins, c.noise_exclusion_bins, c.noise_min_bins,
                    c.level_systematic_db, c.frequency_systematic_bins, c.reference_clock_ppm, c.coverage_factor]
        self.assertEqual(self.config, [float(v) for v in expected])

    def test_every_case_was_measured_in_cpp(self):
        self.assertEqual(sorted(self.cpp), sorted(case["name"] for case in read_cases()))
        self.assertFalse([name for name, result in self.cpp.items() if "error" in result])

    def test_python_and_cpp_agree_on_every_case(self):
        for case in read_cases():
            name = case["name"]
            block = synthesize(CONFIG, case["frequency"], case["level"], harmonics_dbc=case["harmonics"], noise_rms=case["noise"],
                               phase=case["phase"], seed=case["seed"], noise_source="portable")
            py = measure(block, CONFIG)
            cpp = self.cpp[name]
            with self.subTest(case=name):
                self.assertAlmostEqual(py.frequency_hz, cpp["frequency_hz"], delta=HZ_TOLERANCE)
                self.assertAlmostEqual(py.level_dbfs, cpp["level_dbfs"], delta=DB_TOLERANCE)
                self.assertAlmostEqual(py.total_power_dbfs, cpp["total_power_dbfs"], delta=DB_TOLERANCE)
                self.assertAlmostEqual(py.frequency_uncertainty_hz, cpp["frequency_uncertainty_hz"], delta=RELATIVE_TOLERANCE * py.frequency_uncertainty_hz)
                self.assertAlmostEqual(py.level_uncertainty_db, cpp["level_uncertainty_db"], delta=RELATIVE_TOLERANCE * py.level_uncertainty_db)
                self.assertEqual(py.coverage_factor, cpp["coverage_factor"])
                for mine, theirs in ((py.thd_db, cpp["thd_db"]), (py.noise_density_dbfs_per_hz, cpp["noise_density_dbfs_per_hz"])):
                    self.assertEqual(mine is None, theirs is None)
                    if mine is not None:
                        floor = max(mine, theirs) < ROUNDING_FLOOR_DB
                        self.assertAlmostEqual(mine, theirs, delta=ROUNDING_TOLERANCE_DB if floor else DB_TOLERANCE)
                skipped = ",".join(str(order) for order in py.harmonics_not_evaluated) or "-"
                self.assertEqual(skipped, cpp["harmonics_not_evaluated"])
                self.assertEqual(sorted(h.order for h in py.harmonics), sorted(cpp["harmonics"]))
                for harmonic in py.harmonics:
                    (frequency, level, uncertainty), significant = cpp["harmonics"][harmonic.order]
                    self.assertAlmostEqual(harmonic.frequency_hz, frequency, delta=HZ_TOLERANCE * harmonic.order)
                    self.assertAlmostEqual(harmonic.level_dbc, level, delta=DB_TOLERANCE)
                    self.assertAlmostEqual(harmonic.uncertainty_db, uncertainty, delta=RELATIVE_TOLERANCE * harmonic.uncertainty_db)
                    self.assertEqual(harmonic.significant, significant)


if __name__ == "__main__":
    unittest.main()
