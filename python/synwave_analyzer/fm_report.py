# =============================================================================
# SYNWAVE - python/synwave_analyzer/fm_report.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""FM figures of one received block: channel filter, carrier check, composite, its spectrum and RDS.

Levels are relative and uncalibrated. Without a carrier there are no FM figures: noise is never read as a station.
"""
from __future__ import annotations

import math

import numpy as np

from .filters import decimate, lowpass
from .fm import MAX_DEVIATION_HZ, MIN_SAMPLE_RATE_HZ, analyse, demodulate
from .measure import hann
from .quality import audio_report, fm_mask_report
from .rds import RdsData, block_errors, find_groups, recover_bits, subcarrier_deviation

BAND_HZ = (87_400_000.0, 108_100_000.0)
#: Spread of the envelope over its mean: near 0 for a strong FM carrier, about 0.52 for noise alone.
MAX_ENVELOPE_RATIO = 0.3
CHANNEL_CUTOFF_HZ = 120_000.0


def to_channel(samples: list[complex], sample_rate_hz: float, offset_hz: float) -> tuple[list[complex], float]:
    """The channel `offset_hz` from the tuned frequency moved to zero, filtered and decimated to 256 kHz or a little more."""
    factor = max(1, int(sample_rate_hz // MIN_SAMPLE_RATE_HZ))
    if offset_hz:
        step = -2j * math.pi * offset_hz / sample_rate_hz
        samples = (np.asarray(samples) * np.exp(step * np.arange(len(samples)))).tolist()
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
    pieces = np.asarray(mpx[: count * size], dtype=np.float64).reshape(count, size) * np.asarray(window)
    acc = (np.abs(np.fft.fft(pieces, axis=1)[:, :keep]) ** 2).sum(axis=0).tolist()
    return {"bin_hz": sample_rate_hz / size, "deviation_hz": [round(2.0 * math.sqrt(p / count) / total, 1) for p in acc]}


def _within(value: float | None, low: float, high: float) -> float | None:
    return value if value is not None and low <= value <= high else None


def telemetry(figures: dict, spectrum: dict | None, rds: dict) -> dict:
    """The `mpx` and `rds` objects of the FM telemetry of SYNWAVE-CORE. What was not measured, or is outside the range of
    the contract, is null. `enabled` is a setting of the transmitter, which a receiver cannot know."""
    levels = None
    if spectrum is not None:
        levels = {
            "start_hz": 0,
            "step_hz": spectrum["bin_hz"],
            # Relative to the 75 kHz of full deviation.
            "level_db": [round(20.0 * math.log10(max(d, 0.001) / MAX_DEVIATION_HZ), 1) for d in spectrum["deviation_hz"]],
        }
    return {
        "mpx": {
            "deviation_peak_hz": _within(figures["peak_deviation_hz"], 0.0, 200_000.0),
            "power_dbr": _within(figures["mpx_power_dbr"], -60.0, 30.0),
            "pilot_deviation_hz": _within(figures["pilot_deviation_hz"], 0.0, 20_000.0),
            "pilot_frequency_hz": _within(figures["pilot_frequency_hz"], 18_000.0, 20_000.0),
            "rds_deviation_hz": _within(figures["rds_deviation_hz"], 0.0, 20_000.0),
            "spectrum": levels,
        },
        "rds": {
            "enabled": None,
            "rt": rds["radiotext"],
            **{key: rds[key] for key in ("pi", "ps", "pty", "tp", "ta", "ms", "ct", "af_hz", "groups_per_second",
                                         "block_error_rate")},
        },
    }


def fm_report(samples: list[complex], sample_rate_hz: float, offset_hz: float, simulated: bool | None, station: RdsData,
              deemphasis_us: float = 50.0, with_mask: bool = True, keep: dict | None = None) -> dict:
    """{"status": "ok", ...} or the reason why there is nothing to read. `station` keeps the RDS read between blocks."""
    if sample_rate_hz < MIN_SAMPLE_RATE_HZ:
        return {"status": "sample_rate_too_low"}
    block = samples
    channel, rate = to_channel(samples, sample_rate_hz, offset_hz)
    if len(channel) < 8192:
        return {"status": "block_too_short"}
    envelope = np.abs(np.asarray(channel))
    mean = float(envelope.sum() / len(envelope))
    spread = math.sqrt(float(((envelope - mean) ** 2).sum()) / len(envelope))
    if mean <= 0.0 or spread / mean > MAX_ENVELOPE_RATIO or float(envelope.min()) == 0.0:
        return {"status": "no_carrier"}
    figures = analyse(channel, rate, simulated=simulated)
    frequency = demodulate(channel, rate)
    mpx = [f - figures.carrier_offset_hz for f in frequency]
    if keep is not None:
        keep.update(mpx=mpx, rate=rate)
    bits = recover_bits(mpx, rate)
    groups = find_groups(bits)
    for group in groups:
        station.add(group)
    bad, blocks = block_errors(bits)
    values = figures.to_dict()
    # Without a group in this block there is nothing that says the band holds RDS.
    values["rds_deviation_hz"] = subcarrier_deviation(mpx, rate) if groups else None
    rds = {
        **station.to_dict(),
        "groups_per_second": round(min(len(groups) / figures.duration_s, 20.0), 2),
        "block_error_rate": round(bad / blocks, 4) if blocks else None,
    }
    spectrum = mpx_spectrum(mpx, rate)
    return {"status": "ok", **values, "mpx_spectrum": spectrum, "rds": rds, "telemetry": telemetry(values, spectrum, rds),
            "audio": audio_report(mpx, rate, deemphasis_us), "mask": fm_mask_report(block, sample_rate_hz, offset_hz) if with_mask else None}
