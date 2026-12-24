# =============================================================================
# SYNWAVE - python/synwave_analyzer/fm_report.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""FM figures of one received block: channel filter, carrier check, composite, its spectrum and RDS.

Levels are relative and uncalibrated. Without a carrier there are no FM figures: noise is never read as a station.
"""
from __future__ import annotations

import cmath
import math

from .filters import decimate, lowpass
from .fm import MIN_SAMPLE_RATE_HZ, analyse, demodulate
from .measure import fft, hann
from .rds import RdsData, find_groups, recover_bits

BAND_HZ = (87_400_000.0, 108_100_000.0)
#: Spread of the envelope over its mean: near 0 for a strong FM carrier, about 0.52 for noise alone.
MAX_ENVELOPE_RATIO = 0.3
CHANNEL_CUTOFF_HZ = 120_000.0


def to_channel(samples: list[complex], sample_rate_hz: float, offset_hz: float) -> tuple[list[complex], float]:
    """The channel `offset_hz` from the tuned frequency moved to zero, filtered and decimated to 256 kHz or a little more."""
    factor = max(1, int(sample_rate_hz // MIN_SAMPLE_RATE_HZ))
    if offset_hz:
        step = -2j * math.pi * offset_hz / sample_rate_hz
        samples = [s * cmath.exp(step * i) for i, s in enumerate(samples)]
    if factor > 1:
        samples = decimate(samples, lowpass(CHANNEL_CUTOFF_HZ, sample_rate_hz, 24 * factor + 1), factor)
    return samples, sample_rate_hz / factor


def mpx_spectrum(mpx: list[float], sample_rate_hz: float, size: int = 2048, max_hz: float = 100_000.0, averages: int = 32) -> dict | None:
    """Averaged spectrum of the composite, as the peak deviation in hertz of a tone in each bin."""
    count = min(averages, len(mpx) // size)
    if not count:
        return None
    window = hann(size)
    total = sum(window)
    keep = min(size // 2, int(max_hz * size / sample_rate_hz) + 1)
    acc = [0.0] * keep
    for index in range(count):
        out = fft([v * w for v, w in zip(mpx[index * size : (index + 1) * size], window)])
        for k in range(keep):
            acc[k] += abs(out[k]) ** 2
    return {"bin_hz": sample_rate_hz / size, "deviation_hz": [round(2.0 * math.sqrt(p / count) / total, 1) for p in acc]}


def fm_report(samples: list[complex], sample_rate_hz: float, offset_hz: float, simulated: bool | None, station: RdsData) -> dict:
    """{"status": "ok", ...} or the reason why there is nothing to read. `station` keeps the RDS read between blocks."""
    if sample_rate_hz < MIN_SAMPLE_RATE_HZ:
        return {"status": "sample_rate_too_low"}
    channel, rate = to_channel(samples, sample_rate_hz, offset_hz)
    if len(channel) < 8192:
        return {"status": "block_too_short"}
    envelope = [abs(s) for s in channel]
    mean = sum(envelope) / len(envelope)
    spread = math.sqrt(sum((e - mean) ** 2 for e in envelope) / len(envelope))
    if mean <= 0.0 or spread / mean > MAX_ENVELOPE_RATIO or min(envelope) == 0.0:
        return {"status": "no_carrier"}
    figures = analyse(channel, rate, simulated=simulated)
    frequency = demodulate(channel, rate)
    mpx = [f - figures.carrier_offset_hz for f in frequency]
    for group in find_groups(recover_bits(mpx, rate)):
        station.add(group)
    return {"status": "ok", **figures.to_dict(), "mpx_spectrum": mpx_spectrum(mpx, rate), "rds": station.to_dict()}
