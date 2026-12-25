# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/live.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Live demodulation: the samples of a receiver go, as they come, to `synwave-iq2eti`, and its ETI frames are read back.

The input is either SIMULATED (a test multiplex modulated once and repeated at the pace of a receiver) or the stream of an
RTL-SDR (`rtl_sdr ... -`, reception only, never tried with a real device). Nothing is transmitted and nothing runs unless
it is started.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Iterator, Sequence
from functools import lru_cache
from typing import BinaryIO

import numpy as np

from ..measure import MeasureError
from ..receiver import ReceiverConfig, capture_command
from . import eti, fic, modulator, pattern, tables

#: Bytes of a second of samples: two for each sample at 2.048 MS/s (cu8).
BYTES_PER_SECOND = 2 * tables.SAMPLE_RATE_HZ
CHUNK = 65536
#: CIFs of the simulated multiplex before it repeats (384 ms): whole transmission frames in every mode.
_LOOP_CIFS = 16
_SNR_DB = 30.0
_making = threading.Lock()


@lru_cache(maxsize=4)
def _simulated_bytes(mode: int) -> bytes:
    # One transmission frame at a time: the service has to stay small. The noise is at _SNR_DB within the multiplex.
    width = tables.MODES[1].carriers * 1000.0
    sigma = modulator.RMS * (10.0 ** (-_SNR_DB / 10.0) * tables.SAMPLE_RATE_HZ / width / 2.0) ** 0.5
    noise = np.random.default_rng(1)
    out = bytearray()
    for part in modulator.transmission_frames(eti.read_stream(pattern.eti_stream(_LOOP_CIFS, mode))):
        samples = np.asarray(part, np.complex128)
        flat = samples.view(np.float64) + noise.normal(0.0, sigma, 2 * len(samples))
        # cu8 as `iq.encode` writes it.
        out += np.clip(np.rint(flat * 128.0 + 127.4), 0, 255).astype(np.uint8).tobytes()
    return bytes(out)


class SimulatedInput:
    """The test multiplex in a loop. Frame counts repeat with it; no radio is opened."""

    origin = "synthetic"
    simulated = True

    def __init__(self, mode: int = 1, paced: bool = True) -> None:
        self.mode = mode
        self.paced = paced

    def chunks(self, stop: threading.Event) -> Iterator[bytes]:
        with _making:  # one at a time, however often it is switched on
            data = _simulated_bytes(self.mode)
        twice = data + data[:CHUNK]
        at, sent, start = 0, 0, time.monotonic()
        while not stop.is_set():
            yield twice[at:at + CHUNK]
            at = (at + CHUNK) % len(data)
            sent += CHUNK
            if self.paced:
                stop.wait(max(0.0, start + sent / BYTES_PER_SECOND - time.monotonic()))

    def close(self) -> None:
        pass


class ReceiverInput:
    """The samples of an RTL-SDR as they come, at 2.048 MS/s and at `frequency_hz` itself."""

    origin = "rtl-sdr"
    simulated = False

    def __init__(self, config: ReceiverConfig) -> None:
        command = capture_command(config, 0)
        at = command.index("-n")
        command[command.index("-f") + 1] = str(config.frequency_hz)
        command[command.index("-s") + 1] = str(tables.SAMPLE_RATE_HZ)
        self.command = command[:at] + command[at + 2:]  # no count: it goes on until it is closed
        self.process: subprocess.Popen | None = None

    def chunks(self, stop: threading.Event) -> Iterator[bytes]:
        try:
            self.process = subprocess.Popen(self.command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as error:
            raise MeasureError(f"{self.command[0]} did not start: {error}") from error
        try:
            while not stop.is_set():
                data = self.process.stdout.read(CHUNK)
                if not data:
                    if not stop.is_set():
                        raise MeasureError(f"{self.command[0]} stopped giving samples")
                    return
                yield data
        finally:
            self.close()
            self.process.stdout.close()

    def close(self) -> None:
        if self.process is not None:
            self.process.kill()
            self.process.wait()


class LiveDemodulator:
    """One run of the demodulator on a live input, in its own threads."""

    def __init__(self, source: SimulatedInput | ReceiverInput, command: Sequence[str], mode: int = 1,
                 output: BinaryIO | None = None, seconds: float | None = None) -> None:
        if mode not in tables.MODES:
            raise MeasureError("the transmission mode is 1, 2, 3 or 4")
        self.source = source
        self.mode = mode
        self.output = output
        #: Length of signal to take; None for until stopped.
        self.seconds = seconds
        # A report about every second of signal.
        every = max(1, round(tables.SAMPLE_RATE_HZ / tables.MODES[mode].frame))
        self.command = [*command, "-", "-", "--format", "cu8", "--mode", str(mode), "--report-every", str(every)]
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.process: subprocess.Popen | None = None
        self.threads: list[threading.Thread] = []
        self.multiplex = fic.Multiplex(mode)
        self.eti_frames = 0
        self.eti_errors = 0
        self.report: dict | None = None
        self.error: str | None = None

    def start(self) -> None:
        try:
            self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE)
        except OSError as error:
            self.error = f"{self.command[0]} did not start (build it and set iq2eti_command): {error}"
            return
        self.threads = [threading.Thread(target=target, daemon=True) for target in (self._feed, self._frames, self._reports)]
        for thread in self.threads:
            thread.start()

    def _feed(self) -> None:
        left = None if self.seconds is None else int(self.seconds * BYTES_PER_SECOND) & ~1
        chunks = self.source.chunks(self.stopping)
        try:
            for data in chunks:
                if left is not None:
                    data = data[:left]
                    left -= len(data)
                self.process.stdin.write(data)
                if left == 0:
                    break
        except MeasureError as error:
            self.error = str(error)
        except (OSError, ValueError):
            pass  # the demodulator has gone; its exit code says why
        finally:
            chunks.close()
            try:
                self.process.stdin.close()
            except (OSError, ValueError):
                pass

    def _frames(self) -> None:
        for data in iter(lambda: self.process.stdout.read(eti.FRAME_BYTES), b""):
            try:
                frame = eti.read_frame(data)
                if self.output is not None:
                    self.output.write(data)
            except eti.EtiError:
                with self.lock:
                    self.eti_errors += 1
                continue
            except OSError as error:
                self.error, self.output = f"the ETI cannot be written: {error.strerror}", None
                continue
            with self.lock:
                self.eti_frames += 1
                for at in range(0, len(frame.fic), fic.FIB_BYTES):
                    self.multiplex.feed(frame.fic[at:at + fic.FIB_BYTES])
        self.process.stdout.close()

    def _reports(self) -> None:
        for line in self.process.stderr:
            text = line.decode("utf-8", "replace").strip()
            try:
                value = json.loads(text)
            except ValueError:
                if text.startswith("IQ2ETI=ERROR"):
                    self.error = text
                continue
            if isinstance(value, dict):
                with self.lock:
                    self.report = value
        self.process.stderr.close()

    def wait(self) -> None:
        """Until the input has ended and every frame of it has been read."""
        for thread in self.threads:
            thread.join()
        if self.process is not None:
            self.process.wait()

    def stop(self) -> None:
        self.stopping.set()
        if self.process is None:
            return
        self.source.close()
        # The end of the input lets it finish; it is ended if it does not.
        try:
            self.process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        for thread in self.threads:
            thread.join(timeout=2.0)

    def status(self) -> dict:
        with self.lock:
            code = None if self.process is None else self.process.poll()
            if self.error or code not in (None, 0, 1):
                state = "error"
            elif self.stopping.is_set() or code is not None:
                state = "ended"
            else:
                state = "running" if self.eti_frames else "starting"
            return {
                "state": state,
                "error": self.error,
                "mode": self.mode,
                "origin": self.source.origin,
                "simulated": self.source.simulated,
                "eti_frames": self.eti_frames,
                "eti_errors": self.eti_errors,
                "report": None if self.report is None else dict(self.report),
                "multiplex": self.multiplex.document() if self.eti_frames else None,
            }
