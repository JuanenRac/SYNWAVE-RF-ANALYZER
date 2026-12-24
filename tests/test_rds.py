# =============================================================================
# SYNWAVE - tests/test_rds.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""RDS decoding and the filters, on SYNTHETIC composite signals."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer.filters import decimate, lowpass  # noqa: E402
from synwave_analyzer.rds import RdsData, find_groups, group_bits, recover_bits, station_groups, waveform  # noqa: E402
from synwave_analyzer.synth import PortableNoise  # noqa: E402

RATE = 256000.0
TEXT = "Synthetic radio text"


def bits_of(groups):
    return [b for group in groups for b in group_bits(group)]


def read(groups):
    station = RdsData()
    for group in groups:
        station.add(group)
    return station


class RdsTest(unittest.TestCase):
    def test_groups_are_found_among_other_bits_and_a_wrong_bit_drops_only_its_group(self):
        sent = station_groups(0xF201, "TEST", TEXT)
        bits = [1, 0, 1] + bits_of(sent)
        self.assertEqual(find_groups(bits), sent)
        bits[3 + 104 + 7] ^= 1
        self.assertEqual(find_groups(bits), sent[:1] + sent[2:])

    def test_name_text_and_flags(self):
        station = read(station_groups(0x1234, "RADIO 1", TEXT, pty=9, tp=True, ta=True))
        self.assertEqual(
            {k: v for k, v in station.to_dict().items() if k != "groups"},
            {"pi": "1234", "ps": "RADIO 1 ", "radiotext": TEXT, "pty": 9, "tp": True, "ta": True},
        )

    def test_what_has_not_arrived_is_none_and_another_station_starts_again(self):
        station = read(station_groups(0x1234, "ONE")[:3])
        self.assertIsNone(station.ps)
        self.assertIsNone(station.radiotext)
        station.add(station_groups(0x4321, "TWO")[0])
        self.assertEqual((station.pi, station.groups), (0x4321, 1))

    def test_the_bits_come_out_of_a_noisy_composite_with_a_pilot(self):
        sent = station_groups(0xF201, "SIMULATE", TEXT)
        count = int(RATE * 1.3)
        rds = waveform(bits_of(sent), RATE, count, 2500.0, phase=1.0)
        noise = PortableNoise(7)
        mpx = [r + 6750.0 * math.sin(2 * math.pi * 19000.0 * i / RATE) + noise.gauss(1500.0) for i, r in enumerate(rds)]
        station = read(find_groups(recover_bits(mpx, RATE)))
        self.assertEqual((station.pi, station.ps, station.radiotext), (0xF201, "SIMULATE", TEXT))

    def test_noise_alone_gives_no_group(self):
        noise = PortableNoise(3)
        self.assertEqual(find_groups(recover_bits([noise.gauss(5000.0) for _ in range(64000)], RATE)), [])
        self.assertEqual(recover_bits([0.0] * 600, RATE), [])


class FilterTest(unittest.TestCase):
    def test_passes_low_and_stops_high(self):
        taps = lowpass(1000.0, 48000.0, 201)
        self.assertAlmostEqual(sum(taps), 1.0)
        for hz, expected in ((100.0, 1.0), (8000.0, 0.0)):
            tone = [math.sin(2 * math.pi * hz * i / 48000.0) for i in range(4800)]
            self.assertAlmostEqual(max(abs(v) for v in decimate(tone, taps, 4)), expected, delta=0.02)

    def test_complex_samples_are_filtered_part_by_part(self):
        out = decimate([1 + 2j] * 40, lowpass(1000.0, 48000.0, 21), 2)
        self.assertEqual(len(out), 10)
        self.assertAlmostEqual(out[0], 1 + 2j)


if __name__ == "__main__":
    unittest.main()
