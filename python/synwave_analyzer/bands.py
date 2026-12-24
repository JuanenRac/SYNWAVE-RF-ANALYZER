# =============================================================================
# SYNWAVE - python/synwave_analyzer/bands.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Names of the frequency bands a receiver shows, used to label spectra and signals.

A short list for orientation, after the allocations usual in ITU Region 1. It is not a licence table: check the national
allocation before drawing any conclusion from a label.
"""
from __future__ import annotations

#: (name, lowest, highest) in hertz, in rising order.
BANDS: tuple[tuple[str, float, float], ...] = (
    ("fm_broadcast", 87_500_000.0, 108_000_000.0),
    ("air_band", 108_000_000.0, 137_000_000.0),
    ("amateur_2m", 144_000_000.0, 146_000_000.0),
    ("marine_vhf", 156_000_000.0, 162_050_000.0),
    ("dab_band_iii", 174_000_000.0, 240_000_000.0),
    ("amateur_70cm", 430_000_000.0, 440_000_000.0),
    ("pmr446", 446_000_000.0, 446_200_000.0),
    ("uhf_tv", 470_000_000.0, 694_000_000.0),
    ("srd_868", 863_000_000.0, 870_000_000.0),
)


def name_of(frequency_hz: float) -> str | None:
    return next((name for name, low, high in BANDS if low <= frequency_hz <= high), None)


def within(low_hz: float, high_hz: float) -> list[dict]:
    """The bands that show between two frequencies, each cut to that range."""
    return [{"name": name, "start_hz": round(max(low, low_hz)), "stop_hz": round(min(high, high_hz))}
            for name, low, high in BANDS if low < high_hz and high > low_hz]
