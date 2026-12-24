# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/modulator.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Turns ETI(NI) frames into the complex samples of DAB transmission mode I (EN 300 401 clause 14).

The samples go to a file and nowhere else: no radio is opened. Transmitter identification (TII) is not generated.
The time interleaver runs around the whole input, so the recording can be played in a loop.
"""
from __future__ import annotations

import math
import random
from collections.abc import Sequence

from ..measure import MeasureError, fft
from .coding import FIC_PROFILE, bits_of, encode
from .eti import EtiFrame
from .tables import (
    CIF_BITS, CIFS_PER_FRAME, CU_BITS, CARRIERS, GUARD, INTERLEAVING_DELAYS, PRBS, SYMBOLS, TF, TNULL, TS, TU,
    eep_profile, frequency_interleaver, phase_reference,
)

#: RMS of the samples of an OFDM symbol, of full scale: leaves about 13 dB for the peaks.
RMS = 0.22
_POINTS = (complex(1, 1), complex(1, -1), complex(-1, 1), complex(-1, -1))


def _codeword(frame: EtiFrame, position: int) -> list[int]:
    channel = frame.subchannels[position]
    if not channel.tpl & 0x20:
        raise MeasureError("unequal error protection is not modulated, only equal error protection")
    option, level = (channel.tpl >> 2) & 0x07, (channel.tpl & 0x03) + 1
    try:
        return encode(bits_of(channel.data), eep_profile(channel.bitrate_kbps, option, level))
    except ValueError as error:
        raise MeasureError(f"sub-channel {channel.ident}: {error}") from error


def common_frames(frames: Sequence[EtiFrame]) -> list[list[int]]:
    """The CIF of each ETI frame: coded, time interleaved and placed, with the padding of clause 13."""
    shape = [(s.ident, s.start_cu, s.tpl, len(s.data)) for s in frames[0].subchannels]
    if any([(s.ident, s.start_cu, s.tpl, len(s.data)) for s in f.subchannels] != shape for f in frames):
        raise MeasureError("a reconfiguration within the input is not modulated")
    cifs = [list(PRBS) for _ in frames]
    used: set[int] = set()
    for position, (ident, start, _, _) in enumerate(shape):
        words = [_codeword(frame, position) for frame in frames]
        length = len(words[0])
        units = range(start, start + length // CU_BITS)
        if units.stop > CIF_BITS // CU_BITS or used.intersection(units):
            raise MeasureError(f"sub-channel {ident} does not fit in the multiplex")
        used.update(units)
        for r, cif in enumerate(cifs):
            for phase, delay in enumerate(INTERLEAVING_DELAYS):
                source = words[(r - delay) % len(words)]
                cif[start * CU_BITS + phase:start * CU_BITS + length:16] = source[phase::16]
    return cifs


def symbol_bits(frames: Sequence[EtiFrame], cifs: Sequence[Sequence[int]]) -> list[list[int]]:
    """The 3072 bits of the symbols 2 to 76 of one transmission frame, from its four ETI frames (clause 14.4)."""
    fic: list[int] = []
    for frame in frames:
        fic += encode(bits_of(frame.fic), FIC_PROFILE)
    msc = [bit for cif in cifs for bit in cif]
    stream = fic + msc
    return [stream[at:at + 2 * CARRIERS] for at in range(0, len(stream), 2 * CARRIERS)]


def carrier_values(blocks: Sequence[Sequence[int]]) -> list[list[complex]]:
    """z of the symbols 1 to 76: the phase reference, then pi/4-DQPSK with frequency interleaving (14.5 to 14.7).

    Each symbol is a list of TU values in the order of the Fourier transform (negative carriers at the end).
    """
    z = [0j] * TU
    for k, value in phase_reference():
        z[k % TU] = value
    out = [z]
    table = frequency_interleaver()
    half = math.sqrt(0.5)
    for bits in blocks:
        following = [0j] * TU
        for n, k in enumerate(table):
            following[k % TU] = z[k % TU] * _POINTS[bits[n] * 2 + bits[n + CARRIERS]] * half
        z = following
        out.append(z)
    return out


def ofdm(symbols: Sequence[Sequence[complex]], oversample: int = 1, window: int = 64) -> list[complex]:
    """The null symbol and the OFDM symbols of one transmission frame at `oversample` times 2.048 MS/s.

    `window` is the length, at 2.048 MS/s, of the raised cosine that joins one symbol to the next inside the guard
    interval; 0 leaves the rectangular symbols, whose sidelobes do not fit the spectrum mask.
    """
    if oversample not in (1, 2, 4):
        raise MeasureError("the oversampling is 1, 2 or 4")
    if not 0 <= window <= GUARD // 2:
        raise MeasureError(f"the window goes from 0 to {GUARD // 2} samples")
    size, guard, taper = TU * oversample, GUARD * oversample, window * oversample
    ramp = [0.5 - 0.5 * math.cos(math.pi * (i + 0.5) / taper) for i in range(taper)]
    scale = RMS / math.sqrt(CARRIERS)
    out = [0j] * (TF * oversample)
    at = TNULL * oversample
    for z in symbols:
        spectrum = [0j] * size
        spectrum[:TU // 2] = z[:TU // 2]
        spectrum[size - TU // 2:] = z[TU // 2:]
        useful = [value.conjugate() * scale for value in fft([v.conjugate() for v in spectrum])]
        symbol = useful[size - guard:] + useful + useful[:taper]
        for i, w in enumerate(ramp):
            symbol[i] *= w
            symbol[guard + size + i] *= 1.0 - w
        for i, value in enumerate(symbol):
            out[(at + i) % len(out)] += value
        at += guard + size
    return out


def modulate(frames: Sequence[EtiFrame], oversample: int = 1, window: int = 64) -> list[complex]:
    """Whole transmission frames from the ETI frames, starting at the first whose phase is a multiple of four."""
    start = next((i for i, f in enumerate(frames) if f.phase % CIFS_PER_FRAME == 0), None)
    count = 0 if start is None else (len(frames) - start) // CIFS_PER_FRAME
    if not count:
        raise MeasureError("at least four ETI frames from a frame phase that is a multiple of four are needed")
    usable = list(frames[start:start + count * CIFS_PER_FRAME])
    cifs = common_frames(usable)
    out: list[complex] = []
    for first in range(0, len(usable), CIFS_PER_FRAME):
        part = slice(first, first + CIFS_PER_FRAME)
        blocks = symbol_bits(usable[part], cifs[part])
        if len(blocks) != SYMBOLS - 1:
            raise MeasureError("internal: a transmission frame has 75 data symbols")
        out += ofdm(carrier_values(blocks), oversample, window)
    return out


def impair(samples: Sequence[complex], sample_rate_hz: float, snr_db: float | None = None, offset_hz: float = 0.0,
           delay: int = 0, seed: int = 1) -> list[complex]:
    """SIMULATED faults for trying the measurements: a frequency error, a late start and white noise.

    `snr_db` is the signal to noise ratio within the 1.536 MHz of the multiplex.
    """
    out = list(samples)
    if delay:
        out = out[-delay % len(out):] + out[:-delay % len(out)]
    if offset_hz:
        step = 2.0 * math.pi * offset_hz / sample_rate_hz
        out = [v * complex(math.cos(step * n), math.sin(step * n)) for n, v in enumerate(out)]
    if snr_db is not None:
        power = RMS * RMS * 10.0 ** (-snr_db / 10.0) * sample_rate_hz / (CARRIERS * 1000.0)
        sigma = math.sqrt(power / 2.0)
        source = random.Random(seed)
        out = [v + complex(source.gauss(0.0, sigma), source.gauss(0.0, sigma)) for v in out]
    return out


__all__ = ["RMS", "TF", "TS", "carrier_values", "common_frames", "impair", "modulate", "ofdm", "symbol_bits"]
