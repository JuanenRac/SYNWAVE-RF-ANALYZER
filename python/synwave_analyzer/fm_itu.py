# =============================================================================
# SYNWAVE - python/synwave_analyzer/fm_itu.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""FM occupancy and mask after ITU recommendations, and the history of deviation and MPX power. Reception only.

* Occupied bandwidth: 99 % of the power (and the width 26 dB below the strongest point), ITU-R SM.443.
* Spectrum mask of ITU-R SM.1268 Annex 1: resolution bandwidth 10 kHz, max hold over 5 minutes, the strongest point as
  0 dB; straight lines through (74 kHz, 0 dB), (107.5, -15), (124, -30) and (152.5, -40) on both sides of the carrier.
* Deviation statistics of ITU-R SM.1268 Annex 2: samples above 75 and 77 kHz, 1 kHz distribution, at least 15 minutes;
  the limit counts as exceeded when more than 1e-6 of the samples pass 77 kHz, the MPX power when it passes 0.2 dBr.

It is a check with a receiver of unknown accuracy and no declared uncertainty: an indication, never a certification.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

RBW_HZ = 10_000.0
MASK_OFFSETS_HZ = (0.0, 74_000.0, 107_500.0, 124_000.0, 152_500.0)
MASK_LEVELS_DB = (0.0, 0.0, -15.0, -30.0, -40.0)
MASK_SECONDS = 300.0
#: A limit nearer than this to the noise of the receiver cannot be judged.
FLOOR_MARGIN_DB = 6.0
OCCUPANCY_REACH_HZ = 250_000.0
DEVIATION_STEP_HZ = 1000.0
DEVIATION_BINS = 150
DEVIATION_LIMIT_HZ = 75_000.0
DEVIATION_JUDGED_HZ = 77_000.0
DEVIATION_FRACTION = 1e-6
DEVIATION_SECONDS = 900.0
MPX_LIMIT_DBR = 0.2
HISTORY_MEMORY = 1440
HISTORY_FILE = re.compile(r"^fm-(\d{8})\.jsonl$")
_SEGMENTS_AT_ONCE = 256


def rbw_spectra(samples: np.ndarray, sample_rate_hz: float, offset_hz: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(offsets from the carrier in hertz, max hold, mean) of the power seen through a Gaussian filter of 10 kHz."""
    sigma = math.sqrt(math.log(2.0)) / (math.pi * RBW_HZ)
    size = int(round(8.0 * sigma * sample_rate_hz)) | 1
    if len(samples) < size:
        raise ValueError("block too short for the resolution bandwidth")
    at = (np.arange(size) - size // 2) / sample_rate_hz
    window = np.exp(-0.5 * (at / sigma) ** 2)
    length = 1024
    while length < size:
        length *= 2
    moved = samples * np.exp(-2j * math.pi * offset_hz / sample_rate_hz * np.arange(len(samples)))
    hop = max(1, size // 2)
    pieces = np.lib.stride_tricks.sliding_window_view(moved, size)[::hop]
    top = np.zeros(length)
    total = np.zeros(length)
    for first in range(0, len(pieces), _SEGMENTS_AT_ONCE):
        power = np.abs(np.fft.fft(pieces[first : first + _SEGMENTS_AT_ONCE] * window, length, axis=1)) ** 2
        np.maximum(top, power.max(axis=0), out=top)
        total += power.sum(axis=0)
    weight = window.sum() ** 2
    offsets = np.fft.fftshift(np.fft.fftfreq(length, 1.0 / sample_rate_hz))
    return offsets, np.fft.fftshift(top) / weight, np.fft.fftshift(total) / (len(pieces) * weight)


def _db(power: np.ndarray) -> np.ndarray:
    return 10.0 * np.log10(np.maximum(power, 1e-30))


def view_of(sample_rate_hz: float, offset_hz: float) -> tuple[float, float]:
    """How far below and above the carrier the receiver sees; what lies beyond folds back and is not looked at."""
    return -sample_rate_hz / 2.0 - offset_hz, sample_rate_hz / 2.0 - offset_hz


def occupied(offsets: np.ndarray, mean: np.ndarray, view: tuple[float, float]) -> dict:
    """99 % occupied bandwidth and the width 26 dB down, within 250 kHz of the carrier and above the noise."""
    seen = (offsets >= view[0]) & (offsets <= view[1])
    floor = float(np.percentile(mean[seen], 10))
    near = seen & (np.abs(offsets) <= OCCUPANCY_REACH_HZ)
    frequency, power = offsets[near], np.maximum(mean[near] - floor, 0.0)
    total = float(power.sum())
    if total <= 0.0:
        return {"obw_99_hz": None, "lower_offset_hz": None, "upper_offset_hz": None, "width_26db_hz": None}
    running = np.cumsum(power) / total
    low = float(frequency[min(np.searchsorted(running, 0.005), len(frequency) - 1)])
    high = float(frequency[min(np.searchsorted(running, 0.995), len(frequency) - 1)])
    strong = frequency[power >= power.max() * 10.0 ** -2.6]
    return {"obw_99_hz": round(high - low), "lower_offset_hz": round(low), "upper_offset_hz": round(high),
            "width_26db_hz": round(float(strong[-1] - strong[0]))}


def mask_result(offsets: np.ndarray, top: np.ndarray, covered_s: float, view: tuple[float, float]) -> dict:
    """The verdict of the max hold against the mask of ITU-R SM.1268 Annex 1."""
    if view[0] > -MASK_OFFSETS_HZ[-1] or view[1] < MASK_OFFSETS_HZ[-1]:
        return {"standard": "ITU-R SM.1268 Annex 1", "passed": None, "reason": "out_of_view", "covered_s": covered_s,
                "complete": False}
    seen = (offsets >= view[0]) & (offsets <= view[1])
    offsets, top = offsets[seen], top[seen]
    level = _db(top) - float(_db(top.max()))
    floor = float(np.percentile(level, 10))
    near = np.abs(offsets) <= MASK_OFFSETS_HZ[-1]
    frequency, level = offsets[near], level[near]
    limit = np.interp(np.abs(frequency), MASK_OFFSETS_HZ, MASK_LEVELS_DB)
    over = level > limit
    judged = limit >= floor + FLOOR_MARGIN_DB
    failed, unjudged = over & judged, over & ~judged
    worst = int(np.argmin(limit - level))
    passed = False if failed.any() else None if unjudged.any() else True
    step = max(1, int(round(5000.0 / (frequency[1] - frequency[0]))))
    return {
        "standard": "ITU-R SM.1268 Annex 1",
        "passed": passed,
        "reason": "noise" if passed is None else None,
        "worst_margin_db": round(float(limit[worst] - level[worst]), 1),
        "worst_offset_hz": round(float(frequency[worst])),
        "floor_db": round(floor, 1),
        "covered_s": covered_s,
        #: The method asks for 5 minutes of max hold; less says so.
        "complete": covered_s >= MASK_SECONDS - 1e-6,
        "curve": {"offset_hz": [round(float(v)) for v in frequency[::step]],
                  "level_db": [round(float(v), 1) for v in level[::step]],
                  "limit_db": [round(float(v), 1) for v in limit[::step]]},
    }


class FmMonitor:
    """What accumulates over the blocks of one tuning, and the history kept across them.

    The acquisition thread adds, the HTTP threads read.
    """

    def __init__(self, interval_s: float = 60.0, directory: str = "", keep_days: int = 0) -> None:
        self.lock = threading.Lock()
        self.interval_s = interval_s
        self.directory = Path(directory) if directory else None
        self.keep_days = keep_days
        self.series: deque[dict] = deque(maxlen=HISTORY_MEMORY)
        self.held: dict | None = None
        self._clear()

    def _clear(self) -> None:
        self.top: np.ndarray | None = None
        self.sum: np.ndarray | None = None
        self.offsets: np.ndarray | None = None
        self.view = (-math.inf, math.inf)
        self.mask_s = 0.0
        self.counts = np.zeros(DEVIATION_BINS + 1, dtype=np.int64)
        self.over_limit = 0
        self.over_judged = 0
        self.covered_s = 0.0
        self.peak_hz = 0.0
        self.mpx_max: float | None = None

    def reset(self, history: bool = False) -> None:
        """Start over, after another tuning; the history of intervals is only dropped when asked."""
        with self.lock:
            self._flush()
            self._clear()
            if history:
                self.series.clear()

    def spectrum(self, samples, sample_rate_hz: float, offset_hz: float) -> dict:
        """Add one block to the occupancy and the mask; `offset_hz` is the carrier from the tuned frequency."""
        block = np.asarray(samples, dtype=np.complex128)
        offsets, top, mean = rbw_spectra(block, sample_rate_hz, offset_hz)
        with self.lock:
            if self.top is None or len(self.offsets) != len(offsets) or self.offsets[0] != offsets[0]:
                self.offsets, self.top, self.sum, self.mask_s = offsets, top, mean * 0.0, 0.0
                self.view = (-math.inf, math.inf)
            low, high = view_of(sample_rate_hz, offset_hz)
            self.view = (max(self.view[0], low), min(self.view[1], high))
            seconds = len(block) / sample_rate_hz
            self.top = np.maximum(self.top, top)
            self.sum = self.sum + mean * seconds
            self.mask_s += seconds
            average = self.sum / self.mask_s
            return {"occupancy": occupied(self.offsets, average, self.view),
                    "mask": mask_result(self.offsets, self.top, self.mask_s, self.view)}

    def add(self, when: float, mpx, sample_rate_hz: float, figures: dict, window: dict | None, meta: dict) -> None:
        """One block of the composite (instantaneous deviation in hertz) with the figures of its report."""
        deviation = np.abs(np.asarray(mpx, dtype=np.float64))
        if not len(deviation):
            return
        bins = np.minimum((deviation / DEVIATION_STEP_HZ).astype(np.int64), DEVIATION_BINS)
        counts = np.bincount(bins, minlength=DEVIATION_BINS + 1)
        over_limit = int(np.count_nonzero(deviation > DEVIATION_LIMIT_HZ))
        over_judged = int(np.count_nonzero(deviation > DEVIATION_JUDGED_HZ))
        peak = float(deviation.max())
        seconds = len(deviation) / sample_rate_hz
        power = window["power_dbr"] if window and window.get("complete") else None
        with self.lock:
            self.counts += counts
            self.over_limit += over_limit
            self.over_judged += over_judged
            self.covered_s += seconds
            self.peak_hz = max(self.peak_hz, peak)
            if power is not None:
                self.mpx_max = power if self.mpx_max is None else max(self.mpx_max, power)
            key = (meta.get("frequency_hz"), meta.get("origin"))
            if self.held is not None and (self.held["key"] != key or when - self.held["since"] >= self.interval_s):
                self._flush()
            if self.held is None:
                self.held = {"key": key, "since": when, "meta": meta, "blocks": 0, "seconds": 0.0, "peak": 0.0, "over": 0,
                             "samples": 0, "power": 0.0, "pilot": 0.0, "rds": None}
            held = self.held
            held["blocks"] += 1
            held["seconds"] += seconds
            held["peak"] = max(held["peak"], peak)
            held["over"] += over_judged
            held["samples"] += len(deviation)
            one = figures.get("mpx_power_dbr")
            held["power"] += seconds * (0.0 if one is None else 10.0 ** (one / 10.0))
            held["pilot"] += seconds * (figures.get("pilot_deviation_hz") or 0.0)
            rds = figures.get("rds_deviation_hz")
            if rds is not None:
                held["rds"] = rds if held["rds"] is None else max(held["rds"], rds)

    def _line(self, held: dict) -> dict:
        power = held["power"] / held["seconds"]
        return {
            "time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(held["since"])),
            **held["meta"],
            "blocks": held["blocks"],
            "covered_s": round(held["seconds"], 3),
            "peak_deviation_hz": round(held["peak"]),
            "over_77k_fraction": held["over"] / held["samples"],
            "mpx_power_dbr": round(10.0 * math.log10(power), 2) if power > 0.0 else None,
            "pilot_deviation_hz": round(held["pilot"] / held["seconds"]),
            "rds_deviation_hz": None if held["rds"] is None else round(held["rds"]),
        }

    def _flush(self) -> None:
        held, self.held = self.held, None
        if held is None:
            return
        line = self._line(held)
        self.series.append(line)
        if self.directory is None:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y%m%d", time.gmtime(held["since"]))
        with (self.directory / f"fm-{day}.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, allow_nan=False) + "\n")
        if self.keep_days > 0:
            oldest = time.strftime("%Y%m%d", time.gmtime(held["since"] - (self.keep_days - 1) * 86400))
            for path in self.directory.iterdir():
                match = HISTORY_FILE.match(path.name)
                if match and match.group(1) < oldest:
                    path.unlink()

    def flush(self) -> None:
        with self.lock:
            self._flush()

    def statistics(self) -> dict:
        with self.lock:
            samples = int(self.counts.sum())
            complete = self.covered_s >= DEVIATION_SECONDS - 1e-6
            exceeded = samples > 0 and self.over_judged / samples > DEVIATION_FRACTION
            above = np.cumsum(self.counts[::-1])[::-1]
            return {
                "standard": "ITU-R SM.1268 Annex 2",
                "covered_s": self.covered_s,
                "complete": complete,
                "samples": samples,
                "peak_deviation_hz": round(self.peak_hz) if samples else None,
                "over_75k_fraction": self.over_limit / samples if samples else None,
                "over_77k_fraction": self.over_judged / samples if samples else None,
                #: False once exceeded; True only after the 15 minutes of observation; null before that.
                "deviation_passed": False if exceeded else True if complete else None,
                "mpx_power_max_dbr": None if self.mpx_max is None else round(self.mpx_max, 2),
                "mpx_passed": None if self.mpx_max is None else False if self.mpx_max > MPX_LIMIT_DBR
                else True if complete else None,
                #: Share of the samples at or above each multiple of 1 kHz.
                "distribution": {"step_hz": DEVIATION_STEP_HZ,
                                 "share_at_or_above": [float(v) / samples for v in above] if samples else []},
            }

    def document(self) -> dict:
        statistics = self.statistics()
        with self.lock:
            series = list(self.series)
            if self.held is not None:
                series.append({**self._line(self.held), "open": True})
        return {"interval_s": self.interval_s, "statistics": statistics, "series": series}
