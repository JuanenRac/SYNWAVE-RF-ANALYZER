# =============================================================================
# SYNWAVE - tests/test_tuning.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Changing the frequency, width and gain of the receiver from a client. Synthetic signals only: nothing is received."""
import hashlib
import http.client
import json
import sys
import threading
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import receiver  # noqa: E402
from synwave_analyzer.__main__ import synthetic_tuner  # noqa: E402
from synwave_analyzer.config import ConfigError  # noqa: E402
from synwave_analyzer.service import API, Analyzer, NotTunable, make_server, retuned  # noqa: E402

CONFIG = receiver.load(block_seconds=0.1, averages=8, waterfall_rows=3, listen_port=0)


def analyzer(config=CONFIG):
    tuner = synthetic_tuner(config.frequency_hz)
    return Analyzer(config, tuner(config), tuner=tuner)


class RetunedTest(unittest.TestCase):
    def test_only_what_was_asked_changes_within_a_band(self):
        changed = retuned(CONFIG, {"frequency_hz": 100_500_000.0, "gain_db": 33})
        self.assertEqual((changed.frequency_hz, changed.gain_db, changed.sample_rate_hz), (100_500_000, 33.0, CONFIG.sample_rate_hz))
        self.assertEqual((changed.channel_width_hz, changed.tune_offset_hz), (CONFIG.channel_width_hz, CONFIG.tune_offset_hz))

    def test_the_channel_follows_the_band(self):
        dab = retuned(CONFIG, {"frequency_hz": 227_360_000, "sample_rate_hz": 2_048_000})
        self.assertEqual((dab.channel_width_hz, dab.tune_offset_hz), (1_536_000.0, 0))
        fm = retuned(dab, {"frequency_hz": 98_000_000})
        self.assertEqual((fm.channel_width_hz, fm.tune_offset_hz), (200_000.0, 250_000))

    def test_refused(self):
        for changes in ({}, None, [], {"ppm": 1}, {"frequency_hz": 1000}, {"frequency_hz": 98e6 + 0.5}, {"frequency_hz": "98000000"},
                        {"frequency_hz": True}, {"sample_rate_hz": 1_000_000}, {"gain_db": 0}, {"gain_db": 51},
                        {"gain_db": float("nan")}):
            with self.assertRaises(ConfigError, msg=changes):
                retuned(CONFIG, changes)


class AnalyzerTest(unittest.TestCase):
    def test_the_next_block_is_of_the_new_tuning(self):
        a = analyzer()
        self.assertTrue(a.step())
        answer = a.retune({"frequency_hz": 98_200_000, "sample_rate_hz": 2_048_000, "gain_db": 30})
        self.assertEqual((answer["frequency_hz"], answer["sample_rate_hz"], answer["gain_db"]), (98_200_000, 2_048_000, 30.0))
        # Nothing of the old tuning is left to be taken for the new.
        self.assertIsNone(a.answer(API)["frequency_hz"])
        self.assertEqual(a.answer(API + "/waterfall")["rows"], [])
        self.assertTrue(a.step())
        summary = a.answer(API)
        self.assertEqual((summary["frequency_hz"], summary["sample_rate_hz"]), (98_200_000, 2_048_000))
        self.assertEqual((summary["tuning"]["tunable"], summary["simulated"], summary["receive_only"]), (True, True, True))

    def test_a_block_measured_during_a_change_is_dropped(self):
        a = analyzer()
        source = a.source

        def source_that_retunes():
            block = source()
            a.retune({"gain_db": 25})
            return block

        a.source = source_that_retunes
        self.assertFalse(a.step())
        self.assertIsNone(a.answer(API)["frequency_hz"])
        self.assertTrue(a.step())
        self.assertEqual(a.config.gain_db, 25.0)

    def test_a_recording_cannot_be_tuned(self):
        a = Analyzer(CONFIG, analyzer().source)
        self.assertFalse(a.answer(API)["tuning"]["tunable"])
        with self.assertRaises(NotTunable):
            a.retune({"gain_db": 25})


class HttpTest(unittest.TestCase):
    def serve(self, a):
        server = make_server(a)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def post(self, port, body, path=API + "/tuning", **headers):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.addCleanup(connection.close)
        connection.request("POST", path, body, {"Content-Type": "application/json", **headers})
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())

    def test_tuning_over_http(self):
        port = self.serve(analyzer())
        status, body = self.post(port, '{"frequency_hz": 101000000}')
        self.assertEqual((status, body["tuning"]["frequency_hz"]), (200, 101_000_000))
        self.assertEqual(self.post(port, '{"frequency_hz": 1}')[0], 400)
        self.assertEqual(self.post(port, "not json")[0], 400)
        self.assertEqual(self.post(port, "{}" + " " * 2000)[0], 413)
        self.assertEqual(self.post(port, "{}", path=API)[0], 404)
        # What a page of another site could send.
        self.assertEqual(self.post(port, "{}", **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.post(port, "{}", Host="elsewhere.example")[0], 403)

    def test_with_a_token_the_change_needs_it(self):
        token = "a-long-random-token-for-this-test"
        config = replace(CONFIG, token_sha256=hashlib.sha256(token.encode()).hexdigest())
        port = self.serve(analyzer(config))
        self.assertEqual(self.post(port, '{"gain_db": 25}')[0], 401)
        self.assertEqual(self.post(port, '{"gain_db": 25}', Authorization="Bearer " + token)[0], 200)

    def test_a_recording_answers_conflict(self):
        port = self.serve(Analyzer(CONFIG, analyzer().source))
        self.assertEqual(self.post(port, '{"gain_db": 25}')[0], 409)


if __name__ == "__main__":
    unittest.main()
