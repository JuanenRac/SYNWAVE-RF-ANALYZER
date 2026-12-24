# =============================================================================
# SYNWAVE - python/synwave_analyzer/filters.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Low-pass filter (windowed sinc) and filtering with decimation, in plain Python."""
from __future__ import annotations

import math
from collections.abc import Sequence
from operator import mul


def lowpass(cutoff_hz: float, sample_rate_hz: float, count: int) -> list[float]:
    """Hamming-windowed sinc with unit gain at zero frequency; `count` is odd."""
    middle = (count - 1) / 2.0
    ratio = 2.0 * cutoff_hz / sample_rate_hz
    taps = []
    for n in range(count):
        x = n - middle
        ideal = ratio if x == 0 else math.sin(math.pi * ratio * x) / (math.pi * x)
        taps.append(ideal * (0.54 - 0.46 * math.cos(2.0 * math.pi * n / (count - 1))))
    total = sum(taps)
    return [t / total for t in taps]


def decimate(samples: Sequence, taps: Sequence[float], factor: int) -> list:
    """Filter and keep one of every `factor` outputs; only where the filter is wholly inside the block."""
    if samples and isinstance(samples[0], complex):
        # Two passes over plain numbers are several times faster than one over complex ones.
        return list(map(complex, decimate([s.real for s in samples], taps, factor), decimate([s.imag for s in samples], taps, factor)))
    width = len(taps)
    return [sum(map(mul, taps, samples[start : start + width])) for start in range(0, len(samples) - width + 1, factor)]
