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


_MASK = (1 << 64) - 1


class PortableNoise:
    """Noise that C++ repeats bit for bit (include/synwave/measure.hpp): splitmix64 for the bits, Box-Muller for the Gaussian."""

    def __init__(self, seed: int) -> None:
        self._state = seed & _MASK

    def next_u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & _MASK
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK
        return z ^ (z >> 31)

    def uniform(self) -> float:
        """In (0, 1): never exactly zero, so the logarithm is always finite."""
        return ((self.next_u64() >> 11) + 0.5) / 9007199254740992.0

    def gauss(self, sigma: float) -> float:
        u1 = self.uniform()
        u2 = self.uniform()
        return sigma * (math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2))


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
    noise_source: str = "python",
) -> list[float]:
    """A block of samples.

    level_dbfs is the peak amplitude of the fundamental against full scale; harmonics_dbc[0] is the second
    harmonic, in dB below (negative) the fundamental; noise_rms is white Gaussian noise in units of full scale.
    noise_source is "python" (the random module) or "portable" (PortableNoise, the same numbers in C++).
    """
    count = config.block_size if length is None else length
    amplitude = config.full_scale_amplitude * db_to_ratio(level_dbfs)
    rate = config.sample_rate_hz
    tones = [(frequency_hz, amplitude, phase)]
    for order, dbc in enumerate(harmonics_dbc, start=2):
        tones.append((frequency_hz * order, amplitude * db_to_ratio(dbc), phase * order))
    if noise_source not in ("python", "portable"):
        raise ValueError("noise_source has to be 'python' or 'portable'")
    portable = noise_source == "portable"
    generator = PortableNoise(seed) if portable else random.Random(seed)
    sigma = noise_rms * config.full_scale_amplitude
    samples = []
    for n in range(count):
        value = sum(a * math.sin(2.0 * math.pi * f * n / rate + p) for f, a, p in tones)
        if sigma:
            value += generator.gauss(sigma) if portable else generator.gauss(0.0, sigma)
        samples.append(value)
    return samples
