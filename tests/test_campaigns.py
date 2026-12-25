# =============================================================================
# SYNWAVE - tests/test_campaigns.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Measurement campaigns, their reports and the comparison of two runs, on SYNTHETIC signals only."""
import io
import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import campaigns, receiver, reports  # noqa: E402
from synwave_analyzer.__main__ import main, synthetic_tuner  # noqa: E402
from synwave_analyzer.config import ConfigError  # noqa: E402
from synwave_analyzer.service import API, Analyzer, NotTunable, make_server  # noqa: E402

CONFIG = receiver.load(block_seconds=0.3, listen_port=0)
PLAN = {"name": "city route", "frequencies": [{"frequency_hz": 98_000_000, "label": "one (a)"}, 100_500_000], "blocks": 1}


def analyzer_of(store, clock=None):
    tuner = synthetic_tuner(CONFIG.frequency_hz)
    given = {} if clock is None else {"clock": clock}
    return Analyzer(CONFIG, tuner(CONFIG), tuner=tuner, store=store, **given)


def finish(analyzer):
    for _ in range(10):
        analyzer.step()
        if analyzer.job is None:
            return
    raise AssertionError("the run did not end")


class PlanTest(unittest.TestCase):
    def test_a_range_becomes_its_frequencies_and_off_is_the_default(self):
        plan = campaigns.normalise({"name": "band", "range": {"start_hz": 88e6, "stop_hz": 89e6, "step_hz": 500_000}})
        self.assertEqual([p["frequency_hz"] for p in plan["frequencies"]], [88_000_000, 88_500_000, 89_000_000])
        self.assertFalse(plan["enabled"])
        self.assertFalse(campaigns.Store().switch)

    def test_what_is_not_a_campaign_is_refused(self):
        for body in ({"name": "../x", "frequencies": [98e6]}, {"name": "x\n", "frequencies": [98e6]}, {"name": "x"},
                     {"name": "x", "frequencies": []}, {"name": "x", "frequencies": [1.0]},
                     {"name": "x", "frequencies": [98e6], "blocks": 0}, {"name": "x", "frequencies": [98e6], "other": 1},
                     {"name": "x", "frequencies": [98e6], "schedule": {"daily_at_utc": ["25:00"]}},
                     {"name": "x", "range": {"start_hz": 88e6, "stop_hz": 108e6, "step_hz": 1000}}):
            self.assertRaises(ConfigError, campaigns.normalise, body)

    def test_the_schedules(self):
        every = campaigns.normalise({**PLAN, "enabled": True, "schedule": {"every_minutes": 10}})
        self.assertTrue(campaigns.is_due(every, None, 1000.0))
        self.assertFalse(campaigns.is_due(every, 1000.0, 1599.0))
        self.assertTrue(campaigns.is_due(every, 1000.0, 1600.0))
        self.assertFalse(campaigns.is_due({**every, "enabled": False}, None, 1000.0))
        daily = campaigns.normalise({**PLAN, "enabled": True, "schedule": {"daily_at_utc": ["08:00"]}})
        eight = 86400 * 100 + 8 * 3600
        self.assertTrue(campaigns.is_due(daily, None, eight + 5))
        self.assertFalse(campaigns.is_due(daily, eight + 5, eight + 60))
        self.assertFalse(campaigns.is_due(daily, None, eight - 5))
        self.assertFalse(campaigns.is_due(daily, None, eight + 4000))

    def test_a_damaged_file_runs_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plans.json"
            path.write_text("{", encoding="utf-8")
            store = campaigns.Store(path, folder, enabled=True)
            self.assertFalse(store.switch)
            self.assertIsNotNone(store.error)


class RunTest(unittest.TestCase):
    def test_runs_reports_and_comparison(self):
        with tempfile.TemporaryDirectory() as folder:
            store = campaigns.Store(Path(folder) / "plans.json", Path(folder) / "runs")
            analyzer = analyzer_of(store)
            store.save(PLAN)
            self.assertRaises(NotTunable, analyzer.start_campaign, "city route")
            analyzer.set_campaigns({"action": "enable", "enabled": True})
            for _ in range(2):
                analyzer.set_campaigns({"action": "run", "name": "city route"})
                finish(analyzer)
            listing = analyzer.answer(API + "/campaigns")["campaigns"]
            self.assertEqual([r["status"] for r in listing["runs"]], ["done", "done"])
            first, second = (store.load_run(r["id"]) for r in listing["runs"])
            station, empty = first["points"]
            self.assertTrue(first["simulated"])
            self.assertFalse(first["calibrated"])
            self.assertEqual(station["fm_status"], "ok")
            self.assertIsNotNone(station["peak_deviation_hz"])
            self.assertIsNone(station["power_dbm"])
            self.assertEqual(empty["fm_status"], "no_carrier")
            self.assertIsNone(empty["peak_deviation_hz"])
            changes = campaigns.compare(first, second)
            self.assertTrue(changes["levels_comparable"])
            self.assertEqual(changes["points"][0]["delta"]["power_dbfs"], 0.0)
            text = reports.run_csv(first)
            self.assertIn("one (a)", text)
            self.assertEqual(len(text.splitlines()), 3)
            self.assertIn("power_dbfs_delta", reports.compare_csv(changes))
            for language in reports.LANGUAGES:
                for data in (reports.run_pdf(first, language), reports.compare_pdf(changes, language)):
                    self.assertTrue(data.startswith(b"%PDF-") and data.endswith(b"%%EOF\n"))
                    # The table of places of a PDF has to point at its objects.
                    start = int(data.rsplit(b"startxref\n", 1)[1].split()[0])
                    self.assertEqual(data[start : start + 4], b"xref")
                    for number, place in enumerate(re.findall(rb"(\d{10}) 00000 n", data[start:]), 1):
                        self.assertTrue(data[int(place) :].startswith(b"%d 0 obj" % number))
            other = {**second, "conditions": {**second["conditions"], "gain_db": 30.0}}
            changes = campaigns.compare(first, other)
            self.assertFalse(changes["levels_comparable"])
            self.assertIsNone(changes["points"][0]["delta"]["power_dbfs"])
            self.assertIsNotNone(changes["points"][0]["delta"]["snr_db"])

    def test_every_language_has_every_text(self):
        keys = set(reports.texts("en"))
        for language in reports.LANGUAGES:
            self.assertEqual(set(reports.texts(language)), keys, language)

    def test_a_schedule_runs_only_while_both_switches_are_on(self):
        with tempfile.TemporaryDirectory() as folder:
            now = [1_000_000.0]
            store = campaigns.Store(Path(folder) / "plans.json", Path(folder) / "runs", keep_runs=2)
            analyzer = analyzer_of(store, clock=lambda: now[0])
            store.save({**PLAN, "enabled": True, "schedule": {"every_minutes": 5}})
            finish(analyzer)
            self.assertEqual(store.run_ids(), [])
            store.set_enabled(True)
            for _ in range(3):
                analyzer.step()
                finish(analyzer)
                now[0] += 301.0
            self.assertEqual(len(store.run_ids()), 2, "only the newest runs are kept")

    def test_over_http(self):
        with tempfile.TemporaryDirectory() as folder:
            store = campaigns.Store(Path(folder) / "plans.json", Path(folder) / "runs")
            analyzer = analyzer_of(store)
            server = make_server(analyzer)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}{API}"

            def post(body, path="/campaigns"):
                request = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
                with urllib.request.urlopen(request, timeout=10) as answer:
                    return json.load(answer)

            def get(path):
                with urllib.request.urlopen(base + path, timeout=10) as answer:
                    return answer.headers["Content-Type"], answer.read()

            try:
                post({"action": "enable", "enabled": True})
                post({"action": "save", "campaign": PLAN})
                post({"action": "run", "name": "city route"})
                finish(analyzer)
                run_id = json.loads(get("/campaigns")[1])["campaigns"]["runs"][0]["id"]
                kind, data = get(f"/campaigns/run?id={run_id}&format=pdf&lang=es")
                self.assertEqual((kind, data[:5]), ("application/pdf", b"%PDF-"))
                self.assertEqual(get(f"/campaigns/compare?a={run_id}&b={run_id}&format=csv")[0], "text/csv; charset=utf-8")
                self.assertEqual(json.loads(get(f"/campaigns/run?id={run_id}")[1])["id"], run_id)
                for wrong in ("/campaigns/run?id=../x", f"/campaigns/run?id={run_id}&format=doc", "/campaigns/run"):
                    with self.assertRaises(urllib.error.HTTPError) as refused:
                        get(wrong)
                    self.assertEqual(refused.exception.code, 400)
                    refused.exception.close()
                self.assertIn("fm_history", post({"action": "reset"}, "/fm/history"))
            finally:
                server.shutdown()
                server.server_close()

    def test_the_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = json.loads(receiver.DEFAULT_PATH.read_text(encoding="utf-8"))
            settings.update(block_seconds=0.3, campaign_file=str(Path(folder) / "plans.json"),
                            campaign_dir=str(Path(folder) / "runs"), calibration_file=str(Path(folder) / "cal.json"))
            config = Path(folder) / "receiver.json"
            config.write_text(json.dumps(settings), encoding="utf-8")
            plan = Path(folder) / "plan.json"
            plan.write_text(json.dumps(PLAN), encoding="utf-8")
            report = Path(folder) / "report.pdf"

            def command(*words):
                out = io.StringIO()
                with redirect_stdout(out), redirect_stderr(io.StringIO()):
                    code = main(["--config", str(config), "campaign", *words])
                return code, out.getvalue()

            self.assertEqual(command("save", str(plan))[0], 0)
            code, out = command("run", "city route", "--synthetic", "--out", str(report))
            self.assertEqual(code, 0)
            self.assertTrue(report.read_bytes().startswith(b"%PDF-"))
            run_id = json.loads(out)["id"]
            self.assertEqual(command("compare", run_id, run_id, "--out", str(Path(folder) / "c.csv"))[0], 0)
            self.assertEqual(command("run", "city route")[0], 1)
            self.assertEqual(command("delete", "nobody")[0], 1)


if __name__ == "__main__":
    unittest.main()
