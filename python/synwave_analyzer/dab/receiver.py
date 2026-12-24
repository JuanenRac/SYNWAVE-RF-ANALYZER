# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/receiver.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Finds the transmission frames of a recording, demodulates them, and measures MER, occupancy and the FIC.

Steps: the null symbol gives a rough start; the guard intervals the fine frequency error; the phase reference symbol the
whole-carrier error and the exact start. MER is taken against the points decided for each carrier, with one complex gain for
each, so a frequency response does not count as error; wrong decisions make a very poor signal read too well.
"""
from __future__ import annotations

import cmath
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..measure import MeasureError, fft
from ..spectrum import db, power_spectrum
from . import tii
from .coding import FIC_PROFILE, bytes_of, decode
from .fic import FIB_BYTES, Multiplex
from .mask import mask_report
from .tables import (
    CARRIERS, CIFS_PER_FRAME, FIC_CODEWORD_BITS, GUARD, SAMPLE_RATE_HZ, SYMBOLS, TF, TNULL, TS, TU, frequency_interleaver,
    phase_reference,
)

#: Samples the Fourier window starts before the end of the guard interval.
EARLY = 48
#: Largest frequency error looked for, in carriers of 1 kHz.
MAX_CARRIER_ERROR = 40
#: An echo this much later than the strongest path, or later, is outside the guard interval.
OUTSIDE_GUARD = GUARD + 4
#: Samples of the impulse response given before and after the strongest path (the guard interval is 504).
IMPULSE_EARLY = 128
IMPULSE_LATE = 640
CONSTELLATION_POINTS = 384


class NoSignal(MeasureError):
    """Nothing in the recording looks like a DAB transmission frame."""


@dataclass(frozen=True)
class Sync:
    #: First sample of the null symbol.
    start: int
    #: Where the centre of the multiplex falls, from the tuned frequency.
    frequency_offset_hz: float
    #: Power of the null symbol below the power of the frame.
    null_depth_db: float
    #: How far the phase reference stands out of the rest of its correlation.
    reference_peak_db: float
    #: Level of the channel impulse response against its strongest path, from IMPULSE_EARLY samples before it.
    impulse_db: tuple[float, ...] = ()


def find_null(samples: Sequence[complex]) -> tuple[int, float]:
    """(start of the deepest stretch as long as a null symbol in the first frame, its depth in dB)."""
    last = min(len(samples) - TNULL - SYMBOLS * TS, TF)
    if last < 0:
        raise NoSignal("the recording is shorter than one transmission frame")
    block = np.asarray(samples[:last + TF], dtype=np.complex128)
    running = np.concatenate(([0.0], np.cumsum(block.real * block.real + block.imag * block.imag)))
    start = int(np.argmin(running[TNULL:TNULL + last + 1] - running[:last + 1]))
    inside = float(running[start + TNULL] - running[start]) / TNULL
    after = float(running[min(start + TF, len(running) - 1)] - running[start + TNULL])
    after /= min(start + TF, len(running) - 1) - start - TNULL
    if after <= 1e-12:
        raise NoSignal("there is no signal in the recording")
    depth = db(after) - db(max(inside, after * 1e-12))
    if depth < 3.0:
        raise NoSignal("no null symbol found")
    return start, depth


def _fine_offset(samples: Sequence[complex], start: int) -> float:
    """Frequency error in carriers, within half a carrier, from the repetition of the guard intervals."""
    total = 0j
    for symbol in range(1, 17):
        first = start + TNULL + symbol * TS + 64
        head = np.asarray(samples[first:first + GUARD - 128], dtype=np.complex128)
        tail = np.asarray(samples[first + TU:first + TU + GUARD - 128], dtype=np.complex128)
        size = min(len(head), len(tail))
        total += complex((tail[:size] * head[:size].conjugate()).sum())
    return cmath.phase(total) / (2.0 * math.pi)


def _derotate(samples: Sequence[complex], first: int, count: int, carriers: float) -> np.ndarray:
    block = np.asarray(samples[first:first + count], dtype=np.complex128)
    return block * np.exp(-2j * math.pi * carriers / TU * np.arange(first, first + len(block)))


def synchronise(samples: Sequence[complex]) -> Sync:
    start, depth = find_null(samples)
    fine = _fine_offset(samples, start)
    window = start + TNULL + GUARD - EARLY
    spectrum = fft(_derotate(samples, window, TU, fine))
    reference = phase_reference()
    # Neighbouring carriers compared with each other: the result does not depend on the exact start of the window.
    pairs = [(k, z * previous.conjugate()) for (j, previous), (k, z) in zip(reference, reference[1:]) if k == j + 1]

    carriers_of = np.array([k for k, _ in pairs])
    wanted = np.array([d for _, d in pairs]).conjugate()
    received = np.asarray(spectrum)

    def agreement(shift: int) -> float:
        return float(abs((received[(carriers_of + shift) % TU] * received[(carriers_of - 1 + shift) % TU].conjugate() * wanted).sum()))

    whole = max(range(-MAX_CARRIER_ERROR, MAX_CARRIER_ERROR + 1), key=agreement)
    product = [0j] * TU
    for k, z in reference:
        product[k % TU] = (spectrum[(k + whole) % TU] * z.conjugate()).conjugate()
    response = [abs(v) for v in fft(product)]  # the impulse response, |inverse transform|
    peak = max(range(TU), key=response.__getitem__)
    mean = sum(v * v for v in response) / TU
    ratio = db(response[peak] ** 2 / mean) if mean > 0 else 0.0
    if ratio < 15.0:
        raise NoSignal("the phase reference symbol was not found")
    late = peak if peak < TU // 2 else peak - TU
    # A window that starts EARLY before the useful part shows a path EARLY samples late.
    start += late - EARLY
    if start < 0:
        start += TF
    if start + TF > len(samples) + GUARD:
        raise NoSignal("the recording holds no whole transmission frame")
    top = max(response[peak] ** 2, 1e-30)
    impulse = tuple(round(max(-60.0, db(response[(peak + i) % TU] ** 2 / top)), 1) for i in range(-IMPULSE_EARLY, IMPULSE_LATE))
    return Sync(start, (whole + fine) * SAMPLE_RATE_HZ / TU, depth, ratio, impulse)


def demodulate(samples: Sequence[complex], sync: Sync, start: int) -> list[list[complex]]:
    """The 1536 carriers, in rising k, of the symbols 1 to 76 of the frame whose null symbol begins at `start`."""
    carriers = sync.frequency_offset_hz * TU / SAMPLE_RATE_HZ
    indices = np.array([k % TU for k, _ in phase_reference()])
    out = []
    for symbol in range(SYMBOLS):
        first = start + TNULL + symbol * TS + GUARD - EARLY
        block = _derotate(samples, first, TU, carriers)
        if len(block) < TU:
            raise NoSignal("the recording ends inside a transmission frame")
        out.append(np.fft.fft(block)[indices].tolist())
    return out


def _turn_and_slope(values: Sequence[complex]) -> tuple[float, float]:
    """Common phase error of a differential symbol, and its change for each carrier (a sampling clock error)."""
    halves = []
    for part in (values[:CARRIERS // 2], values[CARRIERS // 2:]):
        part = np.asarray(part, dtype=np.complex128)
        sizes = np.abs(part)
        unit = part[sizes > 0] / sizes[sizes > 0]
        total = complex((unit * unit * unit * unit).sum())
        halves.append(cmath.phase(-total) / 4.0)  # the four points to the fourth power are all -1
    return (halves[0] + halves[1]) / 2.0, (halves[1] - halves[0]) / (CARRIERS / 2)


_EIGHTHS = tuple(cmath.exp(1j * math.pi * n / 4.0) for n in range(8))
_QUARTERS = (1 + 0j, 1j, -1 + 0j, -1j)
_KS = tuple(range(-CARRIERS // 2, 0)) + tuple(range(1, CARRIERS // 2 + 1))


def differential(symbols: Sequence[Sequence[complex]]) -> tuple[list[list[complex]], list[list[complex]], float]:
    """(the 75 differential symbols, the symbols with the drift removed, mean common phase step in radians)."""
    out, level, turns = [], [list(symbols[0])], 0.0
    drift = np.ones(CARRIERS, dtype=np.complex128)
    ks = np.array(_KS)
    for previous, current in zip(symbols, symbols[1:]):
        now = np.asarray(current, dtype=np.complex128)
        raw = now * np.asarray(previous, dtype=np.complex128).conjugate()
        turn, slope = _turn_and_slope(raw)
        fix = np.exp(-1j * (turn + slope * ks))
        out.append((raw * fix).tolist())
        drift = drift * fix
        level.append((now * drift).tolist())
        turns += turn
    return out, level, turns / max(1, len(out))


def modulation_error_ratio_db(level: Sequence[Sequence[complex]]) -> float:
    """MER of the 76 symbols of a frame whose drift has been removed.

    After taking out the phase reference and the turn of pi/4 of each symbol, every value of a carrier is its gain times one
    of four points a quarter turn apart. The fourth power gives the phase of the gain and the reference symbol the quarter,
    so a wrong decision counts once and is not carried to the following symbols.
    """
    reference = np.array([value for _, value in phase_reference()], dtype=np.complex128)
    eighths = np.array([_EIGHTHS[-n % 8] for n in range(len(level))])
    # One row for each symbol, one column for each carrier.
    values = np.asarray(level, dtype=np.complex128) * reference.conjugate() * eighths[:, None]
    sizes = np.abs(values)
    units = np.divide(values, sizes, out=np.zeros_like(values), where=sizes > 0)
    angle = np.angle((units ** 4).sum(axis=0)) / 4.0
    angle += np.round((np.angle(values[0]) - angle) / (math.pi / 2.0)) * (math.pi / 2.0)
    decided = np.round(np.angle(values * np.exp(-1j * angle)) / (math.pi / 2.0)).astype(int) % 4
    points = np.array(_QUARTERS)[decided]
    gain = (values * points.conjugate()).sum(axis=0) / len(values)
    signal = float((np.abs(gain) ** 2).sum() * len(values))
    error = float((np.abs(values - gain * points) ** 2).sum())
    return db(signal) - db(error)


def null_carriers(samples: Sequence[complex], sync: Sync, start: int, first: int) -> np.ndarray:
    """The 1536 carriers, in rising k, of TU samples from `first` of the null symbol of the frame beginning at `start`."""
    carriers = sync.frequency_offset_hz * TU / SAMPLE_RATE_HZ
    block = _derotate(samples, start + first, TU, carriers)
    if len(block) < TU:
        raise NoSignal("the recording ends inside a transmission frame")
    indices = np.array([k % TU for k, _ in phase_reference()])
    return np.fft.fft(block)[indices]


def identification(samples: Sequence[complex], sync: Sync) -> dict:
    """The TII of the null symbols the block holds whole (only every other frame carries it)."""
    first = TNULL - TU - EARLY
    nulls = []
    start = sync.start
    while len(nulls) < 4 and start + TNULL <= len(samples):
        nulls.append(null_carriers(samples, sync, start, first))
        start += TF
    if not nulls:
        return {"null_symbols": 0, "transmitters": None}
    found = tii.detect(max(nulls, key=lambda v: float((np.abs(v) ** 2).sum())), EARLY * 1e6 / SAMPLE_RATE_HZ)
    # One null symbol without TII says nothing: it may be the frame that never has it.
    return {"null_symbols": len(nulls), "transmitters": found if found or len(nulls) > 1 else None}


def null_noise(samples: Sequence[complex], sync: Sync, start: int, identified: Sequence[dict] = ()) -> float:
    """Mean power on the carriers during the null symbol of the frame beginning at `start`: what is not the multiplex.

    The carriers of the identified transmitters are left out.
    """
    power = np.abs(null_carriers(samples, sync, start, (TNULL - TU) // 2)) ** 2
    keep = np.ones(CARRIERS, dtype=bool)
    for item in identified:
        if item["main_id"] is not None:
            for k in tii.carriers(item["main_id"], item["sub_id"]):
                keep[[tii.index_of(k), tii.index_of(k + 1)]] = False
    return float(power[keep].mean())


def constellation(steps: Sequence[Sequence[complex]], points: int = CONSTELLATION_POINTS) -> dict:
    """A spread sample of the differential symbols of a frame, scaled to a mean size of one."""
    values = np.asarray(steps, dtype=np.complex128).ravel()
    picked = values[np.linspace(0, len(values) - 1, points).astype(int)]
    size = float(np.abs(picked).mean())
    if size > 0:
        picked = picked / size
    return {"i": np.round(picked.real, 3).tolist(), "q": np.round(picked.imag, 3).tolist()}


def decode_fic(steps: Sequence[Sequence[complex]], multiplex: Multiplex) -> None:
    """The twelve FIBs of a frame, from its first three differential symbols."""
    table = frequency_interleaver()
    position = {k: i for i, k in enumerate(_KS)}
    order = [position[k] for k in table]
    soft: list[float] = []
    for symbol in steps[:3]:
        soft += [symbol[i].real for i in order] + [symbol[i].imag for i in order]
    for group in range(CIFS_PER_FRAME):
        bits = decode(soft[group * FIC_CODEWORD_BITS:(group + 1) * FIC_CODEWORD_BITS], FIC_PROFILE)
        data = bytes_of(bits)
        for at in range(0, len(data), FIB_BYTES):
            multiplex.feed(data[at:at + FIB_BYTES])


#: The parts of a report that can be switched off.
FEATURES = ("dab_tii", "dab_constellation", "dab_impulse_response", "dab_mask", "dab_mask_trace")


def analyse(samples: Sequence[complex], sample_rate_hz: float, offset_hz: float = 0.0, max_frames: int = 2,
            averages: int = 128, features: dict | None = None) -> dict:
    """The report of a block. `offset_hz` is where the multiplex is expected, from the tuned frequency.

    A part switched off in `features` (FEATURES) is null.
    """
    on = {name: (features or {}).get(name, True) for name in FEATURES}
    if max_frames < 1:
        raise MeasureError("at least one frame has to be looked at")
    if sample_rate_hz not in (SAMPLE_RATE_HZ, 2 * SAMPLE_RATE_HZ, 4 * SAMPLE_RATE_HZ):
        return {"status": "sample_rate_not_supported"}
    factor = int(sample_rate_hz // SAMPLE_RATE_HZ)
    moved = samples
    if offset_hz:
        moved = _derotate(samples, 0, len(samples), offset_hz * TU / sample_rate_hz)
    # A higher rate is demodulated by keeping one sample out of `factor`: only for recordings made without noise above
    # half of 2.048 MS/s, as the ones of the modulator of this package.
    base = moved[::factor]
    try:
        sync = synchronise(base)
        identified = identification(base, sync) if on["dab_tii"] else None
        named = identified["transmitters"] or [] if identified else []
        multiplex = Multiplex()
        ratios, start, level_steps = [], sync.start, []
        noise, signal, points = [], [], None
        while len(ratios) < max_frames and start + TNULL + SYMBOLS * TS <= len(base) + EARLY:
            symbols = demodulate(base, sync, start)
            noise.append(null_noise(base, sync, start, named))
            signal.append(float((np.abs(np.asarray(symbols)) ** 2).mean()))
            steps, level, turn = differential(symbols)
            if points is None and on["dab_constellation"]:
                points = constellation(steps)
            ratios.append(modulation_error_ratio_db(level))
            level_steps.append(turn)
            decode_fic(steps, multiplex)
            start += TF
        symbols = demodulate(base, sync, sync.start)
    except NoSignal as error:
        return {"status": "no_dab_signal", "reason": str(error)}
    if not ratios:
        return {"status": "no_dab_signal", "reason": "no whole transmission frame"}
    # What the common phase still turned from one symbol to the next is frequency error left over.
    residual = sum(level_steps) / len(level_steps) / (2.0 * math.pi) * SAMPLE_RATE_HZ / TS
    offset = offset_hz + sync.frequency_offset_hz + residual
    powers = (np.abs(np.asarray(symbols)) ** 2).mean(axis=0).tolist()
    middle = sorted(powers)[CARRIERS // 2]
    spectrum = power_spectrum(samples, sample_rate_hz, 2048 * factor, averages)
    quiet, loud = sum(noise) / len(noise), sum(signal) / len(signal)
    # Without any noise (an ideal file) or without anything above it there is no ratio to give.
    snr = round(db((loud - quiet) / quiet), 2) if quiet > loud * 1e-9 and loud > quiet else None
    inside = sorted(
        (spectrum.first_offset_hz + i * spectrum.bin_hz - offset, p) for i, p in enumerate(spectrum.power))
    total = sum(p for _, p in inside)
    running, edges = 0.0, []
    for wanted in (0.005, 0.995):
        running = 0.0
        for frequency, power in inside:
            running += power
            if running >= wanted * total:
                edges.append(frequency)
                break
    return {
        "status": "ok",
        "sync": {
            "frame_start_sample": sync.start * factor,
            "frames_analysed": len(ratios),
            "frequency_offset_hz": offset - offset_hz,
            "reference_peak_db": round(sync.reference_peak_db, 2),
        },
        "occupancy": {
            "occupied_bandwidth_hz": edges[1] - edges[0] + spectrum.bin_hz,
            "active_carriers": sum(1 for p in powers if p > middle / 4.0),
            "carriers": CARRIERS,
            "null_depth_db": round(sync.null_depth_db, 2),
        },
        "mer_db": round(sum(ratios) / len(ratios), 2),
        "snr_db": snr,
        "impulse_response": {"step_us": 1e6 / SAMPLE_RATE_HZ, "first_us": -IMPULSE_EARLY * 1e6 / SAMPLE_RATE_HZ,
                             "guard_us": GUARD * 1e6 / SAMPLE_RATE_HZ,
                             "outside_guard_db": max(sync.impulse_db[IMPULSE_EARLY + OUTSIDE_GUARD:]),
                             "level_db": list(sync.impulse_db)} if on["dab_impulse_response"] else None,
        "constellation": points,
        "tii": identified,
        "mask": mask_report(spectrum, offset, on["dab_mask_trace"]) if on["dab_mask"] else None,
        "multiplex": multiplex.document(),
    }
