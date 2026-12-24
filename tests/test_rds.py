# =============================================================================
# SYNWAVE - tests/test_rds.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""RDS decoding and the filters, on SYNTHETIC composite signals."""
import math
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer.filters import decimate, lowpass  # noqa: E402
from synwave_analyzer.rds import (  # noqa: E402
    RdsData, block_errors, clock_group, find_groups, group_bits, recover_bits, station_groups, subcarrier_deviation, waveform,
)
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
            {"pi": "1234", "ps": "RADIO 1 ", "radiotext": TEXT, "pty": 9, "tp": True, "ta": True, "ms": False, "ct": None, "af_hz": []},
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

    def test_music_flag_other_frequencies_and_clock(self):
        frequencies = [89_100_000, 99_900_000, 107_900_000]
        station = read(station_groups(0x1234, "RADIO 1", ms=True, af_hz=frequencies))
        self.assertEqual((station.ms, station.to_dict()["af_hz"], station.ps), (True, frequencies, "RADIO 1 "))
        # The words of the date are compared with their positions in IEC 62106: day 51544 is 1 January 2000.
        moment = datetime(2000, 1, 1, 0, 30, tzinfo=timezone(timedelta(hours=1)))
        group = clock_group(0x1234, moment)
        day = (group[1] & 3) << 15 | group[2] >> 1
        self.assertEqual((group[1] >> 11, day, (group[2] & 1) << 4 | group[3] >> 12, group[3] >> 6 & 0x3F, group[3] & 0x3F),
                         (8, 51543, 23, 30, 2))
        station.add(group)
        self.assertEqual(station.ct, "2000-01-01T00:30:00+01:00")
        station.add((0x1234, group[1], group[2], 0xFFFF))
        self.assertEqual(station.ct, "2000-01-01T00:30:00+01:00")

    def test_block_errors_are_counted_block_by_block_and_through_a_loss_of_step(self):
        bits = bits_of(station_groups(0x1234, "TEST", TEXT))
        total = len(bits) // 26
        self.assertEqual(block_errors(bits), (0, total))
        damaged = list(bits)
        damaged[104 + 3] ^= 1
        damaged[104 + 26 + 3] ^= 1
        self.assertEqual(block_errors(damaged), (2, total))
        bad, counted = block_errors(bits[:208] + bits[209:])  # one bit is lost
        self.assertTrue(0 < bad <= 4 and counted >= total - 4, (bad, counted))
        self.assertEqual(block_errors([0, 1] * 300), (0, 0))

    def test_the_deviation_of_the_subcarrier_is_read_beside_the_pilot(self):
        count = 64000
        rds = waveform(bits_of(station_groups(0x1234, "TEST")), RATE, count, 3000.0)
        mpx = [r + 6750.0 * math.sin(2 * math.pi * 19000.0 * i / RATE) for i, r in enumerate(rds)]
        self.assertAlmostEqual(subcarrier_deviation(mpx, RATE), 3000.0, delta=300.0)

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
