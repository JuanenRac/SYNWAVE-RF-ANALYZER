# =============================================================================
# SYNWAVE - python/synwave_analyzer/fm.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""FM demodulation and composite (MPX) figures on complex samples. Only synthetic samples exist today.

The frequency of each sample is the phase step from the one before. From it: carrier offset, peak deviation, the 19 kHz
pilot, the energy of the stereo subcarrier and of the RDS band, and the MPX power against a sine of 19 kHz peak deviation
(ITU-R BS.412, which averages over 60 s: a shorter block says so). No uncertainty is declared for these figures yet, and
measuring never grants permission to transmit.
"""
from __future__ import annotations

import cmath
import math
from collections import deque
from collections.abc import Sequence
from dataclasses import asdict, dataclass

import numpy as np

from .measure import MeasureError, fft, hann

PILOT_HZ = 19000.0
STEREO_BAND_HZ = (23000.0, 53000.0)
RDS_BAND_HZ = (54600.0, 59400.0)
MAX_DEVIATION_HZ = 75000.0
REFERENCE_DEVIATION_HZ = 19000.0
BS412_WINDOW_S = 60.0
#: The pilot is correlated in pieces this long, so a station a few hertz off 19 kHz still reads right.
PILOT_SEGMENT_S = 0.025
#: Below this peak deviation there is no pilot to speak of, and no frequency is given for it.
MIN_PILOT_HZ = 1000.0
MIN_SAMPLE_RATE_HZ = 256000.0
MIN_BLOCK = 4096


@dataclass(frozen=True)
class FmMeasurement:
    carrier_offset_hz: float
    peak_deviation_hz: float
    pilot_deviation_hz: float
    #: RMS deviation inside each band.
    stereo_band_rms_hz: float
    rds_band_rms_hz: float
    mpx_power_dbr: float | None
    duration_s: float
    #: False when the block is shorter than the 60 s over which BS.412 averages.
    bs412_window_complete: bool
    over_deviation: bool
    #: None without a pilot, or with a block too short to tell.
    pilot_frequency_hz: float | None = None
    #: None when nobody knows where the samples came from.
    simulated: bool | None = True

    def to_dict(self) -> dict:
        return asdict(self)


class MpxPowerWindow:
    """MPX power of the latest measured blocks, up to the 60 s over which BS.412 averages.

    A receiver does not hand over blocks without gaps, so this is the mean over what was measured, not over wall-clock time.
    """

    def __init__(self) -> None:
        self.blocks: deque[tuple[float, float]] = deque()

    def add(self, duration_s: float, power_dbr: float | None) -> dict:
        self.blocks.append((duration_s, 0.0 if power_dbr is None else 10.0 ** (power_dbr / 10.0)))
        covered = sum(d for d, _ in self.blocks)
        while len(self.blocks) > 1 and covered - self.blocks[0][0] >= BS412_WINDOW_S:
            covered -= self.blocks.popleft()[0]
        mean = sum(d * p for d, p in self.blocks) / covered
        return {
            "power_dbr": 10.0 * math.log10(mean) if mean > 0.0 else None,
            "covered_s": covered,
            "complete": covered >= BS412_WINDOW_S - 1e-6,
        }


def demodulate(samples: Sequence[complex], sample_rate_hz: float) -> list[float]:
    """Instantaneous frequency in hertz, one value fewer than the samples."""
    if not (math.isfinite(sample_rate_hz) and sample_rate_hz >= MIN_SAMPLE_RATE_HZ):
        raise MeasureError(f"the sample rate has to be at least {MIN_SAMPLE_RATE_HZ:.0f} Hz")
    if len(samples) < 2:
        raise MeasureError("at least two samples are needed")
    values = np.asarray(samples, dtype=np.complex128)
    if not np.all(np.isfinite(values) & (values != 0)):
        raise MeasureError("a sample is zero or not finite: there is no phase to read")
    scale = sample_rate_hz / (2.0 * math.pi)
    return (np.angle(values[1:] * values[:-1].conjugate()) * scale).tolist()


def pilot(mpx: Sequence[float], sample_rate_hz: float) -> tuple[float, float | None]:
    """(peak deviation, frequency) of the 19 kHz pilot."""
    size = min(len(mpx), round(PILOT_SEGMENT_S * sample_rate_hz))
    window = np.asarray(hann(size))
    weight = window.sum()
    step = -2j * math.pi * PILOT_HZ / sample_rate_hz
    count = len(mpx) // size
    pieces = np.asarray(mpx, dtype=np.float64)[: count * size].reshape(count, size)
    carrier = np.exp(step * np.arange(count * size)).reshape(count, size)
    sums = (pieces * window * carrier).sum(axis=1)
    amplitude = float(2.0 * np.abs(sums).sum() / count / weight)
    if amplitude < MIN_PILOT_HZ or count < 2:
        return amplitude, None
    turn = float(np.angle((sums[1:] * sums[:-1].conjugate()).sum()))
    return amplitude, PILOT_HZ + turn * sample_rate_hz / (2.0 * math.pi * size)


def analyse(samples: Sequence[complex], sample_rate_hz: float, *, simulated: bool | None = True) -> FmMeasurement:
    frequency = demodulate(samples, sample_rate_hz)
    if len(frequency) < MIN_BLOCK:
        raise MeasureError(f"at least {MIN_BLOCK + 1} samples are needed")
    values = np.asarray(frequency)
    offset = float(values.sum() / len(values))
    mpx = values - offset
    peak = float(np.abs(mpx).max())

    n = 1 << (len(mpx).bit_length() - 1)
    window = hann(n)
    windowed = mpx[:n] * np.asarray(window)
    pilot_deviation, pilot_frequency = pilot(mpx, sample_rate_hz)

    spectrum = np.asarray(fft(windowed))
    norm = n * sum(w * w for w in window)
    bin_hz = sample_rate_hz / n

    def band_rms(low: float, high: float) -> float:
        first, last = math.ceil(low / bin_hz), math.floor(high / bin_hz)
        return math.sqrt(float((2.0 * np.abs(spectrum[first : last + 1]) ** 2 / norm).sum()))

    mean_square = float(np.dot(mpx, mpx) / len(mpx))
    reference = REFERENCE_DEVIATION_HZ ** 2 / 2.0
    duration = len(mpx) / sample_rate_hz
    return FmMeasurement(
        carrier_offset_hz=offset,
        peak_deviation_hz=peak,
        pilot_deviation_hz=pilot_deviation,
        stereo_band_rms_hz=band_rms(*STEREO_BAND_HZ),
        rds_band_rms_hz=band_rms(*RDS_BAND_HZ),
        mpx_power_dbr=10.0 * math.log10(mean_square / reference) if mean_square > 0.0 else None,
        duration_s=duration,
        bs412_window_complete=duration >= BS412_WINDOW_S,
        over_deviation=peak > MAX_DEVIATION_HZ,
        pilot_frequency_hz=pilot_frequency,
        simulated=simulated,
    )


def synthesize_fm(
    sample_rate_hz: float,
    count: int,
    *,
    mono_hz: float = 0.0,
    mono_tone_hz: float = 1000.0,
    difference_hz: float = 0.0,
    difference_tone_hz: float = 1000.0,
    pilot_hz: float = 0.0,
    rds_hz: float = 0.0,
    offset_hz: float = 0.0,
    extra: Sequence[float] | None = None,
) -> list[complex]:
    """Complex samples of an FM carrier at baseband. Each *_hz amplitude is the peak deviation of that part.

    `difference_hz` is the L-R part on the suppressed 38 kHz subcarrier, `rds_hz` a pair of tones around 57 kHz.
    `extra` adds its own deviation to each sample, for instance the RDS signal of rds.waveform.
    """
    out = []
    angle = 0.0
    for i in range(count):
        t = i / sample_rate_hz
        deviation = (
            offset_hz
            + mono_hz * math.sin(2.0 * math.pi * mono_tone_hz * t)
            + difference_hz * math.sin(2.0 * math.pi * difference_tone_hz * t) * math.sin(2.0 * math.pi * 2.0 * PILOT_HZ * t)
            + pilot_hz * math.sin(2.0 * math.pi * PILOT_HZ * t)
            + rds_hz * math.sin(2.0 * math.pi * 1187.5 * t) * math.sin(2.0 * math.pi * 3.0 * PILOT_HZ * t)
        )
        if extra is not None:
            deviation += extra[i]
        angle += 2.0 * math.pi * deviation / sample_rate_hz
        out.append(cmath.exp(1j * angle))
    return out
