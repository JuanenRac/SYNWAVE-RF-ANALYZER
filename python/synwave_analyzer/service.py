# =============================================================================
# SYNWAVE - python/synwave_analyzer/service.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Acquire blocks, keep the last results and answer them over HTTP. Reception only.

A client can switch parts of the report (and, on the synthetic signal only, put simulated faults in it) with
`POST .../options`, change where the receiver listens (frequency, width, gain) with `POST .../tuning`, set the markers with
`POST .../markers` and ask for a sweep of a wide band with `POST .../sweep`; all of it is reception, nothing here can transmit.
`.../calibration` is the assistant of the calibration and its switch: with a profile that holds, the answers carry dBm beside
dBFS (see calibration.py and docs/CALIBRATION.md).
`POST .../iq2eti` switches a live demodulation to ETI on and off (on the simulated input only; off at the start unless the
settings say otherwise) and `GET .../iq2eti` says how it goes.

Clients (SYNWAVE-SERVER is the intended one) get JSON. A value that was not measured is null, never zero; when a capture
fails the last results stay, marked stale, with their age.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

from . import __version__, bands, calibration, logbook
from . import sweep as sweeping
from .config import ConfigError
from .dab.live import LiveDemodulator
from .dab.receiver import FEATURES as DAB_FEATURES
from .dab.receiver import analyse as dab_report
from .fm import MpxPowerWindow
from .fm_report import BAND_HZ, fm_report
from .iq import IqBlock
from .measure import MeasureError
from .rds import RdsData
from .receiver import ReceiverConfig
from .scene import FAULTS, Scene
from .signals import detect
from .spectrum import channel, db, power_spectrum
from .survey import MAX_MARKERS, SignalTracker, SpectrumHistory, marker_levels, reduced

API = "/api/v1/analyzer"
LEVEL_UNIT = "dBFS"
#: Band III, where the DAB measurements are made.
DAB_BAND_HZ = (174_000_000.0, 240_000_000.0)
Source = Callable[[], IqBlock]
#: Gives the source of blocks of some settings; None where the receiver cannot be tuned (a recording).
Tuner = Callable[[ReceiverConfig], Source]
#: Gives a live demodulation (not yet started) of a transmission mode; None where there is no simulated input.
LiveMaker = Callable[[int], LiveDemodulator]
#: The widths (sample rates of the receiver) a client may ask for.
TUNING_SPANS_HZ = (1_024_000, 1_536_000, 2_048_000, 2_400_000)
#: Parts of a report that a client may switch on and off.
FEATURES = (*DAB_FEATURES, "fm_figures", "fm_mask")
#: The same for the other receivers.
DEVICE_SPANS_HZ = {
    "hackrf": (2_048_000, 2_400_000, 4_096_000, 8_000_000),
    "airspy": (2_500_000, 3_000_000, 6_000_000),
}
#: A sweep asked over HTTP stops the live blocks while it runs, so it is limited.
SWEEP_TUNINGS_MAX = 400
SWEEP_SECONDS = 0.1
SWEEP_LEVELS_MAX = 4096
SweepCapture = Callable[[ReceiverConfig, float], IqBlock]
TUNING_KEYS = ("frequency_hz", "sample_rate_hz", "gain_db")
TUNING_BODY_MAX = 1024
DAB_CHANNEL_HZ = 1_536_000
FM_CHANNEL_HZ = 200_000
FM_TUNE_OFFSET_HZ = 250_000


class NotTunable(RuntimeError):
    """This analyzer plays something that cannot be tuned."""


def in_dab_band(frequency_hz: float) -> bool:
    return DAB_BAND_HZ[0] <= frequency_hz <= DAB_BAND_HZ[1]


def spans_of(config: ReceiverConfig) -> tuple[int, ...]:
    return DEVICE_SPANS_HZ.get(config.device, TUNING_SPANS_HZ)


def retuned(config: ReceiverConfig, changes: object) -> ReceiverConfig:
    """`config` with the frequency, width or gain of `changes`; the channel and the tuner offset follow the band."""
    if not isinstance(changes, dict) or not changes or set(changes) - set(TUNING_KEYS):
        raise ConfigError(f"one or more of {', '.join(TUNING_KEYS)} and nothing else")
    values: dict = {}
    for name, value in changes.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ConfigError(f"{name} has to be a finite number")
        if name != "gain_db" and int(value) != value:
            raise ConfigError(f"{name} has to be a whole number")
        values[name] = float(value) if name == "gain_db" else int(value)
    rate = values.get("sample_rate_hz", config.sample_rate_hz)
    spans = spans_of(config)
    if "sample_rate_hz" in values and rate not in spans:
        raise ConfigError(f"sample_rate_hz has to be one of {', '.join(map(str, spans))}")
    dab = in_dab_band(values.get("frequency_hz", config.frequency_hz))
    width, offset = config.channel_width_hz, config.tune_offset_hz
    if dab != in_dab_band(config.frequency_hz):
        # DAB needs 2.048 MS/s; back in FM the narrower width is enough.
        usual = 2_048_000 if dab else 1_024_000
        if "sample_rate_hz" not in values and usual in spans:
            rate = values["sample_rate_hz"] = usual
        width = float(DAB_CHANNEL_HZ if dab else FM_CHANNEL_HZ)
        offset = 0 if dab else FM_TUNE_OFFSET_HZ
    width = min(width, float(rate))
    room = int((rate - width) // 2)
    offset = max(-room, min(room, offset))
    return replace(config, **values, channel_width_hz=width, tune_offset_hz=offset)


class Analyzer:
    """The results of the latest block of a source."""

    def __init__(self, config: ReceiverConfig, source: Source, clock: Callable[[], float] = time.time,
                 tuner: Tuner | None = None, sweeper: SweepCapture | None = None, scene: Scene | None = None,
                 live: LiveMaker | None = None, calibrator: calibration.Calibration | None = None,
                 recording: bool = False) -> None:
        self.config = config
        #: Off and in memory unless a file is given.
        self.calibrator = calibrator or calibration.Calibration(None, config.calibration)
        #: A file is being played, whose gain is not known: nothing of it is calibrated.
        self.recording = recording
        #: The block measured last and the settings it was taken with, for the assistant.
        self.taken: tuple[IqBlock, ReceiverConfig] | None = None
        self.live_maker = live
        self.live: LiveDemodulator | None = None
        self.live_mode = config.iq2eti_mode
        #: One switch at a time.
        self.live_lock = threading.Lock()
        #: The synthetic signal, when that is what is measured: the only one that takes simulated faults.
        self.scene = scene
        self.features = {name: getattr(config, name) for name in FEATURES}
        self.source = source
        self.tuner = tuner
        #: Settings asked for and not yet taken by the acquisition thread.
        self.pending: ReceiverConfig | None = None
        #: Set to start the next block without waiting out the interval.
        self.wake = threading.Event()
        self.clock = clock
        self.lock = threading.Lock()
        #: RDS read so far, kept between blocks. Only the acquisition thread touches it.
        self.station = RdsData()
        #: MPX power of the blocks of this station. Only the acquisition thread touches it.
        self.mpx_power = MpxPowerWindow()
        self.sequence = 0
        self.latest: dict | None = None
        self.rows: deque[dict] = deque(maxlen=config.waterfall_rows)
        self.error: str | None = None
        self.taken_at = 0.0
        #: Seconds the last block took to capture and measure.
        self.duration = 0.0
        #: Strongest and mean power of each bin since the tuning last changed, and how many blocks they hold.
        self.peak_power: np.ndarray | None = None
        self.sum_power: np.ndarray | None = None
        self.trace_blocks = 0
        self.trace_key: tuple = ()
        #: Power of each bin of the block processed last. Only the acquisition thread touches it.
        self.last_power: list[float] = []
        #: CSV file that gets one line for each block; None for none.
        self.log: Path | str | None = None
        #: Spectrum history over long periods; None for none.
        self.history: SpectrumHistory | None = None
        self.tracker = SignalTracker()
        self.markers: list[float] = list(config.markers_hz)
        #: Takes one block at a frequency, for the sweep; None where there is nothing to tune.
        self.sweeper = sweeper
        self.sweep_wanted: tuple[float, float] | None = None
        self.sweep_answer: dict = {"status": "idle"}

    def process(self, block: IqBlock) -> dict:
        config = self.config
        spectrum = power_spectrum(block.samples, block.sample_rate_hz, config.fft_size, config.averages)
        center = block.center_hz
        # Without a known centre frequency the channel is the one at the middle of the recording.
        offset = 0.0 if center is None else config.frequency_hz - center
        if abs(offset) >= block.sample_rate_hz / 2.0:
            raise MeasureError("the frequency to look at is outside the recording")
        if not BAND_HZ[0] <= config.frequency_hz <= BAND_HZ[1]:
            fm = {"status": "not_an_fm_frequency"}
        elif not self.features["fm_figures"]:
            fm = {"status": "off"}
            self.station, self.mpx_power = RdsData(), MpxPowerWindow()
        else:
            fm = fm_report(block.samples, block.sample_rate_hz, offset, block.simulated, self.station, config.audio_deemphasis_us,
                           self.features["fm_mask"])
        if fm["status"] == "no_carrier":
            self.station, self.mpx_power = RdsData(), MpxPowerWindow()
        elif fm["status"] == "ok":
            fm["bs412"] = self.mpx_power.add(fm["duration_s"], fm["mpx_power_dbr"])
            # The telemetry gives the power over the window of BS.412, as the generator does, not that of one block.
            power = fm["bs412"]["power_dbr"]
            fm["telemetry"]["mpx"]["power_dbr"] = power if power is not None and -60.0 <= power <= 30.0 else None
        if DAB_BAND_HZ[0] <= config.frequency_hz <= DAB_BAND_HZ[1]:
            dab = {"simulated": block.simulated, **dab_report(block.samples, block.sample_rate_hz, offset, features=self.features)}
        else:
            dab = {"status": "not_a_dab_frequency"}
        self.last_power = spectrum.power
        return {
            "fm": fm,
            "dab": dab,
            "origin": block.origin,
            "simulated": block.simulated,
            "center_hz": center,
            "frequency_hz": None if center is None else center + offset,
            "sample_rate_hz": block.sample_rate_hz,
            "clipped_fraction": block.clipped_fraction,
            "overload": block.clipped_fraction > 0.001,
            "channel": channel(spectrum, offset, config.channel_width_hz).to_dict(),
            "signals": detect(spectrum.first_offset_hz + (center or 0.0), spectrum.bin_hz, spectrum.power, spectrum.enbw_bins,
                              config.detect_threshold_db, config.detect_min_width_hz, absolute=center is not None),
            "spectrum": {
                "first_offset_hz": spectrum.first_offset_hz,
                "bin_hz": spectrum.bin_hz,
                "averages": spectrum.averages,
                "levels": [round(v, 2) for v in spectrum.levels_dbfs],
            },
        }

    def step(self) -> bool:
        """One block: True when it was measured."""
        self._take_tuning()
        self._run_sweep()
        started = self.clock()
        try:
            block = self.source()
            result = self.process(block)
        except (MeasureError, ConfigError) as error:
            with self.lock:
                if self.pending is None:
                    self.error = str(error)
            self._write_log(None, str(error))
            return False
        power = np.asarray(self.last_power)
        key = (result["center_hz"], result["sample_rate_hz"], len(power), result["origin"])
        with self.lock:
            # A block of the old tuning is not shown as one of the new.
            if self.pending is not None:
                return False
            if key != self.trace_key or self.peak_power is None:
                self.trace_key, self.peak_power, self.sum_power, self.trace_blocks = key, power, power, 1
            else:
                self.peak_power = np.maximum(self.peak_power, power)
                self.sum_power = self.sum_power + power
                self.trace_blocks += 1
            result["spectrum"]["trace_blocks"] = self.trace_blocks
            result["spectrum"]["max_hold"] = [round(db(p), 2) for p in self.peak_power.tolist()]
            result["spectrum"]["average"] = [round(db(p), 2) for p in (self.sum_power / self.trace_blocks).tolist()]
            self.sequence += 1
            self.taken_at = self.clock()
            self.duration = self.taken_at - started
            result["signals"] = self.tracker.update(result["signals"], self.taken_at)
            self.latest, self.error = result, None
            self.taken = (block, self.config)
            self.rows.append({"sequence": self.sequence, "time": self.taken_at, "levels": result["spectrum"]["levels"],
                              "center_hz": result["center_hz"], "simulated": result["simulated"]})
        self._write_log(result, None)
        self._write_history(result)
        return True

    def _write_history(self, result: dict) -> None:
        if self.history is None:
            return
        spectrum = result["spectrum"]
        try:
            self.history.add(self.taken_at, result["center_hz"], spectrum["first_offset_hz"], spectrum["bin_hz"],
                             spectrum["levels"], result["simulated"], result["origin"])
        except OSError as failure:
            with self.lock:
                self.error = f"the history cannot be written: {failure.strerror}"

    def request_sweep(self, body: object) -> dict:
        """Ask for a sweep of a band; it runs between two blocks. Reception only."""
        if self.sweeper is None:
            raise NotTunable("there is nothing to tune: no sweep")
        if not isinstance(body, dict) or set(body) != {"start_hz", "stop_hz"}:
            raise ConfigError("start_hz and stop_hz, and nothing else")
        start, stop = body["start_hz"], body["stop_hz"]
        for value in (start, stop):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ConfigError("start_hz and stop_hz have to be finite numbers")
        with self.lock:
            config = self.pending or self.config
            if not 24_000_000 <= start < stop <= 1_766_000_000:
                raise ConfigError("the sweep needs 24 MHz <= start < stop <= 1766 MHz")
            if (stop - start) / (config.sample_rate_hz * sweeping.USABLE) > SWEEP_TUNINGS_MAX:
                raise ConfigError(f"the band needs more than {SWEEP_TUNINGS_MAX} tunings at this width")
            if self.sweep_wanted is not None:
                raise NotTunable("a sweep is already waiting or running")
            self.sweep_wanted = (float(start), float(stop))
            self.sweep_answer = {"status": "pending", "start_hz": start, "stop_hz": stop}
        self.wake.set()
        return self.sweep_answer

    def _run_sweep(self) -> None:
        with self.lock:
            wanted = self.sweep_wanted
        if wanted is None or self.sweeper is None:
            return
        config = replace(self.config, block_seconds=SWEEP_SECONDS)
        try:
            found = sweeping.sweep(config, *wanted, self.sweeper)
            levels, step = reduced(found.power, SWEEP_LEVELS_MAX)
            answer = {
                "status": "done",
                "first_hz": found.first_hz,
                "bin_hz": found.bin_hz * step,
                "levels": [round(db(p), 2) for p in levels],
                "signals": found.signals(config),
                "bands": bands.within(found.first_hz, found.first_hz + len(found.power) * found.bin_hz),
                "tunings": found.tunings,
                "clipped_fraction": found.clipped_fraction,
                "origin": found.origin,
                "simulated": found.simulated,
                "taken_at": self.clock(),
            }
        except (MeasureError, ConfigError) as error:
            answer = {"status": "error", "error": str(error)}
        with self.lock:
            self.sweep_wanted, self.sweep_answer = None, answer

    def set_markers(self, body: object) -> list[float]:
        if not isinstance(body, dict) or set(body) != {"markers_hz"}:
            raise ConfigError("markers_hz and nothing else")
        markers = body["markers_hz"]
        if not isinstance(markers, list) or len(markers) > MAX_MARKERS or not all(
                isinstance(m, (int, float)) and not isinstance(m, bool) and 24_000_000 <= m <= 1_766_000_000 for m in markers):
            raise ConfigError(f"markers_hz is a list of up to {MAX_MARKERS} frequencies from 24 to 1766 MHz")
        with self.lock:
            self.markers = [float(m) for m in markers]
            return list(self.markers)

    def _write_log(self, result: dict | None, error: str | None) -> None:
        if self.log is None:
            return
        try:
            if result is not None:
                status = self._calibration_status(self.taken)
                result = {**calibration.apply(result, status, self.calibrator.level_span()),
                          "calibration_profile": status["profile"] if status["level_applied"] else None}
            logbook.append(self.log, self.clock(), result, error)
        except OSError as failure:
            # The measuring goes on; the answers say that the log is not being written.
            with self.lock:
                self.error = f"the log cannot be written: {failure.strerror}"

    def retune(self, changes: object) -> dict:
        """Ask for another frequency, width or gain; it applies from the next block. Reception only."""
        if self.tuner is None:
            raise NotTunable("a recording cannot be tuned")
        with self.lock:
            self.pending = retuned(self.pending or self.config, changes)
            # What was measured belongs to the old tuning.
            self.latest, self.error, self.taken = None, None, None
            self.rows.clear()
            answer = self._tuning()
        self.wake.set()
        return answer

    def _options(self) -> dict:
        available = self.scene is not None and self.config.simulation_faults
        return {"features": dict(self.features),
                "simulation": {"available": available, "fault": self.scene.fault if self.scene else None,
                               "faults": list(FAULTS) if available else []}}

    def set_options(self, body: object) -> dict:
        """Switch parts of the report, or put a SIMULATED fault in the synthetic signal."""
        if not isinstance(body, dict) or not body or set(body) - {"features", "simulation_fault"}:
            raise ConfigError("features and simulation_fault, and nothing else")
        features = body.get("features", {})
        if not isinstance(features, dict) or set(features) - set(FEATURES) or not all(isinstance(v, bool) for v in features.values()):
            raise ConfigError(f"features holds true or false for some of {', '.join(FEATURES)}")
        fault = body.get("simulation_fault")
        if "simulation_fault" in body:
            if self.scene is None or not self.config.simulation_faults:
                raise NotTunable("there is no synthetic signal to put a fault in")
            if fault not in FAULTS:
                raise ConfigError(f"simulation_fault is one of {', '.join(FAULTS)}")
        with self.lock:
            self.features.update(features)
            if fault is not None and fault != self.scene.fault:
                self.scene.fault = fault
                # The signal is made again, and what was measured belongs to the old one.
                self.pending = self.pending or self.config
                self.latest, self.error, self.taken = None, None, None
                self.rows.clear()
            answer = self._options()
        self.wake.set()
        return answer

    def _calibration_status(self, taken: tuple[IqBlock, ReceiverConfig] | None) -> dict:
        now = None if taken is None else calibration.conditions_of(taken[1], taken[0].origin, self.recording)
        return self.calibrator.status(now)

    def set_calibration(self, body: object) -> dict:
        """One step of the assistant, the switch or the profiles. It never touches the receiver: reception only."""
        keys = {"enable": {"enabled"}, "select": {"profile"}, "delete": {"name"}, "discard": set(),
                "measure_level": {"reference_hz", "reference_dbm"}, "measure_frequency": {"reference_hz", "method"},
                "save": {"name", "antenna", "attenuator_db", "span_hz"}}
        action = body.get("action") if isinstance(body, dict) else None
        if not isinstance(action, str) or action not in keys:
            raise ConfigError(f"action is one of {', '.join(keys)}")
        given = {k: v for k, v in body.items() if k != "action"}
        if set(given) - keys[action]:
            raise ConfigError(f"{action} takes only {', '.join(sorted(keys[action])) or 'no other key'}")
        calibrator = self.calibrator
        if action == "enable":
            calibrator.set_enabled(given.get("enabled"))
        elif action == "select":
            calibrator.select(given.get("profile"))
        elif action == "delete":
            calibrator.delete(given.get("name"))
        elif action == "discard":
            calibrator.discard()
        elif action == "save":
            calibrator.save_profile(given.get("name"), given.get("antenna", ""), given.get("attenuator_db", 0.0),
                                    given.get("span_hz", calibration.DEFAULT_SPAN_HZ))
        else:
            with self.lock:
                taken, fresh = self.taken, not self._header()["stale"] and self.error is None
            if taken is None or not fresh:
                raise MeasureError("there is no fresh block to measure yet")
            block, config = taken
            if action == "measure_level":
                calibrator.keep("level", calibration.measure_level(block, config, given.get("reference_hz"),
                                                                  given.get("reference_dbm"), self.recording))
            else:
                calibrator.keep("frequency", calibration.measure_frequency(block, config, given.get("reference_hz"),
                                                                           given.get("method", "carrier"), self.recording))
        return self.calibration_document()

    def calibration_document(self) -> dict:
        return {**self.calibrator.document(), "status": self._calibration_status(self.taken)}

    def set_live(self, body: object) -> dict:
        """Switch the live demodulation on or off; the mode can be given with it. Simulated input only."""
        if not isinstance(body, dict) or "enabled" not in body or set(body) - {"enabled", "mode"}:
            raise ConfigError("enabled, and optionally mode, and nothing else")
        enabled, mode = body["enabled"], body.get("mode", self.live_mode)
        if not isinstance(enabled, bool):
            raise ConfigError("enabled has to be true or false")
        if isinstance(mode, bool) or mode not in (1, 2, 3, 4) or not isinstance(mode, int):
            raise ConfigError("mode is 1, 2, 3 or 4")
        if self.live_maker is None:
            raise NotTunable("the service demodulates only the simulated input (--synthetic); use dab-live for a receiver")
        with self.live_lock:
            running = self.live is not None and self.live.status()["state"] in ("starting", "running")
            if not (enabled and running and mode == self.live_mode):
                self._stop_live()
                self.live_mode = mode
                if enabled:
                    live = self.live_maker(mode)
                    live.start()
                    self.live = live
        return self.live_document()

    def _stop_live(self) -> None:
        live, self.live = self.live, None
        if live is not None:
            live.stop()

    def stop_live(self) -> None:
        with self.live_lock:
            self._stop_live()

    def live_document(self) -> dict:
        live = self.live
        head = {"available": self.live_maker is not None, "enabled": live is not None, "mode": self.live_mode}
        return head if live is None else {**head, **live.status()}

    def _take_tuning(self) -> None:
        with self.lock:
            config, self.pending = self.pending, None
        if config is None or self.tuner is None:
            return
        self.config, self.source = config, self.tuner(config)
        self.station, self.mpx_power = RdsData(), MpxPowerWindow()
        self.tracker = SignalTracker()
        with self.lock:
            self.trace_key = ()

    def _tuning(self) -> dict:
        config = self.pending or self.config
        return {
            "tunable": self.tuner is not None,
            "frequency_hz": config.frequency_hz,
            "sample_rate_hz": config.sample_rate_hz,
            "gain_db": config.gain_db,
            "spans_hz": list(spans_of(config)),
            "device": config.device,
        }

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.step()
            end = time.monotonic() + self.config.interval_s
            while not stop.is_set() and not self.wake.is_set() and (left := end - time.monotonic()) > 0:
                stop.wait(min(left, 0.05))
            self.wake.clear()

    def _header(self) -> dict:
        age = None if self.latest is None else max(0.0, self.clock() - self.taken_at)
        state = "error" if self.error else "waiting" if self.latest is None else "ok"
        latest = self.latest or {}
        status = self._calibration_status(self.taken if self.latest else None)
        if latest.get("overload") and status["level_applied"]:
            status = {**status, "level_applied": False, "level_reason": "overload", "level_offset_db": None}
        return {
            "state": state,
            "error": self.error,
            "sequence": self.sequence,
            "age_s": age,
            "stale": age is not None and (self.error is not None or age > 3 * (self.config.interval_s + self.duration) + 10),
            "origin": latest.get("origin"),
            "simulated": latest.get("simulated"),
            "level_unit": LEVEL_UNIT,
            # True only when the profile selected holds for what was measured; levels in dBFS stay in every answer.
            "calibrated": status["level_applied"],
            "calibration": status,
        }

    def _markers(self, latest: dict | None, status: dict) -> list[dict]:
        if latest is None or latest["center_hz"] is None:
            return [{"frequency_hz": round(m), "level_dbfs": None, "delta_db": None, "level_dbm": None} for m in self.markers]
        spectrum = latest["spectrum"]
        power = [10.0 ** (v / 10.0) for v in spectrum["levels"]]
        found = marker_levels(self.markers, latest["center_hz"] + spectrum["first_offset_hz"], spectrum["bin_hz"], power)
        offset, span = status["level_offset_db"], self.calibrator.level_span()
        for marker in found:
            near = offset is not None and span is not None and abs(marker["frequency_hz"] - span[0]) <= span[1]
            known = near and marker["level_dbfs"] is not None and not latest["overload"]
            marker["level_dbm"] = round(marker["level_dbfs"] + offset, 2) if known else None
        return found

    def answer(self, path: str) -> dict | None:
        """The document of a path, or None when there is no such path."""
        with self.lock:
            head = self._header()
            latest = None if self.latest is None else calibration.apply(self.latest, head["calibration"],
                                                                        self.calibrator.level_span())
            if path == "/api/health":
                return {"status": "ok", "name": "synwave-rf-analyzer", "version": __version__}
            if path == API:
                extra = ("center_hz", "frequency_hz", "frequency_corrected_hz", "sample_rate_hz", "clipped_fraction", "overload", "channel", "signals")
                return {**head, "receive_only": True, "tuning": self._tuning(), "options": self._options(),
                        "markers": self._markers(latest, head["calibration"]),
                        **{k: None if latest is None else latest[k] for k in extra}}
            if path == API + "/spectrum":
                data = None
                if latest is not None:
                    data = {"center_hz": latest["center_hz"], **latest["spectrum"], "bands": [], "markers": self._markers(latest, head["calibration"])}
                    if latest["center_hz"] is not None:
                        low = latest["center_hz"] + data["first_offset_hz"]
                        data["bands"] = bands.within(low, low + len(data["levels"]) * data["bin_hz"])
                return {**head, "spectrum": data}
            if path == API + "/sweep":
                return {**head, "sweep": self.sweep_answer}
            if path == API + "/fm":
                return {**head, "fm": None if latest is None else latest["fm"]}
            if path == API + "/dab":
                return {**head, "dab": None if latest is None else latest["dab"]}
            if path == API + "/calibration":
                return {**head, "receive_only": True, "calibration_profiles": self.calibration_document()}
            if path == API + "/iq2eti":
                return {**head, "iq2eti": self.live_document()}
            if path == API + "/waterfall":
                spectrum = None if latest is None else latest["spectrum"]
                return {**head,
                        "first_offset_hz": None if spectrum is None else spectrum["first_offset_hz"],
                        "bin_hz": None if spectrum is None else spectrum["bin_hz"],
                        "rows": list(self.rows)}
        return None


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def make_server(analyzer: Analyzer) -> ThreadingHTTPServer:
    config = analyzer.config
    if not config.token_sha256 and not is_loopback(config.listen_host):
        raise ConfigError("token_sha256 is needed to listen beyond this computer")

    class Handler(BaseHTTPRequestHandler):
        server_version = "synwave-rf-analyzer"
        timeout = 10

        def reply(self, status: int, body: dict) -> None:
            data = json.dumps(body, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - name required by http.server
            path = self.path.split("?", 1)[0]
            if config.token_sha256 and path != "/api/health":
                token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                digest = hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()
                if not hmac.compare_digest(digest, config.token_sha256):
                    self.reply(401, {"error": "unauthorized"})
                    return
            body = analyzer.answer(path)
            self.reply(404 if body is None else 200, {"error": "not_found"} if body is None else body)

        def do_POST(self) -> None:  # noqa: N802 - name required by http.server
            if config.token_sha256:
                token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                digest = hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()
                if not hmac.compare_digest(digest, config.token_sha256):
                    self.reply(401, {"error": "unauthorized"})
                    return
            # Without a token only this computer listens: a page of another site that points here has another Host.
            elif not is_loopback(self.headers.get("Host", "").rsplit(":", 1)[0].strip("[]")):
                self.reply(403, {"error": "forbidden"})
                return
            action = {API + "/tuning": "tuning", API + "/markers": "markers", API + "/sweep": "sweep",
                      API + "/options": "options", API + "/iq2eti": "iq2eti", API + "/calibration": "calibration"}.get(self.path)
            if action is None:
                self.reply(404, {"error": "not_found"})
                return
            # A form of a web page cannot send this type without asking first, and nothing here says yes to that.
            if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                self.reply(415, {"error": "unsupported_media_type"})
                return
            length = self.headers.get("Content-Length", "")
            if not (length.isascii() and length.isdigit()) or int(length) > TUNING_BODY_MAX:
                self.reply(413, {"error": "too_large"})
                return
            try:
                asked = json.loads(self.rfile.read(int(length)))
                if action == "tuning":
                    done = {"tuning": analyzer.retune(asked)}
                elif action == "options":
                    done = {"options": analyzer.set_options(asked)}
                elif action == "calibration":
                    done = {"calibration_profiles": analyzer.set_calibration(asked)}
                elif action == "iq2eti":
                    done = {"iq2eti": analyzer.set_live(asked)}
                elif action == "markers":
                    done = {"markers_hz": analyzer.set_markers(asked)}
                else:
                    done = {"sweep": analyzer.request_sweep(asked)}
            except MeasureError as error:
                self.reply(409, {"error": "not_measured", "message": str(error)})
            except OSError as error:
                self.reply(500, {"error": "not_saved", "message": f"the calibration cannot be written: {error.strerror}"})
            except NotTunable as error:
                self.reply(409, {"error": "not_tunable", "message": str(error)})
            except (ConfigError, ValueError, RecursionError) as error:
                self.reply(400, {"error": "invalid", "message": str(error)})
            else:
                self.reply(200, done)

        def log_message(self, format: str, *args: object) -> None:
            pass

    return ThreadingHTTPServer((config.listen_host, config.listen_port), Handler)
