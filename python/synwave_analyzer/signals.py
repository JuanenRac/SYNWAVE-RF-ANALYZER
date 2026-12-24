# =============================================================================
# SYNWAVE - python/synwave_analyzer/signals.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Lists what stands out of the floor of a spectrum, and names the broadcast band and DAB block it falls in.

It finds energy, not stations: a spur of the receiver is listed like anything else. Levels are relative and uncalibrated.
"""
from __future__ import annotations

from .spectrum import db

#: Centre of each block of band III, in kHz.
DAB_BLOCKS_KHZ = {
    "5A": 174928, "5B": 176640, "5C": 178352, "5D": 180064, "6A": 181936, "6B": 183648, "6C": 185360, "6D": 187072,
    "7A": 188928, "7B": 190640, "7C": 192352, "7D": 194064, "8A": 195936, "8B": 197648, "8C": 199360, "8D": 201072,
    "9A": 202928, "9B": 204640, "9C": 206352, "9D": 208064, "10A": 209936, "10N": 210096, "10B": 211648, "10C": 213360,
    "10D": 215072, "11A": 216928, "11N": 217088, "11B": 218640, "11C": 220352, "11D": 222064, "12A": 223936, "12N": 224096,
    "12B": 225648, "12C": 227360, "12D": 229072, "13A": 230784, "13B": 232496, "13C": 234208, "13D": 235776,
    "13E": 237488, "13F": 239200,
}
BANDS = (("fm_broadcast", 87_500_000.0, 108_000_000.0), ("dab_band_iii", 174_000_000.0, 240_000_000.0))
#: Stretches closer than this are one signal.
MERGE_GAP_HZ = 10_000.0
MAX_SIGNALS = 64


def band_of(frequency_hz: float) -> tuple[str | None, str | None]:
    """(band, DAB block) of a frequency; None for what is not known."""
    band = next((name for name, low, high in BANDS if low <= frequency_hz <= high), None)
    block = None
    if band == "dab_band_iii":
        name, centre = min(DAB_BLOCKS_KHZ.items(), key=lambda item: abs(item[1] * 1000.0 - frequency_hz))
        block = name if abs(centre * 1000.0 - frequency_hz) <= 80_000.0 else None
    return band, block


def floor_of(power: list[float]) -> float:
    """The level a fifth of the bins stay under: still noise when one wide signal fills most of the recording."""
    return sorted(power)[len(power) // 5]


def detect(first_hz: float, bin_hz: float, power: list[float], enbw_bins: float, threshold_db: float,
           min_width_hz: float, absolute: bool = True) -> list[dict]:
    """The strongest signals, in rising frequency. With `absolute` False `first_hz` is only an offset: no band is named."""
    if not power:
        return []
    floor = floor_of(power)
    limit = max(floor, 1e-20) * 10.0 ** (threshold_db / 10.0)
    runs: list[list[int]] = []
    for index, value in enumerate(power):
        if value <= limit:
            continue
        if runs and (index - runs[-1][1] - 1) * bin_hz <= MERGE_GAP_HZ:
            runs[-1][1] = index
        else:
            runs.append([index, index])
    found = []
    for first, last in runs:
        width = (last - first + 1) * bin_hz
        if width < min_width_hz:
            continue
        part = power[first:last + 1]
        total = sum(part)
        centre = first_hz + bin_hz * sum((first + i) * p for i, p in enumerate(part)) / total
        middle = first_hz + bin_hz * (first + last) / 2.0
        band, block = band_of(middle) if absolute else (None, None)
        noise = floor * len(part)
        found.append({
            "frequency_hz" if absolute else "offset_hz": round(centre),
            "width_hz": round(width),
            "power_dbfs": round(db(total / enbw_bins), 2),
            "peak_dbfs": round(db(max(part)), 2),
            "snr_estimate_db": round(db((total - noise) / noise), 2) if noise > 0 else None,
            "band": band,
            "dab_block": block,
            # A signal cut by the end of the recording is wider than what is said.
            "partial": first == 0 or last == len(power) - 1,
        })
    strongest = sorted(found, key=lambda s: s["power_dbfs"], reverse=True)[:MAX_SIGNALS]
    return sorted(strongest, key=lambda s: s["frequency_hz" if absolute else "offset_hz"])
