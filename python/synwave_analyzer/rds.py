# =============================================================================
# SYNWAVE - python/synwave_analyzer/rds.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""RDS from the composite signal (IEC 62106): 57 kHz subcarrier, biphase symbols at 1187.5 bit/s, groups of four blocks.

Only groups whose four check words are right are used; no error correction. Text outside printable ASCII reads as "?".
The encoder at the end makes SYNTHETIC test signals: it never feeds a transmitter.
"""
from __future__ import annotations

import cmath
import math
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone

import numpy as np

from .filters import decimate, decimate_array, lowpass

SUBCARRIER_HZ = 57000.0
BIT_RATE = 1187.5
_POLY = 0x5B9
OFFSETS = {"A": 0x0FC, "B": 0x198, "C": 0x168, "C'": 0x350, "D": 0x1B4}
_EXPECTED = ((OFFSETS["A"],), (OFFSETS["B"],), (OFFSETS["C"], OFFSETS["C'"]), (OFFSETS["D"],))


def check_bits(info: int) -> int:
    """The ten check bits of a 16-bit word, before the offset word."""
    value = info << 10
    for bit in range(25, 9, -1):
        if value >> bit & 1:
            value ^= _POLY << (bit - 10)
    return value


def recover_bits(mpx: Sequence[float], sample_rate_hz: float) -> list[int]:
    """Data bits of the RDS subcarrier in a composite signal."""
    factor = int(sample_rate_hz // 16000)
    step = -2j * math.pi * SUBCARRIER_HZ / sample_rate_hz
    mixed = np.asarray(mpx, dtype=np.float64) * np.exp(step * np.arange(len(mpx)))
    taps = lowpass(2400.0, sample_rate_hz, 32 * factor + 1)
    base = decimate(mixed, taps, factor)
    rate = sample_rate_hz / factor
    samples_per_bit = rate / BIT_RATE
    segment = max(1, round(0.02 * rate))
    if len(base) < 2 * segment:
        return []
    # The carrier phase of a two-phase signal: half the angle of the sum of the squares, followed without jumps of half a turn.
    angles: list[float] = []
    for start in range(0, len(base), segment):
        angle = cmath.phase(sum(z * z for z in base[start : start + segment])) / 2.0
        if angles:
            angle += math.pi * round((angles[-1] - angle) / math.pi)
        angles.append(angle)
    real = []
    for i, z in enumerate(base):
        at = min(max(i / segment - 0.5, 0.0), len(angles) - 1.0)
        low = int(at)
        high = min(low + 1, len(angles) - 1)
        angle = angles[low] + (angles[high] - angles[low]) * (at - low)
        real.append((z * cmath.exp(-1j * angle)).real)
    shape = [math.sin(2.0 * math.pi * (k + 0.5) / samples_per_bit) for k in range(int(samples_per_bit))]
    matched = decimate_array(np.asarray(real, dtype=np.float64), shape, 1).tolist()

    def value(at: float) -> float:
        low = int(at)
        if low + 1 >= len(matched):
            return matched[-1]
        return matched[low] + (matched[low + 1] - matched[low]) * (at - low)

    probe = min(200, int((len(matched) - samples_per_bit) / samples_per_bit))
    if probe < 2:
        return []
    position = max((k * 0.25 for k in range(int(samples_per_bit * 4))),
                   key=lambda offset: sum(abs(value(offset + i * samples_per_bit)) for i in range(probe)))
    symbols = []
    error = 0.0
    while position < len(matched) - 1:
        symbols.append(value(position) > 0.0)
        # Early-late: the clock of the station is followed slowly.
        late, early = abs(value(position + 1.0)), abs(value(max(0.0, position - 1.0)))
        error = 0.95 * error + 0.05 * ((late - early) / (late + early + 1e-12))
        position += samples_per_bit + 0.2 * error
    return [int(a != b) for a, b in zip(symbols, symbols[1:])]


def find_groups(bits: Sequence[int]) -> list[tuple[int, int, int, int]]:
    """The information words of every group received without an error."""

    def word(at: int) -> int:
        value = 0
        for bit in bits[at : at + 26]:
            value = value << 1 | bit
        return value

    groups = []
    at = 0
    while at + 104 <= len(bits):
        words = []
        for index, expected in enumerate(_EXPECTED):
            block = word(at + 26 * index)
            if (block & 0x3FF) ^ check_bits(block >> 10) not in expected:
                break
            words.append(block >> 10)
        if len(words) == 4:
            groups.append((words[0], words[1], words[2], words[3]))
            at += 104
        else:
            at += 1
    return groups


def block_errors(bits: Sequence[int]) -> tuple[int, int]:
    """(blocks with a wrong check word, blocks looked at), counted from the first group received without an error.

    While the blocks stay in step each one is judged by itself. When a whole group is wrong the next good group is looked
    for, and what was skipped counts as wrong. Without any good group there is nothing to count: (0, 0).
    """

    def good(at: int, expected: tuple[int, ...]) -> bool:
        value = 0
        for bit in bits[at : at + 26]:
            value = value << 1 | bit
        return (value & 0x3FF) ^ check_bits(value >> 10) in expected

    def group_at(at: int) -> bool:
        return all(good(at + 26 * index, expected) for index, expected in enumerate(_EXPECTED))

    def next_group(at: int) -> int | None:
        return next((n for n in range(at, len(bits) - 103) if group_at(n)), None)

    bad = total = 0
    at = next_group(0)
    while at is not None and at + 104 <= len(bits):
        wrong = sum(not good(at + 26 * index, expected) for index, expected in enumerate(_EXPECTED))
        if wrong < 4:
            bad, total, at = bad + wrong, total + 4, at + 104
            continue
        found = next_group(at + 1)
        end = len(bits) if found is None else found
        skipped = (end - at) // 26
        bad, total, at = bad + skipped, total + skipped, found
    return bad, total


def subcarrier_deviation(mpx: Sequence[float], sample_rate_hz: float) -> float:
    """Peak deviation in hertz of the 57 kHz subcarrier: the level that 99.9 % of its envelope stays under.

    Noise in the same band is part of the reading.
    """
    factor = int(sample_rate_hz // 16000)
    step = -2j * math.pi * SUBCARRIER_HZ / sample_rate_hz
    taps = lowpass(2400.0, sample_rate_hz, 32 * factor + 1)
    base = decimate_array(np.asarray(mpx, dtype=np.float64) * np.exp(step * np.arange(len(mpx))), taps, factor)
    edge = 32  # the filter has not filled yet at both ends
    envelope = np.sort(np.abs(base[edge:-edge]))
    return 2.0 * float(envelope[int(0.999 * (len(envelope) - 1))]) if len(envelope) else 0.0


def _clock(c: int, d: int, b: int) -> str | None:
    """The date and local time of a group 4A, in ISO 8601 with its offset from UTC; None when a part is out of range."""
    day = (b & 3) << 15 | c >> 1
    hour, minute = (c & 1) << 4 | d >> 12, d >> 6 & 0x3F
    half_hours = d & 0x1F
    if not day or hour > 23 or minute > 59 or half_hours > 28:
        return None
    zone = timezone(timedelta(minutes=(-30 if d & 0x20 else 30) * half_hours))
    moment = datetime.combine(date(1858, 11, 17) + timedelta(days=day), time(hour, minute), timezone.utc)
    return moment.astimezone(zone).isoformat()


def _text(codes: Sequence[int]) -> str:
    return "".join(chr(c) if 0x20 <= c < 0x7F else "?" for c in codes)


class RdsData:
    """What has been read of a station so far. A field not received yet is None."""

    def __init__(self) -> None:
        self.pi: int | None = None
        self.pty: int | None = None
        self.tp: bool | None = None
        self.ta: bool | None = None
        #: True for music, False for speech.
        self.ms: bool | None = None
        #: Clock of the latest group 4A, in ISO 8601.
        self.ct: str | None = None
        self.af_hz: set[int] = set()
        self.groups = 0
        self._ps: dict[int, tuple[int, int]] = {}
        self._rt: dict[int, list[int]] = {}
        self._rt_flag: tuple[int, int] | None = None

    def add(self, group: tuple[int, int, int, int]) -> None:
        a, b, c, d = group
        if self.pi is not None and a != self.pi:
            self.__init__()  # another station
        self.pi = a
        self.groups += 1
        kind, version = b >> 12, b >> 11 & 1
        self.tp, self.pty = bool(b >> 10 & 1), b >> 5 & 0x1F
        if kind == 0:
            self.ta, self.ms = bool(b >> 4 & 1), bool(b >> 3 & 1)
            if not version and c >> 8 != 250:  # 250 announces a frequency outside band II
                self.af_hz.update(87_500_000 + 100_000 * code for code in (c >> 8, c & 0xFF) if 1 <= code <= 204)
            self._ps[b & 3] = (d >> 8, d & 0xFF)
        elif kind == 4 and not version:
            self.ct = _clock(c, d, b) or self.ct
        elif kind == 2:
            flag = (version, b >> 4 & 1)
            if flag != self._rt_flag:
                self._rt_flag, self._rt = flag, {}
            chars = [d >> 8, d & 0xFF]
            self._rt[b & 0xF] = chars if version else [c >> 8, c & 0xFF, *chars]

    @property
    def ps(self) -> str | None:
        if len(self._ps) < 4:
            return None
        return _text([c for i in range(4) for c in self._ps[i]])

    @property
    def radiotext(self) -> str | None:
        """Complete up to its end mark (carriage return) or to all sixteen segments."""
        codes: list[int] = []
        for index in range(16):
            if index not in self._rt:
                return None
            codes += self._rt[index]
            if 0x0D in codes:
                return _text(codes[: codes.index(0x0D)]).rstrip()
        return _text(codes).rstrip()

    def to_dict(self) -> dict:
        return {
            "pi": None if self.pi is None else f"{self.pi:04X}",
            "ps": self.ps,
            "radiotext": self.radiotext,
            "pty": self.pty,
            "tp": self.tp,
            "ta": self.ta,
            "ms": self.ms,
            "ct": self.ct,
            "af_hz": sorted(self.af_hz),
            "groups": self.groups,
        }


# --- SYNTHETIC test signals ---------------------------------------------------------------------------------------------


def group_bits(words: Sequence[int], version_b: bool = False) -> list[int]:
    offsets = (OFFSETS["A"], OFFSETS["B"], OFFSETS["C'"] if version_b else OFFSETS["C"], OFFSETS["D"])
    out: list[int] = []
    for info, offset in zip(words, offsets, strict=True):
        block = info << 10 | (check_bits(info) ^ offset)
        out += [block >> shift & 1 for shift in range(25, -1, -1)]
    return out


def clock_group(pi: int, moment: datetime, pty: int = 0, tp: bool = False) -> tuple[int, ...]:
    """Group 4A of a moment that has a time zone, in steps of half an hour."""
    utc = moment.astimezone(timezone.utc)
    day = (utc.date() - date(1858, 11, 17)).days
    offset = int(moment.utcoffset() / timedelta(minutes=30))
    block_b = 0x4000 | (int(tp) << 10) | (pty << 5) | day >> 15
    block_c = (day & 0x7FFF) << 1 | utc.hour >> 4
    return (pi, block_b, block_c, (utc.hour & 0xF) << 12 | utc.minute << 6 | int(offset < 0) << 5 | abs(offset))


def station_groups(
    pi: int,
    ps: str,
    radiotext: str = "",
    pty: int = 0,
    tp: bool = False,
    ta: bool = False,
    ms: bool = False,
    af_hz: Sequence[int] = (),
) -> list[tuple[int, ...]]:
    """Groups 0A (name, and up to seven other frequencies) and 2A (text) of a station."""
    common = (int(tp) << 10) | (pty << 5)
    name = ps.ljust(8)[:8].encode("ascii")
    if len(af_hz) > 7:
        raise ValueError("at most seven other frequencies fit")
    codes = [224 + len(af_hz), *[(hz - 87_500_000) // 100_000 for hz in af_hz]] if af_hz else []
    codes += [205] * (8 - len(codes)) if codes else [0] * 8
    groups: list[tuple[int, ...]] = [
        (pi, common | (int(ta) << 4) | (int(ms) << 3) | i, codes[2 * i] << 8 | codes[2 * i + 1], name[2 * i] << 8 | name[2 * i + 1])
        for i in range(4)
    ]
    if radiotext:
        names, groups = groups, []
        text = radiotext[:64] + ("\r" if len(radiotext) < 64 else "")
        data = text.ljust((len(text) + 3) // 4 * 4).encode("ascii", "replace")
        texts = [(pi, 0x2000 | common | i // 4, data[i] << 8 | data[i + 1], data[i + 2] << 8 | data[i + 3]) for i in range(0, len(data), 4)]
        for index, group in enumerate(texts):
            groups += [names[index % 4], group]
        groups += [names[i % 4] for i in range(len(texts), 4)]
    return groups


def waveform(bits: Sequence[int], sample_rate_hz: float, count: int, peak_hz: float, phase: float = 0.0) -> list[float]:
    """Deviation of each sample due to RDS. The bits repeat until `count` samples are filled."""
    symbols = []
    last = 0
    for i in range(int(count * BIT_RATE / sample_rate_hz) + 1):
        last ^= bits[i % len(bits)]
        symbols.append(1.0 if last else -1.0)
    out = []
    for n in range(count):
        t = n / sample_rate_hz
        shape = math.sin(2.0 * math.pi * (t * BIT_RATE % 1.0))
        out.append(peak_hz * symbols[int(t * BIT_RATE)] * shape * math.sin(2.0 * math.pi * SUBCARRIER_HZ * t + phase))
    return out
