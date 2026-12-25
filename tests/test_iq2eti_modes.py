# =============================================================================
# SYNWAVE - tests/test_iq2eti_modes.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Transmission modes II, III and IV and the live input, on SYNTHETIC signals only.

The parts that run `synwave-iq2eti` need the CMake build; without it they are skipped, except under CI.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tests" / "chain"))

import compare_eti  # noqa: E402
from synwave_analyzer import __main__ as cli  # noqa: E402
from synwave_analyzer import iq, receiver  # noqa: E402
from synwave_analyzer.dab import eti, modulator, pattern, tables  # noqa: E402
from synwave_analyzer.dab.live import LiveDemodulator, ReceiverInput, SimulatedInput  # noqa: E402
from synwave_analyzer.measure import MeasureError  # noqa: E402
from synwave_analyzer.scene import Scene  # noqa: E402
from synwave_analyzer.service import Analyzer, NotTunable, make_server  # noqa: E402
from test_iq2eti import program  # noqa: E402

RATE = tables.SAMPLE_RATE_HZ


def built() -> Path:
    found = program()
    if found is None:
        if os.environ.get("CI"):
            raise AssertionError("synwave-iq2eti has not been built")
        raise unittest.SkipTest("synwave-iq2eti has not been built")
    return found


def frames_of(data: bytes) -> list:
    return [compare_eti.parse(data[at:at + eti.FRAME_BYTES]) for at in range(0, len(data), eti.FRAME_BYTES)]


class SynthesiserModesTest(unittest.TestCase):
    def test_tables_of_every_mode(self):
        for number, mode in tables.MODES.items():
            self.assertEqual(mode.frame, 49152 * mode.cifs)  # 96, 24, 24 and 48 ms
            self.assertEqual((mode.symbols - 1) * 2 * mode.carriers,
                             mode.cifs * (mode.fic_codeword_bits + tables.CIF_BITS))
            carriers = [k for k, _ in tables.phase_reference(number)]
            self.assertEqual(carriers, [k for k in range(-mode.carriers // 2, mode.carriers // 2 + 1) if k])
            self.assertEqual(sorted(tables.frequency_interleaver(number)), carriers)

    def test_eti_says_its_mode_and_the_fic_of_mode_three_has_four_fibs(self):
        for mode in (1, 2, 3, 4):
            frame = eti.read_frame(pattern.eti_frame(5, mode))
            self.assertEqual((frame.mode, len(frame.fic)), (mode, 128 if mode == 3 else 96))

    def test_a_frame_of_each_mode_has_its_length(self):
        for mode in (2, 3, 4):
            shape = tables.MODES[mode]
            samples = modulator.modulate(eti.read_stream(pattern.eti_stream(shape.cifs, mode)))
            self.assertEqual(len(samples), shape.frame)

    def test_what_is_refused(self):
        frames = eti.read_stream(pattern.eti_stream(4, 2))
        with self.assertRaises(MeasureError):
            modulator.modulate(frames, transmitters=[(1, 1, 0.0, 0.0)])
        with self.assertRaises(MeasureError):
            modulator.modulate(frames + eti.read_stream(pattern.eti_stream(4, 3)))

    def test_dab_synth_takes_a_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "three.cu8"
            self.assertEqual(cli.main(["dab-synth", str(out), "--mode", "3", "--frames", "2"]), 0)
            self.assertEqual(out.stat().st_size, 2 * 2 * tables.MODES[3].frame)


class DemodulatorModesTest(unittest.TestCase):
    def decode(self, samples, mode, extra=()):
        with tempfile.TemporaryDirectory() as folder:
            source, out = Path(folder) / "in.cu8", Path(folder) / "out.eti"
            source.write_bytes(iq.encode(samples, "cu8"))
            done = subprocess.run([str(built()), str(source), str(out), "--mode", str(mode), *extra], capture_output=True,
                                  text=True, timeout=600, check=False)
            return done, out.read_bytes() if out.is_file() else b""

    def check_mode(self, mode, offset_hz):
        original = pattern.eti_stream(32, mode)
        clean = modulator.modulate(eti.read_stream(original))
        impaired = modulator.impair(clean, RATE, snr_db=15.0, offset_hz=offset_hz, delay=700, seed=mode)
        for samples in (clean, impaired):
            done, decoded = self.decode(samples, mode)
            self.assertEqual(done.returncode, 0, done.stderr)
            totals = compare_eti.compare(frames_of(original), frames_of(decoded))
            self.assertGreaterEqual(totals["decoded_frames"], 13, totals)
            self.assertEqual(totals["identical"], totals["decoded_frames"], (totals, done.stderr))
            self.assertEqual(json.loads(done.stderr)["fib_crc_errors"], 0)
        self.assertAlmostEqual(json.loads(done.stderr)["frequency_offset_hz"], offset_hz, delta=50.0)
        return clean

    def test_mode_two(self):
        self.check_mode(2, -37_300.0)

    def test_mode_three(self):
        clean = self.check_mode(3, 52_700.0)
        # A demodulator set to another mode gets nothing out of it.
        done, decoded = self.decode(clean, 1)
        self.assertEqual((done.returncode, decoded), (1, b""), done.stderr)

    def test_mode_four(self):
        self.check_mode(4, -81_100.0)

    def test_a_mode_that_does_not_exist_is_refused(self):
        done = subprocess.run([str(built()), "-", "-", "--format", "cu8", "--mode", "5"], capture_output=True, timeout=60,
                              check=False, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 2)


class LiveTest(unittest.TestCase):
    def run_live(self, source, mode, seconds):
        out = io.BytesIO()
        live = LiveDemodulator(source, [str(built())], mode, output=out, seconds=seconds)
        live.start()
        live.wait()
        live.stop()
        return live.status(), out.getvalue()

    def test_a_simulated_input_in_every_mode_is_marked_as_simulated(self):
        for mode in (1, 2, 3, 4):
            with self.subTest(mode=mode):
                status, data = self.run_live(SimulatedInput(mode, paced=False), mode, 1.0)
                self.assertEqual((status["state"], status["simulated"], status["origin"]), ("ended", True, "synthetic"))
                self.assertGreater(status["eti_frames"], 15, status)
                self.assertEqual((status["eti_errors"], status["report"]["fib_crc_errors"]), (0, 0), status)
                self.assertEqual(len(data), status["eti_frames"] * eti.FRAME_BYTES)
                self.assertEqual(status["multiplex"]["ensemble"]["label"], pattern.ENSEMBLE_LABEL)
                self.assertEqual(status["multiplex"]["ensemble"]["mode"], mode)

    def test_the_input_of_a_receiver_through_a_stand_in_program(self):
        with tempfile.TemporaryDirectory() as folder:
            stand_in = Path(folder) / "rtl_sdr_stand_in.py"
            recording = Path(folder) / "air.cu8"
            recording.write_bytes(iq.encode(modulator.modulate(eti.read_stream(pattern.eti_stream(32))), "cu8"))
            stand_in.write_text("import sys\n"
                                "assert '-n' not in sys.argv and sys.argv[-1] == '-'\n"
                                "assert sys.argv[sys.argv.index('-f') + 1] == '227360000'\n"
                                f"sys.stdout.buffer.write(open({str(recording)!r}, 'rb').read())\n", encoding="utf-8")
            config = receiver.load(rtl_sdr_command=[sys.executable, str(stand_in)], frequency_hz=227_360_000)
            status, data = self.run_live(ReceiverInput(config), 1, 0.7)
        self.assertEqual((status["simulated"], status["origin"]), (False, "rtl-sdr"))
        self.assertGreater(len(data), 0, status)

    def test_a_missing_program_and_a_mode_that_does_not_exist(self):
        live = LiveDemodulator(SimulatedInput(), ["no-such-synwave-iq2eti"], 1)
        live.start()
        self.assertEqual(live.status()["state"], "error")
        live.stop()
        with self.assertRaises(MeasureError):
            LiveDemodulator(SimulatedInput(), ["x"], 5)

    def test_dab_live_writes_the_eti(self):
        program_path = str(built())
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "live.eti"
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                code = cli.main(["dab-live", str(out), "--synthetic", "--mode", "2", "--seconds", "0.6", "--iq2eti", program_path])
            self.assertEqual(code, 0, said.getvalue())
            self.assertTrue(json.loads(said.getvalue())["simulated"])
            self.assertGreater(out.stat().st_size, 0)


class ServiceTest(unittest.TestCase):
    def analyzer(self, **settings):
        config = receiver.load(frequency_hz=227_360_000, sample_rate_hz=2_048_000, tune_offset_hz=0,
                               channel_width_hz=1_536_000.0, **settings)
        scene = Scene(config.frequency_hz)

        def maker(mode):
            return LiveDemodulator(SimulatedInput(mode), config.iq2eti_command, mode)

        made = Analyzer(config, lambda: scene.block(config), scene=scene, live=maker)
        self.addCleanup(made.stop_live)
        return made

    def test_it_is_off_as_it_comes(self):
        self.assertFalse(receiver.load().iq2eti)
        self.assertEqual(self.analyzer().live_document(), {"available": True, "enabled": False, "mode": 1})

    def test_switched_on_and_off_over_http(self):
        analyzer = self.analyzer(iq2eti_command=[str(built())], listen_port=0)
        server = make_server(analyzer)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}/api/v1/analyzer/iq2eti"

        def ask(body=None):
            data = None if body is None else json.dumps(body).encode()
            request = urllib.request.Request(url, data, {"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=30) as answer:
                return json.load(answer)["iq2eti"]

        self.assertFalse(ask()["enabled"])
        self.assertTrue(ask({"enabled": True, "mode": 3})["enabled"])
        waited = threading.Event()
        for _ in range(600):
            status = ask()
            if status["eti_frames"] > 5 or status["state"] == "error":
                break
            waited.wait(0.1)
        self.assertEqual((status["state"], status["mode"], status["simulated"]), ("running", 3, True), status)
        self.assertEqual(ask({"enabled": False}), {"available": True, "enabled": False, "mode": 3})
        with self.assertRaises(urllib.error.HTTPError) as refused:
            ask({"enabled": "yes"})
        self.assertEqual(refused.exception.code, 400)

    def test_what_is_refused(self):
        analyzer = self.analyzer()
        for body in ({}, {"enabled": 1}, {"enabled": True, "mode": 7}, {"enabled": True, "mode": True}, {"enabled": True, "x": 1}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                analyzer.set_live(body)
        without = Analyzer(receiver.load(), lambda: None)
        self.assertFalse(without.live_document()["available"])
        with self.assertRaises(NotTunable):
            without.set_live({"enabled": True})

    @unittest.skipUnless(sys.platform.startswith("linux"), "the peak memory of processes is read on Linux")
    def test_the_service_stays_under_384_mb_with_the_live_input_on(self):
        script = (
            "import sys, threading\n"
            f"sys.path.insert(0, {str(ROOT / 'python')!r}); sys.path.insert(0, {str(ROOT / 'tests')!r})\n"
            "from test_iq2eti_modes import ServiceTest, built\n"
            "def peak(pid):\n"
            "    return next(int(l.split()[1]) for l in open(f'/proc/{pid}/status') if l.startswith('VmHWM'))\n"
            "case = ServiceTest()\n"
            "analyzer = case.analyzer(iq2eti_command=[str(built())])\n"
            "analyzer.set_live({'enabled': True})\n"
            "for _ in range(600):\n"
            "    if analyzer.live_document().get('eti_frames', 0) > 40: break\n"
            "    threading.Event().wait(0.1)\n"
            "assert analyzer.step(), analyzer.error\n"
            "kib = peak('self') + peak(analyzer.live.process.pid)\n"
            "analyzer.stop_live()\n"
            "print(kib)\n")
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=600, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertLess(int(done.stdout.split()[-1]), 384 * 1024)


if __name__ == "__main__":
    unittest.main()
