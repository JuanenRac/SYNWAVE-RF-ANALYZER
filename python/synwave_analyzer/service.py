# =============================================================================
# SYNWAVE - python/synwave_analyzer/service.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Acquire blocks, keep the last results and answer them over HTTP. Read-only: no request changes anything.

Clients (SYNWAVE-SERVER is the intended one) get JSON. A value that was not measured is null, never zero; when a capture
fails the last results stay, marked stale, with their age.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import threading
import time
from collections import deque
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

from . import __version__, logbook
from .config import ConfigError
from .dab.receiver import analyse as dab_report
from .fm import MpxPowerWindow
from .fm_report import BAND_HZ, fm_report
from .iq import IqBlock
from .measure import MeasureError
from .rds import RdsData
from .receiver import ReceiverConfig
from .signals import detect
from .spectrum import channel, db, power_spectrum

API = "/api/v1/analyzer"
LEVEL_UNIT = "dBFS"
#: Band III, where the DAB measurements are made.
DAB_BAND_HZ = (174_000_000.0, 240_000_000.0)
Source = Callable[[], IqBlock]


class Analyzer:
    """The results of the latest block of a source."""

    def __init__(self, config: ReceiverConfig, source: Source, clock: Callable[[], float] = time.time) -> None:
        self.config = config
        self.source = source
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
        else:
            fm = fm_report(block.samples, block.sample_rate_hz, offset, block.simulated, self.station)
        if fm["status"] == "no_carrier":
            self.station, self.mpx_power = RdsData(), MpxPowerWindow()
        elif fm["status"] == "ok":
            fm["bs412"] = self.mpx_power.add(fm["duration_s"], fm["mpx_power_dbr"])
        if DAB_BAND_HZ[0] <= config.frequency_hz <= DAB_BAND_HZ[1]:
            dab = {"simulated": block.simulated, **dab_report(block.samples, block.sample_rate_hz, offset)}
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
        started = self.clock()
        try:
            result = self.process(self.source())
        except (MeasureError, ConfigError) as error:
            with self.lock:
                self.error = str(error)
            self._write_log(None, str(error))
            return False
        power = np.asarray(self.last_power)
        key = (result["center_hz"], result["sample_rate_hz"], len(power), result["origin"])
        with self.lock:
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
            self.latest, self.error = result, None
            self.rows.append({"sequence": self.sequence, "time": self.taken_at, "levels": result["spectrum"]["levels"],
                              "center_hz": result["center_hz"], "simulated": result["simulated"]})
        self._write_log(result, None)
        return True

    def _write_log(self, result: dict | None, error: str | None) -> None:
        if self.log is None:
            return
        try:
            logbook.append(self.log, self.clock(), result, error)
        except OSError as failure:
            # The measuring goes on; the answers say that the log is not being written.
            with self.lock:
                self.error = f"the log cannot be written: {failure.strerror}"

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.step()
            stop.wait(self.config.interval_s)

    def _header(self) -> dict:
        age = None if self.latest is None else max(0.0, self.clock() - self.taken_at)
        state = "error" if self.error else "waiting" if self.latest is None else "ok"
        latest = self.latest or {}
        return {
            "state": state,
            "error": self.error,
            "sequence": self.sequence,
            "age_s": age,
            "stale": age is not None and (self.error is not None or age > 3 * (self.config.interval_s + self.duration) + 10),
            "origin": latest.get("origin"),
            "simulated": latest.get("simulated"),
            "level_unit": LEVEL_UNIT,
            "calibrated": False,
        }

    def answer(self, path: str) -> dict | None:
        """The document of a path, or None when there is no such path."""
        with self.lock:
            head = self._header()
            latest = self.latest
            if path == "/api/health":
                return {"status": "ok", "name": "synwave-rf-analyzer", "version": __version__}
            if path == API:
                extra = ("center_hz", "frequency_hz", "sample_rate_hz", "clipped_fraction", "overload", "channel", "signals")
                return {**head, "receive_only": True, **{k: None if latest is None else latest[k] for k in extra}}
            if path == API + "/spectrum":
                data = None if latest is None else {"center_hz": latest["center_hz"], **latest["spectrum"]}
                return {**head, "spectrum": data}
            if path == API + "/fm":
                return {**head, "fm": None if latest is None else latest["fm"]}
            if path == API + "/dab":
                return {**head, "dab": None if latest is None else latest["dab"]}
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

        def log_message(self, format: str, *args: object) -> None:
            pass

    return ThreadingHTTPServer((config.listen_host, config.listen_port), Handler)
