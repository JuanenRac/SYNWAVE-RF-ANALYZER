# =============================================================================
# SYNWAVE - python/synwave_analyzer/synth.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Synthetic samples: one tone with harmonics and noise, repeatable from a seed. No hardware is read."""
from __future__ import annotations

import math
import random
from collections.abc import Sequence

from .config import AnalyzerConfig


def db_to_ratio(db: float) -> float:
    return 10.0 ** (db / 20.0)


def synthesize(
    config: AnalyzerConfig,
    frequency_hz: float,
    level_dbfs: float,
    *,
    harmonics_dbc: Sequence[float] = (),
    noise_rms: float = 0.0,
    phase: float = 0.0,
    seed: int = 1,
    length: int | None = None,
) -> list[float]:
    """A block of samples.

    level_dbfs is the peak amplitude of the fundamental against full scale; harmonics_dbc[0] is the second
    harmonic, in dB below (negative) the fundamental; noise_rms is white Gaussian noise in units of full scale.
    """
    count = config.block_size if length is None else length
    amplitude = config.full_scale_amplitude * db_to_ratio(level_dbfs)
    rate = config.sample_rate_hz
    tones = [(frequency_hz, amplitude, phase)]
    for order, dbc in enumerate(harmonics_dbc, start=2):
        tones.append((frequency_hz * order, amplitude * db_to_ratio(dbc), phase * order))
    generator = random.Random(seed)
    sigma = noise_rms * config.full_scale_amplitude
    samples = []
    for n in range(count):
        value = sum(a * math.sin(2.0 * math.pi * f * n / rate + p) for f, a, p in tones)
        if sigma:
            value += generator.gauss(0.0, sigma)
        samples.append(value)
    return samples
