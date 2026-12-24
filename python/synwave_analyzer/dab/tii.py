# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/tii.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Transmitter identification (TII) of transmission mode I, ETSI EN 300 401 clause 14.8: what a transmitter of a single
frequency network sends in the null symbol to say who it is.

A transmitter has a main identifier (the pattern, 0 to 69: which four of eight carrier groups are on) and a sub identifier
(the comb, 0 to 23: where in each group). Both carriers of a pair take the phase of the phase reference symbol of the first.
The relative delay of each transmitter is read from the phase step between the two carriers of its pairs, 1 kHz apart.
"""
from __future__ import annotations

import cmath
import math
from collections.abc import Sequence

import numpy as np

from .tables import CARRIERS, phase_reference

#: The 70 words of eight bits with four ones, in rising order: the main identifiers. The first bit is the highest.
PATTERNS = tuple(word for word in range(256) if bin(word).count("1") == 4)
COMBS = 24
#: A group of carriers counts as on when it stands this far above the noise of the null symbol (10 dB) ...
ABOVE_NOISE = 10.0
#: ... and no further than this under the strongest group (26 dB).
BELOW_STRONGEST = 400.0
_FIRST_OF_BLOCK = (-768, -384, 1, 385)
_REFERENCE = dict(phase_reference())


def index_of(k: int) -> int:
    """Where carrier `k` is among the 1536 in rising order."""
    return k + CARRIERS // 2 if k < 0 else k + CARRIERS // 2 - 1


def check(main: int, sub: int) -> None:
    if not 0 <= main < len(PATTERNS) or not 0 <= sub < COMBS:
        raise ValueError("a TII identifier is a main id from 0 to 69 and a sub id from 0 to 23")


def groups(sub: int, bit: int) -> list[int]:
    """The first carrier of the four pairs of comb `sub` in group `bit` (0 to 7)."""
    return [first + 2 * sub + 48 * bit for first in _FIRST_OF_BLOCK]


def carriers(main: int, sub: int) -> list[int]:
    """The first carrier of each of the 16 pairs a transmitter sends."""
    check(main, sub)
    return sorted(k for bit in range(8) if PATTERNS[main] >> (7 - bit) & 1 for k in groups(sub, bit))


def symbol(main: int, sub: int) -> dict[int, complex]:
    """{carrier: value} of the TII of one transmitter."""
    out: dict[int, complex] = {}
    for k in carriers(main, sub):
        out[k] = out[k + 1] = _REFERENCE[k]
    return out


def detect(null_carriers: Sequence[complex], advance_us: float = 0.0) -> list[dict]:
    """The transmitters in the 1536 carriers (rising order) of a null symbol, strongest first.

    `advance_us` is how much earlier than the main path the transform window started. A comb with more than four groups on
    holds several patterns that cannot be told apart: it is listed with `main_id` null.
    """
    values = np.asarray(null_carriers, dtype=np.complex128)
    power = np.abs(values) ** 2
    energy = np.array([[sum(power[index_of(k)] + power[index_of(k + 1)] for k in groups(sub, bit)) / 8.0 for bit in range(8)]
                       for sub in range(COMBS)])
    strongest = float(energy.max())
    if strongest <= 0.0:
        return []
    noise = float(np.median(power)) / math.log(2.0)
    threshold = max(noise * ABOVE_NOISE, strongest / BELOW_STRONGEST)
    found = []
    for sub in range(COMBS):
        on = [bit for bit in range(8) if energy[sub][bit] > threshold]
        if len(on) < 4:
            continue
        word = sum(1 << (7 - bit) for bit in on)
        step = sum(values[index_of(k + 1)] * values[index_of(k)].conjugate() for bit in on for k in groups(sub, bit))
        delay = -cmath.phase(complex(step)) / (2.0 * math.pi * 1000.0) * 1e6
        found.append({"main_id": PATTERNS.index(word) if len(on) == 4 else None, "sub_id": sub,
                      "power": float(np.mean([energy[sub][bit] for bit in on])), "delay_us": round(delay - advance_us, 1)})
    found.sort(key=lambda item: -item["power"])
    if found:
        top = found[0]["power"]
        for item in found:
            item["level_db"] = round(10.0 * math.log10(item.pop("power") / top), 1)
    return found
