# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/mask.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The out-of-band spectrum mask of EN 300 401 clause 15.4, figure 66, on a recording.

The mask compares the power in any 4 kHz band with the total power of the block. A recording only shows the band it
holds, and the noise and the filters of the receiver are part of what is measured: levels are relative and uncalibrated.
"""
from __future__ import annotations

from ..spectrum import Spectrum, db

BAND_HZ = 4000.0
HALF_BLOCK_HZ = 768_000.0
#: (offset from the centre in Hz, limit in dB) of the break points; flat beyond the last one.
MASKS = {
    "critical_area": ((770_000.0, -26.0), (970_000.0, -71.0), (1_750_000.0, -106.0)),
    "other_cases": ((970_000.0, -26.0), (970_000.0, -56.0), (3_000_000.0, -106.0)),
}


def limit_db(points: tuple[tuple[float, float], ...], offset_hz: float) -> float | None:
    """The limit at this distance from the centre; None inside the block, where the mask says nothing."""
    offset = abs(offset_hz)
    if offset < points[0][0]:
        return None
    for (low, above), (high, below) in zip(points, points[1:]):
        if offset < high:
            return above if high == low else above + (below - above) * (offset - low) / (high - low)
    return points[-1][1]


#: Most points of the curve given for drawing; each is the strongest 4 kHz of its stretch.
TRACE_POINTS = 301


def trace(bands: list[tuple[float, float]], points: int = TRACE_POINTS) -> dict:
    step = max(1, -(-len(bands) // points))
    picked = [max(bands[at:at + step], key=lambda band: band[1]) for at in range(0, len(bands), step)]
    return {"offset_hz": [round(f) for f, _ in picked], "level_db": [round(max(level, -200.0), 2) for _, level in picked]}


def mask_report(spectrum: Spectrum, center_offset_hz: float, with_trace: bool = True) -> dict:
    """Margin (limit minus level, negative when the mask is exceeded) against both masks of the recording's own band.

    `center_offset_hz` is where the centre of the multiplex falls, from the tuned frequency.
    """
    bins = [(spectrum.first_offset_hz + i * spectrum.bin_hz - center_offset_hz, p / spectrum.enbw_bins)
            for i, p in enumerate(spectrum.power)]
    total = sum(p for f, p in bins if abs(f) <= HALF_BLOCK_HZ)
    if total <= 0.0:
        return {"status": "no_power"}
    width = max(1, round(BAND_HZ / spectrum.bin_hz))
    bands = []
    for at in range(0, len(bins) - width + 1):
        part = bins[at:at + width]
        centre = (part[0][0] + part[-1][0]) / 2.0
        bands.append((centre, db(sum(p for _, p in part) / total)))
    out: dict = {"status": "ok", "measurement_band_hz": width * spectrum.bin_hz,
                 "checked_up_to_offset_hz": max((abs(f) for f, _ in bands), default=0.0), "masks": {},
                "limits": {name: [list(point) for point in points] for name, points in MASKS.items()}}
    if with_trace:
        out["trace"] = trace(bands)
    for name, points in MASKS.items():
        judged = [(limit_db(points, f) - level, f, level) for f, level in bands if limit_db(points, f) is not None]
        if not judged:
            out["masks"][name] = {"passed": None, "worst_margin_db": None, "worst_offset_hz": None, "level_db": None}
            continue
        margin, offset, level = min(judged)
        out["masks"][name] = {"passed": margin >= 0.0, "worst_margin_db": round(margin, 2), "worst_offset_hz": offset,
                              "level_db": round(level, 2)}
    return out
