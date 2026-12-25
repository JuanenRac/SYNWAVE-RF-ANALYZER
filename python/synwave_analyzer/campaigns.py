# =============================================================================
# SYNWAVE - python/synwave_analyzer/campaigns.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Measurement campaigns: a route of frequencies, by hand or on a schedule, one record for each run, and the comparison of two.

Reception only. Off as it comes: the global switch and the switch of each campaign. Levels are relative (dBFS) unless a
calibration profile holds, and every run says whether its signal was simulated.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from .config import ConfigError
from .iq import IqBlock
from .measure import MeasureError
from .receiver import ReceiverConfig

NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9 _-]{0,38}[A-Za-z0-9_-])?\Z")
RUN_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}-\d{8}T\d{6}Z(?:-\d{1,3})?\Z")
TIME_OF_DAY = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d\Z")
MAX_CAMPAIGNS = 32
MAX_POINTS = 200
MAX_BLOCKS = 20
#: A daily run not started within this time of its hour (the analyzer was off) is not made up later.
DAILY_GRACE_S = 3600.0
#: A signal this far above the noise counts as present when two runs are compared.
PRESENT_SNR_DB = 10.0
#: Figures of a point that are compared; the first two are levels and need the same receiver settings.
LEVEL_KEYS = ("power_dbfs", "power_dbm")
COMPARED_KEYS = (*LEVEL_KEYS, "snr_db", "occupied_bandwidth_hz", "peak_deviation_hz", "pilot_deviation_hz", "mpx_power_dbr",
                 "mer_db")
CONDITION_KEYS = ("device", "gain_db", "sample_rate_hz", "channel_width_hz")


def default_file() -> Path:
    return Path.home() / ".synwave" / "analyzer_campaigns.json"


def default_directory() -> Path:
    return Path.home() / ".synwave" / "analyzer_campaigns"


def _number(value: object, low: float, high: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ConfigError(f"{name} has to be a number from {low:g} to {high:g}")
    return value


def _frequency(value: object, name: str = "frequency_hz") -> int:
    return int(_number(value, 24_000_000, 1_766_000_000, name))


def normalise(raw: object) -> dict:
    """A campaign as it is kept, or ConfigError. A `range` (start, stop, step) becomes its list of frequencies."""
    if not isinstance(raw, dict) or set(raw) - {"name", "enabled", "frequencies", "range", "blocks", "schedule"}:
        raise ConfigError("a campaign has name, enabled, frequencies or range, blocks and schedule")
    name = raw.get("name")
    if not isinstance(name, str) or not NAME.match(name):
        raise ConfigError("name: up to 40 letters, digits, spaces, _ or -")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ConfigError("enabled has to be true or false")
    if ("frequencies" in raw) == ("range" in raw):
        raise ConfigError("give frequencies or range, one of them")
    points: list[dict] = []
    if "range" in raw:
        span = raw["range"]
        if not isinstance(span, dict) or set(span) != {"start_hz", "stop_hz", "step_hz"}:
            raise ConfigError("range has start_hz, stop_hz and step_hz")
        start, stop = _frequency(span["start_hz"], "start_hz"), _frequency(span["stop_hz"], "stop_hz")
        step = int(_number(span["step_hz"], 1000, 100_000_000, "step_hz"))
        if stop < start or (stop - start) // step + 1 > MAX_POINTS:
            raise ConfigError(f"the range needs stop not below start and at most {MAX_POINTS} points")
        points = [{"frequency_hz": f, "label": ""} for f in range(start, stop + 1, step)]
    else:
        given = raw["frequencies"]
        if not isinstance(given, list) or not 1 <= len(given) <= MAX_POINTS:
            raise ConfigError(f"frequencies is a list of 1 to {MAX_POINTS} points")
        for item in given:
            if not isinstance(item, dict):
                item = {"frequency_hz": item}
            if set(item) - {"frequency_hz", "label"}:
                raise ConfigError("a point has frequency_hz and label")
            label = item.get("label", "")
            if not isinstance(label, str) or len(label) > 60 or not label.isprintable():
                raise ConfigError("label is a text of up to 60 characters")
            points.append({"frequency_hz": _frequency(item.get("frequency_hz")), "label": label})
    blocks = raw.get("blocks", 2)
    if isinstance(blocks, bool) or not isinstance(blocks, int) or not 1 <= blocks <= MAX_BLOCKS:
        raise ConfigError(f"blocks is a whole number from 1 to {MAX_BLOCKS}")
    schedule = raw.get("schedule")
    if schedule is not None:
        if not isinstance(schedule, dict) or len(schedule) != 1 or set(schedule) - {"every_minutes", "daily_at_utc"}:
            raise ConfigError("schedule is null, {every_minutes} or {daily_at_utc}")
        if "every_minutes" in schedule:
            schedule = {"every_minutes": int(_number(schedule["every_minutes"], 1, 10080, "every_minutes"))}
        else:
            hours = schedule["daily_at_utc"]
            if not isinstance(hours, list) or not 1 <= len(hours) <= 24 or not all(
                    isinstance(h, str) and TIME_OF_DAY.match(h) for h in hours):
                raise ConfigError("daily_at_utc is a list of up to 24 times HH:MM")
            schedule = {"daily_at_utc": sorted(set(hours))}
    return {"name": name, "enabled": enabled, "frequencies": points, "blocks": blocks, "schedule": schedule}


def slug(name: str) -> str:
    return name.replace(" ", "_")


def is_due(campaign: dict, last_started: float | None, now: float) -> bool:
    """Whether the schedule of an enabled campaign asks for a run now."""
    schedule = campaign["schedule"]
    if not campaign["enabled"] or schedule is None:
        return False
    if "every_minutes" in schedule:
        return last_started is None or now - last_started >= schedule["every_minutes"] * 60
    midnight = now - now % 86400
    for text in schedule["daily_at_utc"]:
        slot = midnight + int(text[:2]) * 3600 + int(text[3:]) * 60
        if slot > now:
            slot -= 86400
        if now - slot < DAILY_GRACE_S and (last_started is None or last_started < slot):
            return True
    return False


class Store:
    """The campaigns (one JSON file) and their runs (one JSON file each). The switch of the file, once set, wins over the
    setting."""

    def __init__(self, path: Path | str | None = None, directory: Path | str | None = None, enabled: bool = False,
                 keep_runs: int = 0) -> None:
        self.path = None if path is None else Path(path)
        self.directory = None if directory is None else Path(directory)
        self.keep_runs = keep_runs
        self.switch = enabled
        self.campaigns: dict[str, dict] = {}
        self.error: str | None = None
        self.memory: dict[str, dict] = {}
        if self.path is not None and self.path.is_file():
            try:
                kept = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(kept.get("enabled"), bool):
                    self.switch = kept["enabled"]
                for item in kept["campaigns"]:
                    campaign = normalise(item)
                    self.campaigns[campaign["name"]] = campaign
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as failure:
                # A damaged file runs nothing.
                self.switch, self.campaigns, self.error = False, {}, f"the campaign file cannot be read: {failure}"

    def _write(self, path: Path, document: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_name(path.name + ".tmp")
        draft.write_text(json.dumps(document, indent=1, allow_nan=False), encoding="utf-8")
        os.replace(draft, path)

    def _keep(self) -> None:
        if self.path is not None:
            self._write(self.path, {"enabled": self.switch, "campaigns": list(self.campaigns.values())})
            self.error = None

    def set_enabled(self, enabled: object) -> None:
        if not isinstance(enabled, bool):
            raise ConfigError("enabled has to be true or false")
        self.switch = enabled
        self._keep()

    def save(self, raw: object) -> dict:
        campaign = normalise(raw)
        others = {slug(n) for n in self.campaigns if n != campaign["name"]}
        if slug(campaign["name"]) in others:
            raise ConfigError("another campaign has nearly the same name")
        if campaign["name"] not in self.campaigns and len(self.campaigns) >= MAX_CAMPAIGNS:
            raise ConfigError(f"at most {MAX_CAMPAIGNS} campaigns")
        self.campaigns[campaign["name"]] = campaign
        self._keep()
        return campaign

    def delete(self, name: object) -> None:
        if self.campaigns.pop(name if isinstance(name, str) else "", None) is None:
            raise ConfigError("no campaign has that name")
        self._keep()

    def get(self, name: object) -> dict:
        campaign = self.campaigns.get(name) if isinstance(name, str) else None
        if campaign is None:
            raise ConfigError("no campaign has that name")
        return campaign

    def run_ids(self) -> list[str]:
        found = set(self.memory)
        if self.directory is not None and self.directory.is_dir():
            found |= {p.stem for p in self.directory.glob("*.json") if RUN_ID.match(p.stem)}
        return sorted(found, key=lambda i: (i.rsplit("Z", 1)[0][-15:], i))

    def new_id(self, name: str, when: float) -> str:
        base = f"{slug(name)}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(when))}"
        taken, out, extra = set(self.run_ids()), base, 1
        while out in taken:
            extra += 1
            out = f"{base}-{extra}"
        return out

    def keep_run(self, run: dict) -> None:
        if self.directory is None:
            self.memory[run["id"]] = run
        else:
            try:
                self._write(self.directory / f"{run['id']}.json", run)
            except OSError:
                # Kept in memory, so that a schedule does not start it again and again.
                self.memory[run["id"]] = run
                raise
        if self.keep_runs > 0:
            own = [s["id"] for s in self.summaries() if s["campaign"] == run["campaign"]]
            for old in own[: -self.keep_runs]:
                self.delete_run(old)

    def load_run(self, run_id: object) -> dict:
        if not isinstance(run_id, str) or not RUN_ID.match(run_id):
            raise ConfigError("no run has that identifier")
        if run_id in self.memory:
            return self.memory[run_id]
        try:
            if self.directory is None:
                raise OSError
            run = json.loads((self.directory / f"{run_id}.json").read_text(encoding="utf-8"))
            if not isinstance(run, dict) or not isinstance(run.get("points"), list):
                raise ValueError
        except (OSError, ValueError) as failure:
            raise ConfigError("no run has that identifier") from failure
        return run

    def delete_run(self, run_id: object) -> None:
        self.load_run(run_id)
        self.memory.pop(run_id, None)
        if self.directory is not None:
            (self.directory / f"{run_id}.json").unlink(missing_ok=True)

    def last_started(self, name: str) -> float | None:
        prefix = slug(name) + "-"
        for run_id in reversed(self.run_ids()):
            if run_id.startswith(prefix):
                try:
                    run = self.load_run(run_id)
                except ConfigError:
                    continue
                if run.get("campaign") == name:
                    return run.get("started")
        return None

    def summaries(self) -> list[dict]:
        out = []
        for run_id in self.run_ids():
            try:
                run = self.load_run(run_id)
            except ConfigError:
                continue
            out.append({key: run.get(key) for key in ("id", "campaign", "started_utc", "status", "origin", "simulated")}
                       | {"points": len(run["points"])})
        return out


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def _power_mean(values: list[float]) -> float | None:
    return round(10.0 * math.log10(sum(10.0 ** (v / 10.0) for v in values) / len(values)), 2) if values else None


def point_figures(point: dict, results: list[dict], errors: list[str]) -> dict:
    """One line of a run from the reports of the blocks taken at one frequency."""
    def of(*path: str) -> list:
        found = []
        for result in results:
            value: object = result
            for key in path:
                value = value.get(key) if isinstance(value, dict) else None
            if value is not None:
                found.append(value)
        return found

    verdicts = of("fm", "mask", "passed")
    names, programmes = of("fm", "rds", "ps"), of("fm", "rds", "pi")
    peaks, widths = of("fm", "peak_deviation_hz"), of("channel", "occupied_bandwidth_hz")
    status = of("fm", "status")
    dab = of("dab", "status")
    return {
        "frequency_hz": point["frequency_hz"],
        "label": point["label"],
        "blocks": len(results),
        "power_dbfs": _power_mean(of("channel", "power_dbfs")),
        "power_dbm": _power_mean(of("channel", "power_dbm")),
        "snr_db": _mean(of("channel", "snr_estimate_db")),
        "occupied_bandwidth_hz": max(widths) if widths else None,
        "overload": any(of("overload")),
        "fm_status": status[-1] if status else None,
        "peak_deviation_hz": round(max(peaks)) if peaks else None,
        "pilot_deviation_hz": _mean(of("fm", "pilot_deviation_hz")),
        "mpx_power_dbr": _power_mean(of("fm", "mpx_power_dbr")),
        "rds_pi": programmes[-1] if programmes else None,
        "rds_ps": names[-1] if names else None,
        "dab_status": dab[-1] if dab else None,
        "mer_db": _mean(of("dab", "mer_db")),
        "fm_mask_passed": None if not verdicts else all(verdicts),
        "error": errors[-1] if errors else None,
    }


class Job:
    """One run under way: it measures one point at each call of `step`, so that whoever drives it can go on between them."""

    def __init__(self, campaign: dict, run_id: str, when: float) -> None:
        self.campaign = campaign
        self.index = 0
        self.run: dict = {
            "id": run_id, "campaign": campaign["name"], "started": when,
            "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)), "finished_utc": None, "status": "running",
            "level_unit": "dBFS", "calibrated": False, "calibration_profile": None, "origin": None, "simulated": None,
            "conditions": None, "points": [],
        }

    @property
    def done(self) -> bool:
        return self.index >= len(self.campaign["frequencies"])

    def step(self, config_of: Callable[[int], ReceiverConfig], capture: Callable[[ReceiverConfig], IqBlock],
             measure: Callable[[ReceiverConfig, IqBlock, int], tuple[dict, str | None]]) -> None:
        """`measure(config, block, number)` gives the report of a block and the calibration profile that holds for it."""
        point = self.campaign["frequencies"][self.index]
        results, errors = [], []
        try:
            config = config_of(point["frequency_hz"])
            for number in range(self.campaign["blocks"]):
                try:
                    block = capture(config)
                    result, profile = measure(config, block, number)
                except (MeasureError, ConfigError) as failure:
                    errors.append(str(failure))
                    continue
                results.append(result)
                self.run["origin"], self.run["simulated"] = block.origin, block.simulated
                if profile is not None:
                    self.run["calibration_profile"], self.run["calibrated"] = profile, True
                if self.run["conditions"] is None:
                    self.run["conditions"] = {key: getattr(config, key) for key in CONDITION_KEYS}
        except (MeasureError, ConfigError) as failure:
            errors.append(str(failure))
        self.run["points"].append(point_figures(point, results, errors))
        self.index += 1

    def finish(self, when: float) -> dict:
        self.run["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when))
        failed = any(p["blocks"] == 0 for p in self.run["points"])
        self.run["status"] = "partial" if failed or not self.done else "done"
        return self.run


def compare(before: dict, after: dict) -> dict:
    """What changed from one run to another, point by point. Levels are only subtracted when both runs were taken with the
    same receiver settings; dBm only when both have it."""
    reasons = []
    if before.get("origin") != after.get("origin"):
        reasons.append("origin")
    first, second = before.get("conditions") or {}, after.get("conditions") or {}
    reasons += [key for key in CONDITION_KEYS if first.get(key) != second.get(key)]
    old = {p["frequency_hz"]: p for p in before["points"]}
    new = {p["frequency_hz"]: p for p in after["points"]}

    def present(point: dict | None) -> bool | None:
        if point is None or point.get("snr_db") is None:
            return None
        return point["snr_db"] >= PRESENT_SNR_DB

    rows = []
    for frequency in sorted(set(old) | set(new)):
        a, b = old.get(frequency), new.get(frequency)
        was, is_now = present(a), present(b)
        if a is None:
            state = "only_after"
        elif b is None:
            state = "only_before"
        elif was is False and is_now:
            state = "appeared"
        elif was and is_now is False:
            state = "gone"
        else:
            state = "both"
        deltas = {}
        for key in COMPARED_KEYS:
            x, y = (a or {}).get(key), (b or {}).get(key)
            blocked = key in LEVEL_KEYS and bool(reasons)
            deltas[key] = None if x is None or y is None or blocked else round(y - x, 2)
        rows.append({"frequency_hz": frequency, "label": (b or a)["label"], "state": state,
                     "before": a, "after": b, "delta": deltas,
                     "rds_ps_changed": bool(a and b and a.get("rds_ps") != b.get("rds_ps"))})
    head = ("id", "campaign", "started_utc", "origin", "simulated", "calibrated", "calibration_profile")
    return {"before": {k: before.get(k) for k in head}, "after": {k: after.get(k) for k in head},
            "levels_comparable": not reasons, "differences": reasons, "points": rows}
