# =============================================================================
# SYNWAVE - python/synwave_analyzer/measure.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Spectrum, level, frequency and harmonics of a block of samples, with the uncertainty declared.

The input is a list of numbers; where they come from (a synthetic generator or, one day, a coupled sample)
is not this module's business. Power is mean square against the mean square of a full-scale sine.
"""
from __future__ import annotations

import cmath
import math
import statistics
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from operator import add, mul, sub

from .config import AnalyzerConfig

_DB_PER_NEPER = 20.0 / math.log(10.0)  # 8.686 dB per unit of relative amplitude error
_STAT_CAP_DB = 20.0


class MeasureError(ValueError):
    """The block cannot be measured."""


@lru_cache(maxsize=32)
def _twiddles(size: int) -> list[complex]:
    return [cmath.exp(-2j * math.pi * k / size) for k in range(size // 2)]


def fft(values: Sequence[complex]) -> list[complex]:
    """Radix-2 FFT; the length has to be a power of two."""
    n = len(values)
    if n & (n - 1) or n == 0:
        raise MeasureError("the length has to be a power of two")
    out = [complex(values[0])]
    if n > 1:
        order = [0]
        while len(order) < n:
            order = [2 * i for i in order] + [2 * i + 1 for i in order]
        out = [complex(values[i]) for i in order]
    size = 2
    while size <= n:
        half = size // 2
        twiddles = _twiddles(size)
        for start in range(0, n, size):
            middle = start + half
            low = out[start:middle]
            high = list(map(mul, twiddles, out[middle : start + size]))
            out[start:middle] = map(add, low, high)
            out[middle : start + size] = map(sub, low, high)
        size *= 2
    return out


def hann(n: int) -> list[float]:
    return [0.5 - 0.5 * math.cos(2.0 * math.pi * i / n) for i in range(n)]


def to_db(power_ratio: float) -> float:
    return 10.0 * math.log10(power_ratio)


@dataclass(frozen=True)
class Harmonic:
    order: int
    frequency_hz: float
    level_dbc: float
    uncertainty_db: float
    #: False when the band holds little more than noise: the level is then an upper bound.
    significant: bool


@dataclass(frozen=True)
class Measurement:
    frequency_hz: float
    frequency_uncertainty_hz: float
    level_dbfs: float
    level_uncertainty_db: float
    total_power_dbfs: float
    harmonics: list[Harmonic] = field(default_factory=list)
    #: Orders that fall too close to, or beyond, the top of the spectrum.
    harmonics_not_evaluated: list[int] = field(default_factory=list)
    thd_db: float | None = None
    noise_density_dbfs_per_hz: float | None = None
    coverage_factor: float = 2.0
    #: Always true here: the samples are synthetic and nothing was measured on hardware.
    simulated: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


def measure(samples: Sequence[float], config: AnalyzerConfig) -> Measurement:
    n = config.block_size
    if len(samples) != n:
        raise MeasureError(f"a block has {n} samples, not {len(samples)}")
    if any(not math.isfinite(s) for s in samples):
        raise MeasureError("the block holds a value that is not finite")
    full_scale = config.full_scale_amplitude
    half_width = config.main_lobe_half_width_bins
    window = hann(n)
    sum_w2 = sum(w * w for w in window)
    spectrum = fft([s * w for s, w in zip(samples, window)])
    top = n // 2
    # Mean square per bin, one side: the bins of a tone add up to its mean square, amplitude squared over two.
    power = [2.0 * abs(spectrum[k]) ** 2 / (n * sum_w2) for k in range(top)]
    power[0] = 0.0

    def band(centre: int) -> float:
        return sum(power[k] for k in range(max(1, centre - half_width), min(top, centre + half_width + 1)))

    peak = max(range(half_width + 1, top - half_width), key=lambda k: power[k], default=0)
    if peak == 0 or power[peak] <= 0.0:
        raise MeasureError("no tone found")
    magnitude = [math.log(abs(spectrum[k]) + 1e-300) for k in (peak - 1, peak, peak + 1)]
    denominator = magnitude[0] - 2.0 * magnitude[1] + magnitude[2]
    offset = 0.0 if denominator == 0.0 else 0.5 * (magnitude[0] - magnitude[2]) / denominator
    centre_bin = peak + max(-0.5, min(0.5, offset))

    tone_power = band(peak)
    amplitude = math.sqrt(2.0 * tone_power)
    level_dbfs = to_db(amplitude * amplitude / (full_scale * full_scale))
    total_power_dbfs = to_db(sum(s * s for s in samples) / n / (full_scale * full_scale / 2.0))

    taken = set(range(peak - config.noise_exclusion_bins, peak + config.noise_exclusion_bins + 1))
    found: list[tuple[int, int, float]] = []  # order, bin, band power
    skipped: list[int] = []
    for order in range(2, config.harmonics_count + 2):
        expected = order * centre_bin
        if expected > top - 1 - config.harmonic_edge_margin_bins or abs(round(expected) - peak) <= 2 * half_width:
            skipped.append(order)
            continue
        window_bins = range(round(expected) - config.harmonic_search_bins, round(expected) + config.harmonic_search_bins + 1)
        best = max(window_bins, key=lambda k: power[k])
        found.append((order, best, band(best)))
        taken.update(range(best - config.noise_exclusion_bins, best + config.noise_exclusion_bins + 1))

    noise_bins = [k for k in range(config.noise_exclusion_bins + 1, top) if k not in taken]
    # The power of a noise bin is exponential: its median is ln 2 times its mean, and the median does not follow the leakage
    # of a strong tone or the odd spur, which a plain mean would.
    noise_mean = (statistics.median(power[k] for k in noise_bins) / math.log(2.0)) if len(noise_bins) >= config.noise_min_bins else None
    noise_density = None
    if noise_mean is not None and noise_mean > 0.0:
        noise_density = to_db(noise_mean / config.bin_hz / (full_scale * full_scale / 2.0))
    band_noise = (noise_mean or 0.0) * (2 * half_width + 1)

    k = config.coverage_factor
    relative_noise = math.sqrt(band_noise / tone_power)
    level_uncertainty = k * math.hypot(config.level_systematic_db, min(_STAT_CAP_DB, _DB_PER_NEPER * relative_noise))
    frequency = centre_bin * config.bin_hz
    frequency_uncertainty = k * math.sqrt(
        (config.frequency_systematic_bins * config.bin_hz) ** 2
        + (relative_noise * config.bin_hz) ** 2
        + (frequency * config.reference_clock_ppm * 1e-6) ** 2
    )

    harmonics = []
    for order, bin_, harmonic_power in found:
        stat = min(_STAT_CAP_DB, _DB_PER_NEPER * math.sqrt(band_noise / harmonic_power)) if harmonic_power > 0.0 else _STAT_CAP_DB
        harmonics.append(Harmonic(
            order=order,
            frequency_hz=order * frequency,
            level_dbc=to_db(max(harmonic_power, 1e-300) / tone_power),
            uncertainty_db=k * math.sqrt(config.level_systematic_db ** 2 + stat ** 2 + (_DB_PER_NEPER * relative_noise) ** 2),
            significant=harmonic_power > 4.0 * band_noise,
        ))
    thd = to_db(sum(h[2] for h in found) / tone_power) if found else None
    return Measurement(
        frequency_hz=frequency,
        frequency_uncertainty_hz=frequency_uncertainty,
        level_dbfs=level_dbfs,
        level_uncertainty_db=level_uncertainty,
        total_power_dbfs=total_power_dbfs,
        harmonics=harmonics,
        harmonics_not_evaluated=skipped,
        thd_db=thd,
        noise_density_dbfs_per_hz=noise_density,
        coverage_factor=k,
    )
