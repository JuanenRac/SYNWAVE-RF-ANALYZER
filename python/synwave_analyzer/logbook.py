# =============================================================================
# SYNWAVE - python/synwave_analyzer/logbook.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""One CSV line for each measured block, for watching over long periods. Levels are in dBFS; `power_dbm` is filled only while a
calibration profile holds."""
from __future__ import annotations

import csv
import time
from pathlib import Path

COLUMNS = ("time_utc", "simulated", "origin", "frequency_hz", "power_dbfs", "snr_estimate_db", "occupied_bandwidth_hz",
           "clipped_fraction", "signals", "peak_deviation_hz", "pilot_deviation_hz", "mpx_power_dbr", "rds_pi", "rds_ps",
           "mer_db", "dab_snr_db", "mask_margin_db", "error", "thd_percent", "fm_mask_passed", "fm_mask_margin_db",
           "power_dbm", "calibration_profile")


def _cell(value: object) -> object:
    """Empty for what was not measured. A text off the air must not be read as a formula by a spreadsheet."""
    if value is None:
        return ""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def row(when: float, result: dict | None, error: str | None) -> dict:
    result = result or {}
    channel, fm, dab = result.get("channel") or {}, result.get("fm") or {}, result.get("dab") or {}
    rds = fm.get("rds") or {}
    mask = ((dab.get("mask") or {}).get("masks") or {}).get("other_cases") or {}
    values = {
        "time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)),
        "simulated": result.get("simulated"),
        "origin": result.get("origin"),
        "frequency_hz": result.get("frequency_hz"),
        **{key: channel.get(key) for key in ("power_dbfs", "snr_estimate_db", "occupied_bandwidth_hz")},
        "clipped_fraction": result.get("clipped_fraction"),
        "signals": len(result["signals"]) if "signals" in result else None,
        **{key: fm.get(key) for key in ("peak_deviation_hz", "pilot_deviation_hz", "mpx_power_dbr")},
        "rds_pi": rds.get("pi"),
        "rds_ps": rds.get("ps"),
        "mer_db": dab.get("mer_db"),
        "dab_snr_db": dab.get("snr_db"),
        "mask_margin_db": mask.get("worst_margin_db"),
        "error": error,
        "thd_percent": (fm.get("audio") or {}).get("thd_percent"),
        "fm_mask_passed": (fm.get("mask") or {}).get("passed"),
        "fm_mask_margin_db": (fm.get("mask") or {}).get("worst_margin_db"),
        "power_dbm": channel.get("power_dbm"),
        "calibration_profile": result.get("calibration_profile"),
    }
    return {key: _cell(values[key]) for key in COLUMNS}


def append(path: Path | str, when: float, result: dict | None, error: str | None) -> None:
    path = Path(path)
    new = not path.exists() or path.stat().st_size == 0
    # A file written by an older version keeps its own columns: its header stays true for every line.
    columns: list[str] | tuple[str, ...] = COLUMNS
    if not new:
        with path.open(encoding="utf-8", newline="") as handle:
            columns = next(csv.reader(handle), None) or COLUMNS
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, columns, extrasaction="ignore")
        if new:
            writer.writeheader()
        writer.writerow(row(when, result, error))
