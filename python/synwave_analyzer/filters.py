# =============================================================================
# SYNWAVE - python/synwave_analyzer/filters.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Low-pass filter (windowed sinc) and filtering with decimation."""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np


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


def decimate_array(samples: Sequence | np.ndarray, taps: Sequence[float], factor: int) -> np.ndarray:
    """Filter and keep one of every `factor` outputs; only where the filter is wholly inside the block."""
    values, weights = np.asarray(samples), np.asarray(taps, dtype=np.float64)
    if len(values) < len(weights):
        return values[:0]
    return np.lib.stride_tricks.sliding_window_view(values, len(weights))[::factor] @ weights


def decimate(samples: Sequence, taps: Sequence[float], factor: int) -> list:
    """decimate_array as a list."""
    return decimate_array(samples, taps, factor).tolist()
