# =============================================================================
# SYNWAVE - python/synwave_analyzer/quality.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Distortion of the demodulated audio and the emission mask of an FM transmitter, from a received block.

Both are read through the receiver that took the block: its noise, filters and non-linearity are part of the figure. The
levels are relative and uncalibrated, and a verdict here is a check on the bench, never a certification.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from .filters import decimate_array, lowpass
from .spectrum import db, power_spectrum

#: Audio kept after the composite: 15 kHz of programme, below the 19 kHz pilot.
AUDIO_CUTOFF_HZ = 16_000.0
AUDIO_HIGH_HZ = 15_000.0
AUDIO_LOW_HZ = 30.0
#: A tone is looked for here, so that at least its second harmonic fits below AUDIO_HIGH_HZ.
TONE_HZ = (50.0, 7_500.0)
#: Share of the audio power a tone has to hold: with less, this is programme and a distortion figure would mean nothing.
TONE_SHARE = 0.9
#: Peak deviation below which there is no test tone to speak of.
MIN_TONE_DEVIATION_HZ = 1_000.0
MAX_HARMONIC = 10
#: Half width of a tone in bins, for the 4-term Blackman-Harris window.
LOBE = 5


def _window(n: int) -> np.ndarray:
    turn = 2.0 * math.pi * np.arange(n) / n
    return 0.35875 - 0.48829 * np.cos(turn) + 0.14128 * np.cos(2 * turn) - 0.01168 * np.cos(3 * turn)


def audio_report(mpx: Sequence[float], sample_rate_hz: float, deemphasis_us: float) -> dict:
    """THD of a test tone in the mono audio (L+R) of the composite, after de-emphasis.

    {"status": "ok", ...} or why there is no figure: "no_tone" for programme or silence, "block_too_short".
    """
    factor = max(1, int(sample_rate_hz // 48_000))
    audio = decimate_array(np.asarray(mpx, dtype=np.float64), lowpass(AUDIO_CUTOFF_HZ, sample_rate_hz, 48 * factor + 17), factor)
    rate = sample_rate_hz / factor
    if len(audio) < 4096:
        return {"status": "block_too_short"}
    n = 1 << (len(audio).bit_length() - 1)
    window = _window(n)
    values = audio[:n] - audio[:n].mean()
    # Mean square of each bin: the bins of a tone add up to its mean square.
    raw = 2.0 * np.abs(np.fft.rfft(values * window)) ** 2 / (n * float((window**2).sum()))
    bin_hz = rate / n
    frequencies = np.arange(len(raw)) * bin_hz
    power = raw / (1.0 + (2.0 * math.pi * frequencies * deemphasis_us * 1e-6) ** 2)
    low, high = math.ceil(AUDIO_LOW_HZ / bin_hz), min(len(raw) - 1, math.floor(AUDIO_HIGH_HZ / bin_hz))
    first, last = math.ceil(TONE_HZ[0] / bin_hz), math.floor(TONE_HZ[1] / bin_hz)
    peak = first + int(np.argmax(power[first : last + 1]))

    def lobe(values_: np.ndarray, at: int) -> float:
        return float(values_[max(1, at - LOBE) : at + LOBE + 1].sum())

    tone = lobe(power, peak)
    total = float(power[low : high + 1].sum())
    deviation = math.sqrt(2.0 * lobe(raw, peak))
    if deviation < MIN_TONE_DEVIATION_HZ or total <= 0.0 or tone / total < TONE_SHARE:
        return {"status": "no_tone"}
    weights = power[peak - 1 : peak + 2]
    centre = (peak - 1 + float((weights * np.arange(3)).sum() / weights.sum())) * bin_hz
    floor = float(np.median(raw[low : high + 1])) / math.log(2.0)
    harmonics, found = 0.0, 0
    for order in range(2, MAX_HARMONIC + 1):
        at = round(order * centre / bin_hz)
        if at + LOBE > high:
            break
        # The harmonic is the strongest bin near where it is due; the noise under its lobe is taken out.
        best = at - 2 + int(np.argmax(power[at - 2 : at + 3]))
        noise = floor * (2 * LOBE + 1) / (1.0 + (2.0 * math.pi * best * bin_hz * deemphasis_us * 1e-6) ** 2)
        harmonics += max(0.0, lobe(power, best) - noise)
        found += 1
    if not found:
        return {"status": "no_tone"}
    ratio = math.sqrt(harmonics / tone)
    residue = max(total - tone, 0.0)
    return {
        "status": "ok",
        "tone_hz": round(centre, 1),
        "tone_deviation_hz": round(deviation),
        "thd_percent": round(100.0 * ratio, 3),
        "thd_db": round(20.0 * math.log10(max(ratio, 1e-6)), 1),
        "thd_n_percent": round(100.0 * math.sqrt(residue / tone), 3),
        "harmonics": found,
        "deemphasis_us": deemphasis_us,
    }


#: FCC 47 CFR 73.317: (name, from, to in hertz from the carrier, limit in dB under the unmodulated carrier).
FM_MASK = (("120_to_240_khz", 120_000.0, 240_000.0, -25.0), ("240_to_600_khz", 240_000.0, 600_000.0, -35.0),
           ("beyond_600_khz", 600_000.0, math.inf, -80.0))
#: A level has to stand this far above the floor of the receiver to count, either way.
FLOOR_MARGIN_DB = 6.0
#: Bins around the tuned frequency left out: the spike of a direct-conversion receiver.
SPIKE_BINS = 3


def fm_mask_report(samples: Sequence[complex], sample_rate_hz: float, offset_hz: float) -> dict:
    """The mask of 47 CFR 73.317 around a carrier `offset_hz` from the tuned frequency.

    The unmodulated carrier of an FM transmitter has the total power of the channel. A zone whose limit lies under the
    noise of the receiver, or outside the recording, gets no verdict (null): it is never counted as passed.
    """
    size = 1 << max(8, math.ceil(math.log2(sample_rate_hz / 1000.0)))
    if len(samples) < size * 8:
        return {"status": "block_too_short"}
    spectrum = power_spectrum(samples, sample_rate_hz, size, 256)
    power = np.asarray(spectrum.power) / spectrum.enbw_bins
    frequencies = spectrum.first_offset_hz + np.arange(len(power)) * spectrum.bin_hz
    carrier = float(power[np.abs(frequencies - offset_hz) <= FM_MASK[0][1]].sum())
    if carrier <= 0.0:
        return {"status": "no_power"}
    width = 3
    levels = np.convolve(power, np.ones(width), "valid") / carrier
    centres = frequencies[1:-1]
    keep = np.abs(centres) > SPIKE_BINS * spectrum.bin_hz
    levels, offsets = levels[keep], centres[keep] - offset_hz
    outer = levels[np.abs(offsets) > FM_MASK[0][1]]
    if not len(outer):
        return {"status": "recording_too_narrow"}
    floor = db(float(np.percentile(outer, 10)))
    level_db = 10.0 * np.log10(np.maximum(levels, 1e-20))
    zones = []
    for name, low, high, limit in FM_MASK:
        inside = (np.abs(offsets) > low) & (np.abs(offsets) <= high)
        zone = {"zone": name, "limit_db": limit, "passed": None, "worst_margin_db": None, "worst_offset_hz": None, "reason": None}
        zones.append(zone)
        if not inside.any():
            zone["reason"] = "outside_recording"
            continue
        part, where = level_db[inside], offsets[inside]
        worst = int(np.argmax(part))
        over = bool(part[worst] > limit and part[worst] > floor + FLOOR_MARGIN_DB)
        if over or limit >= floor + FLOOR_MARGIN_DB:
            zone.update(passed=not over, worst_margin_db=round(limit - float(part[worst]), 2), worst_offset_hz=round(float(where[worst])))
        else:
            zone["reason"] = "below_receiver_noise"
    verdicts = [zone["passed"] for zone in zones]
    passed = False if False in verdicts else True if verdicts[0] and verdicts[1] else None
    margins = [zone["worst_margin_db"] for zone in zones if zone["worst_margin_db"] is not None]
    # The curve for drawing: the strongest level of each stretch, against the unmodulated carrier.
    step = max(1, -(-len(offsets) // 301))
    drawn = [at + int(np.argmax(level_db[at:at + step])) for at in range(0, len(offsets), step)]
    return {
        "status": "ok",
        "mask": "fcc_73_317",
        "limits": [[low, None if math.isinf(high) else high, limit] for _, low, high, limit in FM_MASK],
        "trace": {"offset_hz": [round(float(offsets[at])) for at in drawn], "level_db": [round(float(level_db[at]), 2) for at in drawn]},
        "passed": passed,
        "worst_margin_db": min(margins, default=None),
        "floor_db": round(floor, 1),
        "measurement_band_hz": round(spectrum.enbw_bins * spectrum.bin_hz),
        "checked_up_to_offset_hz": round(float(np.abs(offsets).max())),
        "zones": zones,
    }
