# =============================================================================
# SYNWAVE - tests/test_wide_and_quality.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Audio distortion, FM emission mask, markers, sweep, history and the optional receivers, all on synthetic signals."""
import cmath
import json
import math
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import bands, iq, logbook, receiver, sources, survey  # noqa: E402
from synwave_analyzer.__main__ import synthetic_tuner  # noqa: E402
from synwave_analyzer.config import ConfigError  # noqa: E402
from synwave_analyzer.fm import demodulate, synthesize_fm  # noqa: E402
from synwave_analyzer.measure import MeasureError  # noqa: E402
from synwave_analyzer.quality import audio_report, fm_mask_report  # noqa: E402
from synwave_analyzer.scene import synthetic_block  # noqa: E402
from synwave_analyzer.service import API, Analyzer, NotTunable, make_server, retuned, spans_of  # noqa: E402

CONFIG = receiver.load(block_seconds=0.2, averages=8, waterfall_rows=3, listen_port=0)
RATE = 256_000.0
MASK_RATE = 2_048_000.0


def composite(harmonic_hz=0.0, pilot_hz=6750.0, tone_hz=1000.0, deviation=30_000.0):
    count = 80_000
    t = np.arange(count) / RATE
    extra = (harmonic_hz * np.sin(2 * math.pi * 3 * tone_hz * t)).tolist()
    carrier = synthesize_fm(RATE, count, mono_hz=deviation, mono_tone_hz=tone_hz, pilot_hz=pilot_hz, extra=extra)
    return demodulate(carrier, RATE)


class AudioTest(unittest.TestCase):
    def test_a_third_harmonic_of_one_percent_reads_one_percent_without_deemphasis(self):
        report = audio_report(composite(300.0), RATE, 0.0)
        self.assertEqual(report["status"], "ok")
        self.assertAlmostEqual(report["thd_percent"], 1.0, delta=0.05)
        self.assertAlmostEqual(report["tone_hz"], 1000.0, delta=3.0)
        self.assertAlmostEqual(report["tone_deviation_hz"], 30_000, delta=600)

    def test_deemphasis_weighs_the_harmonic_as_a_receiver_would(self):
        # 50 us: gain 0.954 at 1 kHz and 0.728 at 3 kHz.
        self.assertAlmostEqual(audio_report(composite(300.0), RATE, 50.0)["thd_percent"], 0.763, delta=0.05)

    def test_a_clean_tone_has_hardly_any_distortion(self):
        self.assertLess(audio_report(composite(), RATE, 50.0)["thd_percent"], 0.05)

    def test_programme_silence_and_short_blocks_give_no_figure(self):
        noise = np.random.default_rng(1).normal(0.0, 10_000.0, 80_000).tolist()
        self.assertEqual(audio_report(noise, RATE, 50.0), {"status": "no_tone"})
        self.assertEqual(audio_report(composite(deviation=100.0), RATE, 50.0), {"status": "no_tone"})
        self.assertEqual(audio_report([0.0] * 2000, RATE, 50.0), {"status": "block_too_short"})


def fm_block(spur_offset_hz=None, spur_db=-20.0, noise=1e-5, offset_hz=0.0):
    count = 1 << 18
    carrier = np.asarray(synthesize_fm(MASK_RATE, count, mono_hz=40_000.0, pilot_hz=6750.0))
    t = np.arange(count) / MASK_RATE
    out = carrier * np.exp(2j * math.pi * offset_hz * t)
    if spur_offset_hz is not None:
        out = out + 10 ** (spur_db / 20) * np.exp(2j * math.pi * (offset_hz + spur_offset_hz) * t)
    rng = np.random.default_rng(2)
    out = out + rng.normal(0, noise, count) + 1j * rng.normal(0, noise, count)
    return (0.5 * out).tolist()


class MaskTest(unittest.TestCase):
    def test_a_clean_carrier_passes_the_zones_above_the_noise(self):
        report = fm_mask_report(fm_block(noise=1e-5), MASK_RATE, 0.0)
        self.assertEqual((report["status"], report["passed"]), ("ok", True))
        self.assertEqual([z["passed"] for z in report["zones"]][:2], [True, True])

    def test_a_spur_fails_its_zone(self):
        for offset, zone in ((180_000.0, 0), (400_000.0, 1), (-400_000.0, 1)):
            report = fm_mask_report(fm_block(offset, -20.0), MASK_RATE, 0.0)
            self.assertEqual((report["passed"], report["zones"][zone]["passed"]), (False, False), offset)
            self.assertAlmostEqual(report["zones"][zone]["worst_offset_hz"], offset, delta=2000)
            self.assertLess(report["worst_margin_db"], 0.0)

    def test_the_offset_of_the_tuner_is_followed(self):
        report = fm_mask_report(fm_block(400_000.0, -20.0, offset_hz=-250_000.0), MASK_RATE, -250_000.0)
        self.assertEqual(report["zones"][1]["passed"], False)

    def test_what_the_receiver_cannot_see_is_never_passed(self):
        report = fm_mask_report(fm_block(noise=0.05), MASK_RATE, 0.0)
        beyond = report["zones"][2]
        self.assertEqual((beyond["passed"], beyond["reason"]), (None, "below_receiver_noise"))
        noisy = fm_mask_report(fm_block(noise=0.5), MASK_RATE, 0.0)
        self.assertIsNot(noisy["passed"], True)

    def test_short_and_narrow_recordings(self):
        self.assertEqual(fm_mask_report(fm_block()[:1000], MASK_RATE, 0.0), {"status": "block_too_short"})
        self.assertEqual(fm_mask_report(fm_block()[:40_000], 240_000.0, 0.0), {"status": "recording_too_narrow"})


class SurveyTest(unittest.TestCase):
    def test_band_names(self):
        self.assertEqual((bands.name_of(98e6), bands.name_of(121.5e6), bands.name_of(227e6), bands.name_of(60e6)),
                         ("fm_broadcast", "air_band", "dab_band_iii", None))
        self.assertEqual(bands.within(107e6, 109e6), [{"name": "fm_broadcast", "start_hz": 107_000_000, "stop_hz": 108_000_000},
                                                     {"name": "air_band", "start_hz": 108_000_000, "stop_hz": 109_000_000}])

    def test_markers(self):
        power = [1e-6] * 100
        power[20], power[60] = 1e-1, 1e-3
        out = survey.marker_levels([1020.0, 1060.0, 5000.0], 1000.0, 1.0, power)
        self.assertEqual([(m["level_dbfs"], m["delta_db"]) for m in out], [(-10.0, 0.0), (-30.0, -20.0), (None, None)])

    def test_the_tracker_keeps_since_when_a_signal_is_there(self):
        tracker = survey.SignalTracker()
        signal = {"frequency_hz": 98_000_000, "width_hz": 150_000}
        tracker.update([signal], 10.0)
        again = tracker.update([{**signal, "frequency_hz": 98_030_000}], 20.0)
        self.assertEqual((again[0]["first_seen"], again[0]["blocks_seen"]), (10.0, 2))
        for _ in range(survey.SignalTracker.FORGET_AFTER):
            tracker.update([], 30.0)
        self.assertEqual(tracker.update([signal], 40.0)[0]["first_seen"], 40.0)

    def test_history_is_written_read_and_expired(self):
        levels = [-90.0] * 1024
        levels[700:720] = [-20.0] * 20
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / "spectrum-20000101.jsonl"
            old.write_text("{}\n", encoding="utf-8")
            other = Path(folder) / "notes.txt"
            other.write_text("mine", encoding="utf-8")
            history = survey.SpectrumHistory(folder, interval_s=60, keep_days=2)
            for when in (1_800_000_000, 1_800_000_010, 1_800_000_100):
                history.add(when, 98_000_000.0, -512_000.0, 1000.0, levels, True, "synthetic")
            history.flush()
            self.assertFalse(old.exists())
            self.assertTrue(other.exists())
            line = json.loads(next(Path(folder).glob("spectrum-*.jsonl")).read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual((line["blocks"], line["simulated"], len(line["max_dbfs"])), (2, True, 512))
            with next(Path(folder).glob("spectrum-*.jsonl")).open("a", encoding="utf-8") as handle:
                handle.write('{"cut')
            found = survey.occupancy(folder)
            self.assertEqual((found["intervals"], found["unreadable_lines"], found["origins"]), (2, 1, ["synthetic"]))
            self.assertEqual([(s["intervals"], s["occupancy"], s["band"]) for s in found["signals"]], [(2, 1.0, "fm_broadcast")])

    def test_an_older_log_keeps_its_columns(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "log.csv"
            path.write_text("time_utc,error\n", encoding="utf-8")
            logbook.append(path, 0.0, None, "no receiver")
            self.assertEqual(path.read_text(encoding="utf-8").splitlines()[1], "1970-01-01T00:00:00Z,no receiver")


def analyzer():
    tuner = synthetic_tuner(CONFIG.frequency_hz)

    def sweeper(settings, center):
        return synthetic_block(replace(settings, frequency_hz=CONFIG.frequency_hz), center_hz=center)

    return Analyzer(CONFIG, tuner(CONFIG), tuner=tuner, sweeper=sweeper)


class ServiceTest(unittest.TestCase):
    def test_a_block_carries_markers_bands_distortion_and_mask(self):
        one = analyzer()
        one.markers = [float(CONFIG.frequency_hz), 98_900_000.0]
        self.assertTrue(one.step())
        summary, spectrum, fm = one.answer(API), one.answer(API + "/spectrum"), one.answer(API + "/fm")["fm"]
        self.assertTrue(summary["simulated"])
        self.assertIsNotNone(summary["markers"][0]["level_dbfs"])
        self.assertGreater(summary["markers"][0]["level_dbfs"], summary["markers"][1]["level_dbfs"] or -200.0)
        self.assertIn("adjacent_upper_db", summary["channel"])
        self.assertEqual(summary["signals"][0]["blocks_seen"], 1)
        self.assertEqual(spectrum["spectrum"]["bands"][0]["name"], "fm_broadcast")
        self.assertIn(fm["audio"]["status"], ("ok", "no_tone"))
        self.assertEqual(fm["mask"]["mask"], "fcc_73_317")

    def test_a_sweep_is_asked_run_and_read(self):
        one = analyzer()
        self.assertEqual(one.answer(API + "/sweep")["sweep"], {"status": "idle"})
        self.assertEqual(one.request_sweep({"start_hz": 97e6, "stop_hz": 99e6})["status"], "pending")
        with self.assertRaises(NotTunable):
            one.request_sweep({"start_hz": 97e6, "stop_hz": 99e6})
        one.step()
        done = one.answer(API + "/sweep")["sweep"]
        self.assertEqual((done["status"], done["simulated"], done["first_hz"]), ("done", True, 97e6))
        self.assertAlmostEqual(done["first_hz"] + len(done["levels"]) * done["bin_hz"], 99e6, delta=2 * done["bin_hz"])
        self.assertTrue(any(abs(s["frequency_hz"] - CONFIG.frequency_hz) < 100_000 for s in done["signals"]))

    def test_refused_sweeps_and_markers(self):
        one = analyzer()
        for body in (None, {}, {"start_hz": 1, "stop_hz": 2}, {"start_hz": 99e6, "stop_hz": 98e6}, {"start_hz": "a", "stop_hz": 2},
                     {"start_hz": 24e6, "stop_hz": 1700e6}):
            with self.assertRaises(ConfigError, msg=body):
                one.request_sweep(body)
        for body in ({}, {"markers_hz": 1}, {"markers_hz": [1.0]}, {"markers_hz": [98e6] * 9}, {"markers_hz": [True]}):
            with self.assertRaises(ConfigError, msg=body):
                one.set_markers(body)
        with self.assertRaises(NotTunable):
            Analyzer(CONFIG, lambda: None).request_sweep({"start_hz": 97e6, "stop_hz": 99e6})

    def test_over_http(self):
        one = analyzer()
        server = make_server(one)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}{API}"

        def post(path, body):
            request = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=10) as answer:
                return json.loads(answer.read())

        try:
            self.assertEqual(post("/markers", {"markers_hz": [98e6]}), {"markers_hz": [98e6]})
            self.assertEqual(post("/sweep", {"start_hz": 97e6, "stop_hz": 99e6})["sweep"]["status"], "pending")
            with self.assertRaises(urllib.error.HTTPError) as failed:
                post("/sweep", {"start_hz": 97e6, "stop_hz": 99e6})
            self.assertEqual(failed.exception.code, 409)
            failed.exception.close()
            with self.assertRaises(urllib.error.HTTPError) as failed:
                post("/transmit", {})
            self.assertEqual(failed.exception.code, 404)
            failed.exception.close()
        finally:
            server.shutdown()
            server.server_close()


FAKE = """import sys
args = sys.argv[1:]
assert "-t" not in args or "airspy" in sys.argv[0]
path = args[args.index("-r") + 1]
count = int(args[args.index("-n") + 1])
open(path, "wb").write(bytes([1, 255]) * (count * int(sys.argv[0].endswith("airspy.py") + 1)))
"""


class FakeSoapy:
    SOAPY_SDR_RX, SOAPY_SDR_CF32 = 1, "CF32"

    def __init__(self, ret=None):
        self.calls, self.ret = [], ret

    def Device(self, args):  # noqa: N802 - name of the module
        self.calls.append(("open", args))
        outer = self

        class Result:
            def __init__(self, ret):
                self.ret = ret

        class Device:
            def __getattr__(self, name):
                return lambda *a, **k: outer.calls.append((name, a)) or "stream"

            def readStream(self, stream, buffers, count, timeoutUs):  # noqa: N802, N803
                if outer.ret is not None:
                    return Result(outer.ret)
                size = min(count, 1000)
                buffers[0][:size] = [0.25 * cmath.exp(0.1j * i) for i in range(size)]
                return Result(size)

        return Device()


class SourceTest(unittest.TestCase):
    def test_the_programs_are_only_ever_asked_to_receive(self):
        hack = replace(CONFIG, device="hackrf", sample_rate_hz=2_048_000)
        command = sources.hackrf_command(hack, 10, "x")
        self.assertNotIn("-t", command)
        self.assertEqual((command[command.index("-a") + 1], command[command.index("-p") + 1]), ("0", "0"))
        air = sources.airspy_command(replace(CONFIG, device="airspy", sample_rate_hz=2_500_000), 10, "x")
        self.assertEqual(air[air.index("-t") + 1], "2")

    def test_hackrf_and_airspy_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, device, rate in (("hackrf", "hackrf", 2_048_000), ("airspy", "airspy", 2_500_000)):
                script = Path(folder) / f"{name}.py"
                script.write_text(FAKE, encoding="utf-8")
                settings = replace(CONFIG, device=device, sample_rate_hz=rate, hackrf_command=[sys.executable, str(script)],
                                   airspy_command=[sys.executable, str(script)])
                block = sources.capture(settings, 500)
                self.assertEqual((block.origin, len(block.samples), block.simulated), (device, 500, False))
            with self.assertRaises(MeasureError):
                sources.capture(replace(CONFIG, device="hackrf", sample_rate_hz=2_048_000, hackrf_command=["no-such-program"]), 10)

    def test_soapy(self):
        fake = FakeSoapy()
        block = sources.soapy_capture(replace(CONFIG, device="soapysdr", soapy_args="driver=x"), 2500, fake)
        self.assertEqual((block.origin, len(block.samples)), ("soapysdr", 2500))
        self.assertEqual(fake.calls[0], ("open", "driver=x"))
        self.assertTrue(all(args[0] == fake.SOAPY_SDR_RX for name, args in fake.calls if name.startswith("set") and name != "setupStream"))
        with self.assertRaises(MeasureError):
            sources.soapy_capture(CONFIG, 100, FakeSoapy(ret=-4))

    def test_rates_follow_the_receiver(self):
        with self.assertRaises(ConfigError):
            replace(CONFIG, device="airspy")
        with self.assertRaises(ConfigError):
            replace(CONFIG, device="other")
        hack = replace(CONFIG, device="hackrf", sample_rate_hz=2_048_000)
        self.assertEqual(spans_of(hack)[-1], 8_000_000)
        self.assertEqual(retuned(hack, {"sample_rate_hz": 8_000_000}).sample_rate_hz, 8_000_000)
        with self.assertRaises(ConfigError):
            retuned(hack, {"sample_rate_hz": 1_024_000})

    def test_the_settings_of_an_older_file_still_load(self):
        raw = json.loads(receiver.DEFAULT_PATH.read_text(encoding="utf-8"))
        for key in ("device", "hackrf_command", "airspy_command", "hackrf_lna_db", "soapy_args", "markers_hz", "audio_deemphasis_us"):
            raw.pop(key)
        self.assertEqual(receiver.parse(raw).device, "rtl-sdr")
        self.assertIn("hackrf", iq.ORIGINS)


if __name__ == "__main__":
    unittest.main()
