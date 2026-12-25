# =============================================================================
# SYNWAVE - tests/test_calibration.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Calibration against a reference, on SYNTHETIC captures only: nothing is received."""
import cmath
import io
import json
import math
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
from synwave_analyzer import calibration, logbook, receiver, wizard  # noqa: E402
from synwave_analyzer.__main__ import main  # noqa: E402
from synwave_analyzer.config import ConfigError  # noqa: E402
from synwave_analyzer.iq import IqBlock  # noqa: E402
from synwave_analyzer.measure import MeasureError  # noqa: E402
from synwave_analyzer.scene import synthetic_block  # noqa: E402
from synwave_analyzer.service import API, Analyzer, make_server  # noqa: E402
from synwave_analyzer.synth import PortableNoise  # noqa: E402

CONFIG = receiver.load(block_seconds=0.3, listen_port=0)
REFERENCE_HZ = 98_000_000
CENTER_HZ = REFERENCE_HZ + CONFIG.tune_offset_hz


def carrier(ppm=0.0, amplitude=0.5, noise=0.002, clipped=0.0, origin="synthetic"):
    """A SYNTHETIC unmodulated carrier at the reference, seen by a receiver whose frequencies are `ppm` high."""
    rate = float(CONFIG.sample_rate_hz)
    step = 2.0 * math.pi * (REFERENCE_HZ * (1.0 + ppm * 1e-6) - CENTER_HZ) / rate
    generator = PortableNoise(3)
    samples = [amplitude * cmath.exp(1j * step * i) + complex(generator.gauss(noise), generator.gauss(noise))
               for i in range(CONFIG.block_samples)]
    return IqBlock(samples, rate, float(CENTER_HZ), origin, clipped)


BLOCK = carrier(ppm=12.0)


def made(calibrator, block=BLOCK, config=CONFIG, name="roof", dbm=-30.0):
    calibrator.keep("level", calibration.measure_level(block, config, REFERENCE_HZ, dbm))
    calibrator.keep("frequency", calibration.measure_frequency(block, config, REFERENCE_HZ))
    return calibrator.save_profile(name, "dipole", 20.0)


class MeasureTest(unittest.TestCase):
    def test_level_and_frequency_of_a_reference(self):
        level = calibration.measure_level(BLOCK, CONFIG, REFERENCE_HZ, -30)
        self.assertAlmostEqual(level["measured_dbfs"], -6.0, delta=0.3)
        self.assertAlmostEqual(level["offset_db"], -24.0, delta=0.3)
        for ppm in (12.0, -35.0, 0.0):
            found = calibration.measure_frequency(carrier(ppm=ppm), CONFIG, REFERENCE_HZ)
            self.assertAlmostEqual(found["error_ppm"], ppm, delta=0.1)

    def test_an_fm_station_is_a_frequency_reference(self):
        found = calibration.measure_frequency(synthetic_block(CONFIG), CONFIG, REFERENCE_HZ, "fm_station")
        self.assertAlmostEqual(found["error_ppm"], 0.0, delta=1.0)

    def test_what_is_not_a_reference_is_refused(self):
        silent = carrier(amplitude=0.0)
        for call in (lambda: calibration.measure_level(silent, CONFIG, REFERENCE_HZ, -30),
                     lambda: calibration.measure_frequency(silent, CONFIG, REFERENCE_HZ),
                     lambda: calibration.measure_frequency(carrier(ppm=250.0), CONFIG, REFERENCE_HZ),
                     lambda: calibration.measure_level(carrier(clipped=0.01), CONFIG, REFERENCE_HZ, -30),
                     lambda: calibration.measure_level(BLOCK, CONFIG, 120e6, -30),
                     lambda: calibration.measure_level(BLOCK, CONFIG, REFERENCE_HZ, -30, recording=True)):
            self.assertRaises(MeasureError, call)
        for value in (True, "1", float("nan"), 100.0):
            self.assertRaises(ConfigError, calibration.measure_level, BLOCK, CONFIG, REFERENCE_HZ, value)
        self.assertRaises(ConfigError, calibration.measure_frequency, BLOCK, CONFIG, REFERENCE_HZ, "guess")


class ProfileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sub" / "calibration.json"

    def test_off_as_it_comes_and_kept_in_its_file(self):
        first = calibration.Calibration(self.path)
        self.assertFalse(first.enabled)
        self.assertRaises(MeasureError, first.save_profile, "empty")
        made(first)
        made(first, name="bench", dbm=-40.0)
        first.select("roof")
        first.set_enabled(True)
        again = calibration.Calibration(self.path)
        self.assertEqual((again.enabled, again.active, sorted(again.profiles)), (True, "roof", ["bench", "roof"]))
        self.assertEqual((again.profiles["roof"]["antenna"], again.profiles["roof"]["attenuator_db"],
                          again.profiles["roof"]["simulated"]), ("dipole", 20.0, True))
        again.delete("roof")
        self.assertEqual((again.active, list(again.profiles)), (None, ["bench"]))
        for call in (lambda: again.select("roof"), lambda: again.delete("roof"), lambda: again.set_enabled(1)):
            self.assertRaises(ConfigError, call)

    def test_a_damaged_file_gives_no_figures(self):
        self.path.parent.mkdir()
        for text in ("{", "[]", '{"version": 9}', json.dumps({"version": 1, "enabled": True, "active": "x",
                                                             "profiles": {"x": {"level": {}}}})):
            self.path.write_text(text, encoding="utf-8")
            self.assertRaises(ConfigError, calibration.Calibration, self.path)

    def test_a_profile_holds_only_for_the_receiver_it_was_made_with(self):
        calibrator = calibration.Calibration()
        calibrator.set_enabled(True)
        made(calibrator)
        now = calibration.conditions_of(CONFIG, "synthetic")
        self.assertTrue(calibrator.status(now)["level_applied"] and calibrator.status(now)["frequency_applied"])
        for change, level, frequency in (({"origin": "rtl-sdr"}, "other_receiver", "other_receiver"),
                                         ({"device_index": 1}, "other_receiver", "other_receiver"),
                                         ({"gain_db": 10.0}, "other_gain", None),
                                         ({"frequency_hz": 200e6}, "other_frequency", None),
                                         ({"ppm": 5}, None, "other_ppm"),
                                         ({"recording": True}, "recording", "recording")):
            status = calibrator.status(replace(now, **change))
            self.assertEqual((status["level_reason"], status["frequency_reason"]), (level, frequency), change)
        calibrator.set_enabled(False)
        self.assertEqual(calibrator.status(now)["level_reason"], "disabled")


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.analyzer = Analyzer(CONFIG, lambda: BLOCK)
        self.assertTrue(self.analyzer.step())

    def test_uncalibrated_figures_stay_relative(self):
        document = self.analyzer.answer(API)
        self.assertEqual((document["calibrated"], document["channel"]["power_dbm"], document["frequency_corrected_hz"]),
                         (False, None, None))
        self.assertEqual(document["calibration"]["level_reason"], "disabled")

    def test_the_assistant_over_the_api(self):
        send = self.analyzer.set_calibration
        send({"action": "measure_level", "reference_hz": REFERENCE_HZ, "reference_dbm": -30})
        send({"action": "measure_frequency", "reference_hz": REFERENCE_HZ})
        send({"action": "save", "name": "roof", "antenna": "dipole", "attenuator_db": 10})
        self.assertFalse(self.analyzer.answer(API)["calibrated"])
        send({"action": "enable", "enabled": True})
        self.analyzer.set_markers({"markers_hz": [REFERENCE_HZ, 150e6]})
        document = self.analyzer.answer(API)
        self.assertTrue(document["calibrated"])
        self.assertAlmostEqual(document["channel"]["power_dbm"], -30.0, delta=0.05)
        self.assertEqual(document["level_unit"], "dBFS")
        self.assertIsNotNone(document["markers"][0]["level_dbm"])
        self.assertIsNone(document["markers"][1]["level_dbm"])
        signal = max(document["signals"], key=lambda s: s["power_dbfs"])
        self.assertAlmostEqual(signal["frequency_corrected_hz"], REFERENCE_HZ, delta=100)
        self.assertIsNotNone(signal["power_dbm"])
        for body in (None, {}, {"action": "format"}, {"action": "enable", "extra": 1}, {"action": []},
                     {"action": "select", "profile": "none such"}, {"action": "save", "name": " "}):
            self.assertRaises((ConfigError, MeasureError), send, body)

    def test_overload_and_a_stale_block_are_not_calibrated(self):
        self.analyzer.calibrator.set_enabled(True)
        made(self.analyzer.calibrator)
        overloaded = Analyzer(CONFIG, lambda: carrier(clipped=0.01), calibrator=self.analyzer.calibrator)
        overloaded.step()
        document = overloaded.answer(API)
        self.assertEqual((document["calibrated"], document["calibration"]["level_reason"], document["channel"]["power_dbm"]),
                         (False, "overload", None))
        empty = Analyzer(CONFIG, lambda: BLOCK)
        self.assertRaises(MeasureError, empty.set_calibration, {"action": "measure_frequency", "reference_hz": REFERENCE_HZ})

    def test_the_log_has_dbm_only_while_calibrated(self):
        with tempfile.TemporaryDirectory() as folder:
            self.analyzer.log = Path(folder) / "log.csv"
            self.analyzer.step()
            made(self.analyzer.calibrator)
            self.analyzer.calibrator.set_enabled(True)
            self.analyzer.step()
            lines = self.analyzer.log.read_text(encoding="utf-8").splitlines()
        names = lines[0].split(",")
        self.assertEqual(names, list(logbook.COLUMNS))
        first, second = (dict(zip(names, line.split(","))) for line in lines[1:])
        self.assertEqual((first["power_dbm"], first["calibration_profile"]), ("", ""))
        self.assertEqual((second["power_dbm"][:3], second["calibration_profile"]), ("-30", "roof"))

    def test_over_http(self):
        server = make_server(self.analyzer)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}{API}/calibration"

        def post(body):
            request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=10) as reply:
                    return reply.status, json.load(reply)
            except urllib.error.HTTPError as error:
                with error:
                    return error.code, json.load(error)

        self.assertEqual(post({"action": "measure_level", "reference_hz": REFERENCE_HZ, "reference_dbm": -30})[0], 200)
        self.assertEqual(post({"action": "measure_level", "reference_hz": 120e6, "reference_dbm": -30})[0], 409)
        self.assertEqual(post({"action": "select", "profile": "x"})[0], 400)
        with urllib.request.urlopen(url, timeout=10) as reply:
            document = json.load(reply)["calibration_profiles"]
        self.assertEqual((document["enabled"], list(document["draft"])), (False, ["level"]))


class WizardTest(unittest.TestCase):
    def test_every_language_has_every_text(self):
        first = wizard.texts("en")
        for language in wizard.LANGUAGES:
            words = wizard.texts(language)
            self.assertEqual(set(words), set(first), language)
            words["measured_level"].format(measured=1, offset=2)

    def test_questions_to_a_saved_profile(self):
        calibrator = calibration.Calibration()
        answers = iter(["x", str(REFERENCE_HZ), "-30", str(REFERENCE_HZ), "1", "roof", "dipole", "20", "s"])
        said: list[str] = []
        self.assertEqual(wizard.run(calibrator, CONFIG, lambda settings: BLOCK, "es", lambda _: next(answers), said.append), 0)
        self.assertEqual((calibrator.enabled, calibrator.active, calibrator.draft), (True, "roof", {}))
        self.assertTrue(any("No medido" in line for line in said))

    def test_skipping_both_steps_saves_nothing(self):
        calibrator = calibration.Calibration()
        self.assertEqual(wizard.run(calibrator, CONFIG, lambda settings: BLOCK, "en", lambda _: "", lambda _: None), 1)
        self.assertEqual(calibrator.profiles, {})

    def test_the_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            store = str(Path(folder) / "c.json")
            quiet = io.StringIO()
            with redirect_stdout(quiet), redirect_stderr(quiet):
                self.assertEqual(main(["--calibration", store, "calibration", "enable"]), 0)
                self.assertEqual(main(["--calibration", store, "calibration", "select", "none"]), 1)
            self.assertTrue(calibration.Calibration(store).enabled)


if __name__ == "__main__":
    unittest.main()
