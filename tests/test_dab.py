# =============================================================================
# SYNWAVE - tests/test_dab.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""DAB modulator and measurements on SYNTHETIC samples: the facts stated by EN 300 401 first, then the whole chain."""
import io
import json
import random
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))

from synwave_analyzer import iq, receiver as settings  # noqa: E402
from synwave_analyzer.__main__ import main  # noqa: E402
from synwave_analyzer.dab import coding, eti, fic, mask, modulator, pattern, receiver, tables  # noqa: E402
from synwave_analyzer.measure import MeasureError  # noqa: E402
from synwave_analyzer.service import Analyzer  # noqa: E402

RATE = tables.SAMPLE_RATE_HZ
FRAMES = eti.read_stream(pattern.eti_stream(8))
CLEAN = modulator.modulate(FRAMES)


class StandardFactsTest(unittest.TestCase):
    def test_dispersal_sequence_and_crc(self):
        self.assertEqual(tables.PRBS[:16], [0, 0, 0, 0, 0, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 0])
        self.assertEqual(eti.crc16(b"123456789"), 0xD64E)

    def test_puncturing_vectors(self):
        for index in range(1, 25):
            self.assertEqual(sum(tables.puncturing_vector(index)), 8 + index)
        self.assertEqual("".join(map(str, tables.puncturing_vector(5))), "11001100110010001100100011001000")

    def test_coded_lengths_are_the_capacity_units_of_every_equal_protection_profile(self):
        for option, step in ((0, 8), (1, 32)):
            for level in (1, 2, 3, 4):
                for bitrate in (step, 2 * step, 6 * step, 12 * step):
                    mask_bits = coding.puncturing_mask(tables.eep_profile(bitrate, option, level))
                    bits = sum(mask_bits)
                    self.assertEqual(bits % 64, 0, (option, level, bitrate))
                    self.assertEqual(tables.eep_bitrate_kbps(bits // 64, option, level), bitrate, (option, level, bitrate))
        self.assertEqual(sum(coding.puncturing_mask(coding.FIC_PROFILE)), tables.FIC_CODEWORD_BITS)

    def test_frequency_interleaver_and_phase_reference(self):
        table = tables.frequency_interleaver()
        self.assertEqual(table[:4], (-513, -14, 329, 692))  # table 25
        self.assertEqual(table[-2:], (606, 197))
        self.assertEqual(sorted(table), [k for k in range(-768, 769) if k])
        reference = tables.phase_reference()
        self.assertEqual([k for k, _ in reference], [k for k in range(-768, 769) if k])
        self.assertTrue(all(z in (1, 1j, -1, -1j) for _, z in reference))

    def test_transmission_frame_lasts_96_ms(self):
        self.assertEqual(tables.TF, 196608)
        self.assertEqual(len(CLEAN), 2 * tables.TF)
        self.assertEqual(max(abs(v) for v in CLEAN[64:tables.TNULL - 64]), 0.0)


class ShortFormTest(unittest.TestCase):
    def test_unequal_protection_is_read_from_table_8(self):
        self.assertEqual(len(tables.UEP_TABLE), 64)
        self.assertEqual((tables.UEP_TABLE[0], tables.UEP_TABLE[35], tables.UEP_TABLE[63]), ((32, 5, 16), (128, 3, 96), (384, 1, 416)))
        # FIG 0/1 as SYNWAVE-MUX writes it: sub-channel 2 short form index 35, 3 long form, 4 short form index 0.
        fig = bytes((0x0B, 0x01, 0x08, 0x00, 35, 0x0C, 96, 0x94, 42, 0x10, 138, 0))
        body = (fig + b"\xff").ljust(30, b"\x00")
        multiplex = fic.Multiplex()
        multiplex.feed(body + eti.crc16(body).to_bytes(2, "big"))
        document = multiplex.document()
        self.assertEqual([(c["id"], c["start_cu"], c["size_cu"], c["bitrate_kbps"], c["protection"]["profile"],
                           c["protection"]["level"]) for c in document["subchannels"]],
                         [(2, 0, 96, 128, "UEP", 3), (3, 96, 42, 64, "EEP_B", 2), (4, 138, 16, 32, "UEP", 5)])
        self.assertEqual(document["capacity"]["used_cu"], 154)


class CodingTest(unittest.TestCase):
    def test_viterbi_recovers_data_with_errors(self):
        source = random.Random(3)
        data = [source.getrandbits(1) for _ in range(768)]
        sent = coding.encode(data, coding.FIC_PROFILE)
        soft = [-1.0 if bit else 1.0 for bit in sent]
        for at in range(5, len(soft), 37):
            soft[at] = -soft[at]
        self.assertEqual(coding.decode(soft, coding.FIC_PROFILE), data)

    def test_wrong_lengths_are_refused(self):
        with self.assertRaises(ValueError):
            coding.encode([0] * 8, coding.FIC_PROFILE)
        with self.assertRaises(ValueError):
            coding.decode([0.0] * 8, coding.FIC_PROFILE)


class ModulatorTest(unittest.TestCase):
    def test_damaged_or_short_input_is_refused(self):
        raw = bytearray(pattern.eti_stream(1))
        raw[120] ^= 1
        with self.assertRaises(eti.EtiError):
            eti.read_stream(bytes(raw))
        with self.assertRaises(eti.EtiError):
            eti.read_stream(b"")
        with self.assertRaises(MeasureError):
            modulator.modulate(FRAMES[:3])

    def test_unequal_protection_and_overlap_are_refused(self):
        channel = eti.SubChannel(1, 0, 0x10, bytes(192))
        fic = pattern.fic(0)
        frames = [eti.EtiFrame(n, fic, (channel,)) for n in range(4)]
        with self.assertRaises(MeasureError):
            modulator.common_frames(frames)
        twice = (eti.SubChannel(1, 0, 0x22, bytes(192)), eti.SubChannel(2, 40, 0x22, bytes(192)))
        with self.assertRaises(MeasureError):
            modulator.common_frames([eti.EtiFrame(n, fic, twice) for n in range(4)])


class ReceiverTest(unittest.TestCase):
    def check_multiplex(self, report):
        multiplex = report["multiplex"]
        self.assertEqual(multiplex["ensemble"], {"eid": "4FFF", "ecc": "E1", "label": "SYNWAVE TEST", "short_label": "SYNWAVE", "mode": 1})
        self.assertEqual(multiplex["capacity"], {"total_cu": 864, "used_cu": 66})
        self.assertEqual([(c["id"], c["start_cu"], c["size_cu"], c["bitrate_kbps"], c["protection"]["profile"], c["protection"]["level"])
                          for c in multiplex["subchannels"]], [(1, 0, 48, 64, "EEP_A", 3), (2, 48, 18, 32, "EEP_B", 3)])
        self.assertEqual([(s["sid"], s["label"], s["codec"], s["subchannel_ids"]) for s in multiplex["services"]],
                         [("4001", "Test radio one", "DAB_PLUS", [1]), ("4002", "Test radio two", "DAB_PLUS", [2])])
        self.assertEqual(multiplex["fic"]["crc_errors"], 0)

    def test_a_clean_file_in_eight_bits(self):
        samples, _ = iq.decode(iq.encode(CLEAN, "cu8"), "cu8")
        report = receiver.analyse(samples, RATE)
        self.assertEqual(report["status"], "ok")
        self.check_multiplex(report)
        self.assertEqual((report["sync"]["frame_start_sample"], report["sync"]["frames_analysed"]), (0, 2))
        self.assertGreater(report["mer_db"], 33.0)
        self.assertEqual(report["occupancy"]["active_carriers"], 1536)
        self.assertAlmostEqual(report["occupancy"]["occupied_bandwidth_hz"], 1_524_000.0, delta=8000.0)
        self.assertGreater(report["occupancy"]["null_depth_db"], 20.0)

    def test_noise_frequency_error_and_late_start_are_measured(self):
        report = receiver.analyse(modulator.impair(CLEAN, RATE, snr_db=12.0, offset_hz=-25300.0, delay=5000, seed=7), RATE)
        self.check_multiplex(report)
        self.assertEqual(report["sync"]["frame_start_sample"], 5000)
        self.assertAlmostEqual(report["sync"]["frequency_offset_hz"], -25300.0, delta=5.0)
        self.assertAlmostEqual(report["mer_db"], 12.0, delta=0.4)
        self.assertFalse(report["mask"]["masks"]["other_cases"]["passed"])  # the noise is over the mask

    def test_the_window_keeps_the_mask_and_its_absence_does_not(self):
        shaped = modulator.modulate(FRAMES[:4], oversample=2)
        report = receiver.analyse(shaped + shaped[:6000], 2 * RATE)
        self.assertGreater(report["mask"]["checked_up_to_offset_hz"], 2_000_000.0)
        for figures in report["mask"]["masks"].values():
            self.assertTrue(figures["passed"], report["mask"])
        square = modulator.modulate(FRAMES[:4], oversample=2, window=0)
        report = receiver.analyse(square + square[:6000], 2 * RATE)
        self.assertFalse(report["mask"]["masks"]["critical_area"]["passed"])
        self.check_multiplex(report)

    def test_noise_silence_short_blocks_and_other_rates_are_not_read(self):
        source = random.Random(1)
        noise = [complex(source.gauss(0, 0.1), source.gauss(0, 0.1)) for _ in range(400_000)]
        self.assertEqual(receiver.analyse(noise, RATE)["status"], "no_dab_signal")
        self.assertEqual(receiver.analyse([0j] * 400_000, RATE)["status"], "no_dab_signal")
        self.assertEqual(receiver.analyse(CLEAN[:100_000], RATE)["status"], "no_dab_signal")
        self.assertEqual(receiver.analyse(CLEAN, 1_024_000), {"status": "sample_rate_not_supported"})

    def test_mask_limits(self):
        points = mask.MASKS["critical_area"]
        self.assertIsNone(mask.limit_db(points, 700_000.0))
        self.assertEqual(mask.limit_db(points, -770_000.0), -26.0)
        self.assertAlmostEqual(mask.limit_db(points, 870_000.0), -48.5)
        self.assertEqual(mask.limit_db(points, 2_500_000.0), -106.0)
        other = mask.MASKS["other_cases"]
        self.assertEqual(mask.limit_db(other, 970_000.0), -56.0)


class CommandAndServiceTest(unittest.TestCase):
    def test_a_written_file_is_marked_synthetic_and_measured_over_the_api(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "dab.cu8"
            config_path = Path(settings.DEFAULT_PATH).with_name("dab_receiver.json")
            self.assertEqual(main(["dab-synth", str(out), "--frames", "2"]), 0)
            block = iq.read_file(out)
            self.assertEqual((block.origin, block.simulated, block.sample_rate_hz, block.center_hz),
                             ("synthetic", True, float(RATE), 227_360_000.0))
            analyzer = Analyzer(settings.load(config_path), lambda: block)
            self.assertIsNone(analyzer.answer("/api/v1/analyzer/dab")["dab"])
            self.assertTrue(analyzer.step())
            document = analyzer.answer("/api/v1/analyzer/dab")
            self.assertEqual((document["dab"]["status"], document["dab"]["simulated"], document["simulated"]), ("ok", True, True))
            self.assertEqual(document["dab"]["multiplex"]["ensemble"]["label"], "SYNWAVE TEST")
            json.dumps(document, allow_nan=False)
            text = io.StringIO()
            with redirect_stdout(text):
                self.assertEqual(main(["--config", str(config_path), "measure", str(out)]), 0)
            self.assertEqual(json.loads(text.getvalue())["dab"]["status"], "ok")

    def test_an_eti_file_is_modulated_and_a_bad_one_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            source, out = Path(folder) / "mux.eti", Path(folder) / "dab.cf32"
            source.write_bytes(pattern.eti_stream(4))
            self.assertEqual(main(["dab-synth", str(out), "--eti", str(source), "--frames", "1"]), 0)
            self.assertEqual(out.stat().st_size, tables.TF * 8)
            source.write_bytes(b"not a multiplex")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(main(["dab-synth", str(out), "--eti", str(source)]), 1)


if __name__ == "__main__":
    unittest.main()
