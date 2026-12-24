# =============================================================================
# SYNWAVE - python/synwave_analyzer/spectrum.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Averaged power spectrum and waterfall of complex samples, and the figures of the channel around one frequency.

Every level is in dB relative to the full scale of the receiver (dBFS): relative and uncalibrated, never dBm.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass

import numpy as np

from .measure import MeasureError, hann

FLOOR_DB = -200.0


def db(power: float) -> float:
    return 10.0 * math.log10(power) if power > 1e-20 else FLOOR_DB


@dataclass(frozen=True)
class Spectrum:
    """Bins in rising frequency. `power` is the mean square that falls in each bin, so bins add up to channel power."""

    first_offset_hz: float
    bin_hz: float
    power: list[float]
    #: Equivalent noise bandwidth of the window, in bins: a sum over bins divides by it.
    enbw_bins: float
    averages: int

    @property
    def levels_dbfs(self) -> list[float]:
        return [db(p) for p in self.power]


def power_spectrum(samples: Sequence[complex], sample_rate_hz: float, size: int = 1024, max_averages: int = 64) -> Spectrum:
    """Welch average over blocks spread evenly along the samples. A full-scale carrier on a bin reads 0 dB."""
    if size < 64 or size & (size - 1):
        raise MeasureError("the FFT size has to be a power of two, 64 or more")
    if max_averages < 1 or not sample_rate_hz > 0:
        raise MeasureError("the sample rate and the number of averages have to be positive")
    count = min(max_averages, len(samples) // size)
    if count < 1:
        raise MeasureError(f"at least {size} samples are needed")
    window = hann(size)
    total = sum(window)
    stride = (len(samples) - size) // max(1, count - 1) if count > 1 else 0
    values = np.asarray(samples, dtype=np.complex128)
    weights = np.asarray(window)
    acc = np.zeros(size)
    for index in range(count):
        start = index * stride
        out = np.fft.fft(values[start : start + size] * weights)
        acc += out.real * out.real + out.imag * out.imag
    scale = 1.0 / (count * total * total)
    half = size // 2
    power = (np.roll(acc, -half) * scale).tolist()
    enbw = size * sum(w * w for w in window) / (total * total)
    return Spectrum(-half * sample_rate_hz / size, sample_rate_hz / size, power, enbw, count)


def waterfall(samples: Sequence[complex], sample_rate_hz: float, rows: int, size: int = 1024, max_averages: int = 8) -> list[Spectrum]:
    """The block cut in `rows` equal slices in time, oldest first, each with its own averaged spectrum."""
    if rows < 1:
        raise MeasureError("at least one row is needed")
    length = len(samples) // rows
    if length < size:
        raise MeasureError(f"at least {size * rows} samples are needed")
    return [power_spectrum(samples[i * length : (i + 1) * length], sample_rate_hz, size, max_averages) for i in range(rows)]


@dataclass(frozen=True)
class Channel:
    #: Power inside the channel, relative and uncalibrated.
    power_dbfs: float
    #: Strongest bin of the channel, from its centre.
    peak_offset_hz: float
    peak_dbfs: float
    #: Width that holds 99 % of the channel power.
    occupied_bandwidth_hz: float
    #: Median bin of the whole spectrum: an estimate of the floor, not a noise measurement.
    floor_dbfs_per_bin: float
    #: Power of the channel over the floor found outside it. An estimate: None when the channel does not stand out, or when
    #: the channel leaves too little of the recording outside to read a floor.
    snr_estimate_db: float | None = None
    #: Power of the band of the same width just below and above, against the channel. None outside the recording.
    adjacent_lower_db: float | None = None
    adjacent_upper_db: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def channel(spectrum: Spectrum, offset_hz: float, width_hz: float) -> Channel:
    """Figures of the band of `width_hz` centred `offset_hz` from the tuned frequency."""
    low, high = offset_hz - width_hz / 2.0, offset_hz + width_hz / 2.0
    bins = [(spectrum.first_offset_hz + k * spectrum.bin_hz, p) for k, p in enumerate(spectrum.power)]
    inside = [(f, p) for f, p in bins if low <= f <= high]
    if not width_hz > 0 or not inside:
        raise MeasureError("the channel holds no bin of the spectrum")
    total = sum(p for _, p in inside)
    peak_hz, peak = max(inside, key=lambda item: item[1])
    edges = []
    for items in (inside, inside[::-1]):
        running = 0.0
        for f, p in items:
            running += p
            if running > 0.005 * total:
                break
        edges.append(f)
    ordered = sorted(spectrum.power)
    outside = sorted(p for f, p in bins if not low <= f <= high)
    snr = None
    if len(outside) >= 16:
        noise = outside[len(outside) // 2] * len(inside)
        if noise > 0 and total - noise > 0.1 * noise:
            snr = db((total - noise) / noise)
    adjacent = []
    for side in (-1, 1):
        low_a, high_a = low + side * width_hz, high + side * width_hz
        covered = spectrum.first_offset_hz <= low_a and high_a <= spectrum.first_offset_hz + len(spectrum.power) * spectrum.bin_hz
        other = sum(p for f, p in bins if low_a < f < high_a) if covered else None
        adjacent.append(None if other is None or total <= 0 else db(other / total))
    return Channel(
        adjacent_lower_db=adjacent[0],
        adjacent_upper_db=adjacent[1],
        snr_estimate_db=snr,
        power_dbfs=db(total / spectrum.enbw_bins),
        peak_offset_hz=peak_hz - offset_hz,
        peak_dbfs=db(peak),
        occupied_bandwidth_hz=(edges[1] - edges[0] + spectrum.bin_hz) if total > 0 else 0.0,
        floor_dbfs_per_bin=db(ordered[len(ordered) // 2]),
    )
