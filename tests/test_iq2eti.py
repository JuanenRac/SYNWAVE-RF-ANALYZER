# =============================================================================
# SYNWAVE - tests/test_iq2eti.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The C++ demodulator (synwave-iq2eti) on SYNTHETIC recordings of the modulator of this package, byte by byte.

It needs the CMake build; without it the tests are skipped, except under CI, where the program being missing is a failure.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tests" / "chain"))

import compare_eti  # noqa: E402
from synwave_analyzer import iq  # noqa: E402
from synwave_analyzer.dab import eti, modulator, pattern  # noqa: E402

RATE = 2_048_000


def program() -> Path | None:
    for folder in (ROOT / "build", ROOT / "build" / "Debug", ROOT / "build" / "Release"):
        for name in ("synwave-iq2eti", "synwave-iq2eti.exe"):
            if (folder / name).is_file():
                return folder / name
    return None


class DemodulatorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = program()
        if cls.program is None:
            if os.environ.get("CI"):
                raise AssertionError("synwave-iq2eti has not been built")
            raise unittest.SkipTest("synwave-iq2eti has not been built")
        cls.original = pattern.eti_stream(32)
        cls.clean = modulator.modulate(eti.read_stream(cls.original))

    def run_on(self, samples, suffix="cu8", extra=()):
        with tempfile.TemporaryDirectory() as folder:
            source, out = Path(folder) / f"in.{suffix}", Path(folder) / "out.eti"
            source.write_bytes(iq.encode(samples, suffix))
            done = subprocess.run([str(self.program), str(source), str(out), *extra], capture_output=True, text=True,
                                  timeout=600, check=False)
            return done, out.read_bytes() if out.is_file() else b""

    def check(self, decoded):
        frames = [compare_eti.parse(decoded[at:at + 6144]) for at in range(0, len(decoded), 6144)]
        wanted = [compare_eti.parse(self.original[at:at + 6144]) for at in range(0, len(self.original), 6144)]
        totals = compare_eti.compare(wanted, frames)
        # 8 transmission frames hold 32 logical frames; time de-interleaving keeps the last 15.
        self.assertGreaterEqual(totals["decoded_frames"], 13, totals)
        self.assertEqual(totals["identical"], totals["decoded_frames"], totals)

    def test_a_clean_recording_gives_back_the_multiplex_byte_for_byte(self):
        for suffix in ("cu8", "cf32"):
            done, decoded = self.run_on(self.clean, suffix)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(len(decoded), (32 - 15) * 6144, done.stderr)
            self.check(decoded)
            report = json.loads(done.stderr)
            self.assertEqual((report["fib_crc_errors"], report["frames_lost"]), (0, 0))

    def test_noise_frequency_error_and_a_late_start(self):
        impaired = modulator.impair(self.clean, RATE, snr_db=10.0, offset_hz=-48_700.0, delay=9000, seed=5)
        done, decoded = self.run_on(impaired)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.check(decoded)
        self.assertAlmostEqual(json.loads(done.stderr)["frequency_offset_hz"], -48_700.0, delta=10.0)

    def test_noise_alone_writes_nothing_and_a_bad_call_is_refused(self):
        noise = modulator.impair([0j] * 500_000 + self.clean[:10], RATE, snr_db=0.0, seed=1)
        done, decoded = self.run_on(noise)
        self.assertEqual((done.returncode, decoded), (1, b""), done.stderr)
        done, _ = self.run_on(self.clean[:1000], extra=("--memory", "2"))
        self.assertEqual(done.returncode, 2)


if __name__ == "__main__":
    unittest.main()
