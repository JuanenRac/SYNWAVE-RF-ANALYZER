# =============================================================================
# SYNWAVE - python/synwave_analyzer/survey.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Watching over time: markers, how long each signal has been there, and a spectrum history that lasts for weeks.

Levels are relative and uncalibrated, and every line of the history says whether it came from a synthetic signal.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .signals import detect
from .spectrum import db

MAX_MARKERS = 8
HISTORY_BINS = 512
HISTORY_FILE = re.compile(r"^spectrum-(\d{8})\.jsonl$")


def marker_levels(markers_hz: list, first_hz: float, bin_hz: float, power: list[float]) -> list[dict]:
    """The level at each marker (the strongest bin within two of it) and its difference from the first marker.

    A marker outside what the receiver sees has no level (null).
    """
    out: list[dict] = []
    for frequency in markers_hz:
        at = round((frequency - first_hz) / bin_hz)
        level = db(max(power[max(0, at - 2) : at + 3])) if 0 <= at < len(power) else None
        first = out[0]["level_dbfs"] if out else level
        out.append({"frequency_hz": round(frequency), "level_dbfs": None if level is None else round(level, 2),
                    "delta_db": None if level is None or first is None else round(level - first, 2)})
    return out


class SignalTracker:
    """Since when each listed signal has been seen, matched by frequency from one block to the next."""

    #: A signal not seen for this many blocks is forgotten.
    FORGET_AFTER = 5

    def __init__(self) -> None:
        self.known: list[dict] = []
        self.block = 0

    def update(self, signals: list[dict], when: float) -> list[dict]:
        self.block += 1
        out = []
        for signal in signals:
            key = "frequency_hz" if "frequency_hz" in signal else "offset_hz"
            frequency, reach = signal[key], max(20_000.0, signal["width_hz"] / 2.0)
            old = next((k for k in self.known if k["block"] < self.block and abs(k["frequency"] - frequency) <= reach), None)
            if old is None:
                old = {"first": when, "count": 0}
                self.known.append(old)
            old.update(frequency=frequency, block=self.block, count=old["count"] + 1)
            out.append({**signal, "first_seen": old["first"], "blocks_seen": old["count"]})
        self.known = [k for k in self.known if self.block - k["block"] < self.FORGET_AFTER]
        return out


def reduced(power: list[float], bins: int) -> tuple[list[float], int]:
    """At most `bins` values, each the strongest of its stretch, and how many bins one stands for."""
    step = max(1, -(-len(power) // bins))
    return [max(power[i : i + step]) for i in range(0, len(power), step)], step


class SpectrumHistory:
    """One line of JSON for each interval, with the strongest level of each frequency in it; one file for each UTC day.

    `keep_days` 0 keeps everything. With a number, older files of this history (and nothing else) are removed.
    """

    def __init__(self, directory: Path | str, interval_s: float = 60.0, keep_days: int = 0) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.interval_s = interval_s
        self.keep_days = keep_days
        self.held: dict | None = None

    def add(self, when: float, center_hz: float | None, first_offset_hz: float, bin_hz: float, levels: list[float],
            simulated: bool | None, origin: str) -> None:
        key = (center_hz, bin_hz, len(levels), origin)
        if self.held is not None and (self.held["key"] != key or when - self.held["since"] >= self.interval_s):
            self.flush()
        if self.held is None:
            self.held = {"key": key, "since": when, "max": list(levels), "blocks": 1,
                         "first_hz": first_offset_hz + (center_hz or 0.0), "simulated": simulated}
        else:
            self.held["max"] = [max(a, b) for a, b in zip(self.held["max"], levels, strict=True)]
            self.held["blocks"] += 1

    def flush(self) -> None:
        if self.held is None:
            return
        held, self.held = self.held, None
        center, bin_hz, _, origin = held["key"]
        values, step = reduced(held["max"], HISTORY_BINS)
        line = {
            "time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(held["since"])),
            "simulated": held["simulated"],
            "origin": origin,
            "absolute": center is not None,
            "first_hz": held["first_hz"],
            "bin_hz": bin_hz * step,
            "blocks": held["blocks"],
            "max_dbfs": values,
        }
        day = time.strftime("%Y%m%d", time.gmtime(held["since"]))
        with (self.directory / f"spectrum-{day}.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, allow_nan=False) + "\n")
        self._expire(held["since"])

    def _expire(self, now: float) -> None:
        if self.keep_days < 1:
            return
        oldest = time.strftime("%Y%m%d", time.gmtime(now - (self.keep_days - 1) * 86400))
        for path in self.directory.iterdir():
            match = HISTORY_FILE.match(path.name)
            if match and match.group(1) < oldest:
                path.unlink()


def occupancy(directory: Path | str, threshold_db: float = 10.0, min_width_hz: float = 5000.0) -> dict:
    """Which signals a history holds, in how many of its intervals, and how strong each got."""
    rows, unreadable, origins = 0, 0, set()
    found: dict[int, dict] = {}
    for path in sorted(Path(directory).iterdir()):
        if not HISTORY_FILE.match(path.name):
            continue
        for text in path.read_text(encoding="utf-8").splitlines():
            try:
                line = json.loads(text)
                power = [10.0 ** (v / 10.0) for v in line["max_dbfs"]]
                signals = detect(line["first_hz"], line["bin_hz"], power, 1.0, threshold_db, min_width_hz, line["absolute"])
                when, origin = line["time_utc"], line["origin"]
            except (ValueError, KeyError, TypeError):
                unreadable += 1  # for instance a line cut by a power failure
                continue
            rows += 1
            origins.add(origin)
            for signal in signals:
                frequency = signal.get("frequency_hz", signal.get("offset_hz"))
                entry = found.setdefault(round(frequency / 100_000), {
                    "frequency_hz": frequency, "band": signal["band"], "intervals": 0, "peak_dbfs": -200.0,
                    "first_seen": when, "last_seen": when})
                if entry["last_seen"] != when or not entry["intervals"]:
                    entry["intervals"] += 1
                entry["last_seen"] = when
                entry["peak_dbfs"] = max(entry["peak_dbfs"], signal["peak_dbfs"])
    listed = [{**entry, "occupancy": round(entry["intervals"] / rows, 4)} for _, entry in sorted(found.items())]
    return {"intervals": rows, "unreadable_lines": unreadable, "origins": sorted(origins), "signals": listed}
