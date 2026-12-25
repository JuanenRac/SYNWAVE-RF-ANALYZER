# =============================================================================
# SYNWAVE - tests/test_receiver_service.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Receiver settings, capture, results and HTTP API. A stand-in program takes the place of rtl_sdr: nothing is received."""
import hashlib
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import iq, receiver  # noqa: E402
from synwave_analyzer.__main__ import file_source, main  # noqa: E402
from synwave_analyzer.config import ConfigError  # noqa: E402
from synwave_analyzer.iq import IqBlock  # noqa: E402
from synwave_analyzer.measure import MeasureError  # noqa: E402
from synwave_analyzer.scene import synthetic_block  # noqa: E402
from synwave_analyzer.service import Analyzer, make_server  # noqa: E402

CONFIG = receiver.load(block_seconds=0.8, waterfall_rows=3, listen_port=0)
BLOCK = synthetic_block(CONFIG)

FAKE = """import sys
args = sys.argv[1:]
assert args[-1] == "-" and "-g" in args
count = int(args[args.index("-n") + 1])
sys.stdout.buffer.write(bytes([128, 127]) * (count if "-d" in args and args[args.index("-d") + 1] == "0" else 1))
"""


class ConfigTest(unittest.TestCase):
    def test_the_shipped_file_listens_only_on_this_computer(self):
        config = receiver.load()
        self.assertEqual((config.listen_host, config.token_sha256), ("127.0.0.1", ""))

    def test_refused_values(self):
        raw = json.loads(receiver.DEFAULT_PATH.read_text(encoding="utf-8"))
        for change in ({"gain_db": 0}, {"sample_rate_hz": 500000}, {"frequency_hz": 1000}, {"frequency_hz": 98e6 + 0.5},
                       {"tune_offset_hz": 500000}, {"fft_size": 1000}, {"token_sha256": "abc"}, {"rtl_sdr_command": "rtl_sdr"},
                       {"listen_host": 1}, {"ppm": True}, {"extra": 1}):
            with self.assertRaises(ConfigError, msg=change):
                receiver.parse({**raw, **change})
        with self.assertRaises(ConfigError):
            receiver.parse([])
        with self.assertRaises(ConfigError):
            receiver.load("does-not-exist.json")

    def test_beyond_this_computer_a_token_is_needed(self):
        with self.assertRaises(ConfigError):
            make_server(Analyzer(replace(CONFIG, listen_host="0.0.0.0"), lambda: BLOCK))


class CaptureTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        fake = self.folder / "fake_rtl_sdr.py"
        fake.write_text(FAKE, encoding="utf-8")
        self.config = replace(CONFIG, rtl_sdr_command=[sys.executable, str(fake)])

    def test_a_capture_tunes_above_the_frequency_and_reads_the_block(self):
        command = receiver.capture_command(self.config, 10)
        self.assertEqual(command[command.index("-f") + 1], "98250000")
        block = receiver.capture(self.config, 1000)
        self.assertEqual((len(block.samples), block.origin, block.simulated), (1000, "rtl-sdr", False))

    def test_a_short_or_missing_capture_fails(self):
        with self.assertRaises(MeasureError):
            receiver.capture(replace(self.config, device_index=1), 1000)
        with self.assertRaises(MeasureError):
            receiver.capture(replace(self.config, rtl_sdr_command=[str(self.folder / "nothing")]), 10)

    def test_a_recording_is_played_again_from_the_start(self):
        path = self.folder / "r.cu8"
        iq.write_file(path, bytes(range(10)) * 2, CONFIG.sample_rate_hz, None, "synthetic")
        read = file_source(str(path), replace(CONFIG, block_seconds=0.05))
        first = read().samples
        self.assertEqual(read().samples, first)

    def test_the_command_line_writes_and_measures_a_synthetic_recording(self):
        out = self.folder / "s.cu8"
        quiet = io.StringIO()
        with redirect_stdout(quiet), redirect_stderr(quiet):
            self.commands(out)
        self.assertIn('"simulated": true', quiet.getvalue())

    def commands(self, out):
        self.assertEqual(main(["synth", str(out), "--seconds", "0.05"]), 0)
        self.assertEqual(iq.read_file(out).origin, "synthetic")
        self.assertEqual(main(["measure", str(out)]), 0)
        self.assertEqual(main(["measure", str(self.folder / "none.cu8")]), 1)
        self.assertEqual(main(["capture", str(self.folder / "c.cf32")]), 1)


class ServiceTest(unittest.TestCase):
    def test_nothing_is_answered_as_measured_before_the_first_block(self):
        analyzer = Analyzer(CONFIG, lambda: BLOCK)
        document = analyzer.answer("/api/v1/analyzer")
        self.assertEqual((document["state"], document["channel"], document["simulated"]), ("waiting", None, None))
        self.assertIsNone(analyzer.answer("/api/v1/analyzer/fm")["fm"])
        self.assertIsNone(analyzer.answer("/api/v1/analyzer/spectrum")["spectrum"])
        self.assertIsNone(analyzer.answer("/other"))

    def test_a_block_gives_channel_fm_and_a_waterfall_marked_as_simulated(self):
        now = [1000.0]
        blocks = [BLOCK]

        def source():
            if not blocks:
                raise MeasureError("receiver gone")
            return blocks[0]

        analyzer = Analyzer(CONFIG, source, clock=lambda: now[0])
        self.assertTrue(analyzer.step())
        document = analyzer.answer("/api/v1/analyzer")
        self.assertEqual((document["state"], document["simulated"], document["calibrated"], document["level_unit"]),
                         ("ok", True, False, "dBFS"))
        self.assertEqual(document["frequency_hz"], 98_000_000.0)
        self.assertAlmostEqual(document["channel"]["power_dbfs"], -6.0, delta=0.3)
        fm = analyzer.answer("/api/v1/analyzer/fm")["fm"]
        self.assertEqual((fm["status"], fm["simulated"], fm["rds"]["pi"], fm["rds"]["ps"]), ("ok", True, "F201", "SIMULATE"))
        self.assertAlmostEqual(fm["pilot_deviation_hz"], 6750.0, delta=200.0)
        self.assertAlmostEqual(fm["pilot_frequency_hz"], 19000.0, delta=0.5)
        self.assertAlmostEqual(fm["carrier_offset_hz"], 0.0, delta=100.0)
        self.assertGreater(fm["rds_band_rms_hz"], 1000.0)
        self.assertAlmostEqual(fm["rds_deviation_hz"], 3000.0, delta=600.0)
        self.assertEqual((fm["bs412"]["covered_s"], fm["bs412"]["complete"]), (fm["duration_s"], False))
        self.assertLess(fm["rds"]["block_error_rate"], 0.2)
        self.assertGreater(fm["rds"]["groups_per_second"], 5.0)
        # The names of fm-telemetry.schema.json of SYNWAVE-CORE.
        mpx, rds = fm["telemetry"]["mpx"], fm["telemetry"]["rds"]
        self.assertEqual(sorted(mpx), ["deviation_peak_hz", "pilot_deviation_hz", "pilot_frequency_hz", "power_dbr",
                                       "rds_deviation_hz", "spectrum"])
        self.assertEqual(sorted(rds), ["af_hz", "block_error_rate", "ct", "enabled", "groups_per_second", "ms", "pi", "ps",
                                       "pty", "rt", "ta", "tp"])
        self.assertEqual((rds["pi"], rds["enabled"]), ("F201", None))
        self.assertEqual(mpx["power_dbr"], fm["bs412"]["power_dbr"])
        self.assertEqual(mpx["deviation_peak_hz"], fm["peak_deviation_hz"])
        self.assertEqual(sorted(mpx["spectrum"]), ["level_db", "start_hz", "step_hz"])
        self.assertTrue(all(-200.0 <= v <= 40.0 for v in mpx["spectrum"]["level_db"]))
        blocks.clear()
        now[0] += 5.0
        self.assertFalse(analyzer.step())
        document = analyzer.answer("/api/v1/analyzer/waterfall")
        self.assertEqual((document["state"], document["stale"], document["age_s"], len(document["rows"])), ("error", True, 5.0, 1))

    def test_noise_alone_is_not_read_as_a_station(self):
        noise = synthetic_block(CONFIG, level=0.0, noise=0.1, count=100_000)
        result = Analyzer(CONFIG, lambda: noise).process(noise)
        self.assertEqual(result["fm"], {"status": "no_carrier"})

    def test_outside_the_fm_band_and_outside_the_recording(self):
        silent = IqBlock([0.1 + 0j] * 70_000, CONFIG.sample_rate_hz, 200e6, "synthetic")
        result = Analyzer(replace(CONFIG, frequency_hz=200_000_000), lambda: silent).process(silent)
        self.assertEqual(result["fm"], {"status": "not_an_fm_frequency"})
        with self.assertRaises(MeasureError):
            Analyzer(CONFIG, lambda: silent).process(silent)

    def test_http_needs_the_token_and_reads_are_not_written(self):
        config = replace(CONFIG, token_sha256=hashlib.sha256(b"secret").hexdigest())
        analyzer = Analyzer(config, lambda: BLOCK)
        server = make_server(analyzer)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def get(path, token=None, method="GET"):
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            try:
                with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers, method=method), timeout=10) as reply:
                    return reply.status, json.load(reply)
            except urllib.error.HTTPError as error:
                error.close()
                return error.code, None

        self.assertEqual(get("/api/health")[1]["status"], "ok")
        self.assertEqual(get("/api/v1/analyzer")[0], 401)
        self.assertEqual(get("/api/v1/analyzer", "wrong")[0], 401)
        self.assertEqual(get("/api/v1/analyzer", "secret")[1]["state"], "waiting")
        self.assertEqual(get("/api/v1/none", "secret")[0], 404)
        self.assertEqual(get("/api/v1/analyzer", "secret", "POST")[0], 404)


if __name__ == "__main__":
    unittest.main()
