# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/tables.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Constants and tables of DAB transmission mode I, from ETSI EN 300 401 V2.1.1 (the clause is named at each one)."""
from __future__ import annotations

from functools import lru_cache

# Clause 14.2, table 22. Durations are in elementary periods of 1/2048000 s.
SAMPLE_RATE_HZ = 2_048_000
CARRIERS = 1536
TU = 2048
GUARD = 504
TS = TU + GUARD
TNULL = 2656
SYMBOLS = 76  # without the null symbol
TF = TNULL + SYMBOLS * TS
# Clauses 5.1, 11.2 and 13.
CIFS_PER_FRAME = 4
FIBS_PER_CIF = 3
CIF_BITS = 55296
CU_BITS = 64
CAPACITY_UNITS = 864
FIC_CODEWORD_BITS = 2304


def _prbs(length: int) -> list[int]:
    """Clause 10.1: x^9 + x^5 + 1, all stages set to one at the start."""
    stages = [1] * 9
    out = []
    for _ in range(length):
        bit = stages[4] ^ stages[8]
        out.append(bit)
        stages = [bit] + stages[:-1]
    return out


PRBS = _prbs(CIF_BITS)

# Clause 11.1.2, table 13: the 32-bit puncturing vector of index 1 to 24. Each index keeps one bit more than the one
# before, taken in the eight groups of four bits in this order.
_PUNCTURING_ORDER = (0, 4, 2, 6, 1, 5, 3, 7)


def puncturing_vector(index: int) -> tuple[int, ...]:
    if not 1 <= index <= 24:
        raise ValueError("the puncturing index goes from 1 to 24")
    kept = [1] * 8
    for step in range(index):
        kept[_PUNCTURING_ORDER[step % 8]] += 1
    return tuple(1 if position < kept[group] else 0 for group in range(8) for position in range(4))


TAIL_VECTOR = (1, 1, 0, 0) * 6  # clause 11.1.2: the last 24 bits of the mother codeword


def eep_profile(bitrate_kbps: int, option: int, level: int) -> tuple[tuple[int, int], ...]:
    """((blocks, puncturing index), ...) of equal error protection, tables 18 (option 0, set A) and 20 (option 1, set B).

    `level` is 1 to 4 (1-A to 4-A, 1-B to 4-B).
    """
    step = {0: 8, 1: 32}.get(option)
    if step is None or level not in (1, 2, 3, 4) or bitrate_kbps <= 0 or bitrate_kbps % step:
        raise ValueError("there is no such equal error protection profile")
    n = bitrate_kbps // step
    if option == 1:
        first = {1: 10, 2: 6, 3: 4, 4: 2}[level]
        return ((24 * n - 3, first), (3, first - 1))
    if level == 1:
        return ((6 * n - 3, 24), (3, 23))
    if level == 2:
        return ((5, 13), (1, 12)) if n == 1 else ((2 * n - 3, 14), (4 * n + 3, 13))
    if level == 3:
        return ((6 * n - 3, 8), (3, 7))
    return ((4 * n - 3, 3), (2 * n + 3, 2))


#: Capacity units for each step of the bit rate, clause 6.2.1, table 8: option -> (levels 1 to 4, kbit/s step).
_EEP_CU = {0: ((12, 8, 6, 4), 8), 1: ((27, 21, 18, 15), 32)}


def eep_bitrate_kbps(size_cu: int, option: int, level: int) -> int | None:
    """Bit rate of an equal error protection sub-channel of `size_cu` units; None when there is no such one."""
    if option not in _EEP_CU or level not in (1, 2, 3, 4):
        return None
    units, step = _EEP_CU[option]
    if size_cu <= 0 or size_cu % units[level - 1]:
        return None
    return size_cu // units[level - 1] * step


# Clause 12, table 21: delay in frames of bit i, by i modulo 16.
INTERLEAVING_DELAYS = (0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15)


@lru_cache(maxsize=1)
def frequency_interleaver() -> tuple[int, ...]:
    """Clause 14.6.1: carrier index k of the QPSK symbol n."""
    value, out = 0, []
    for _ in range(TU):
        if 256 <= value <= 1792 and value != 1024:
            out.append(value - 1024)
        value = (13 * value + 511) % TU
    return tuple(out)


# Clause 14.3.2, tables 23 and 24: (i, n) of each group of 32 carriers, from k = -768 and from k = 1.
_GROUPS_BELOW = ((0, 1), (1, 2), (2, 0), (3, 1), (0, 3), (1, 2), (2, 2), (3, 3), (0, 2), (1, 1), (2, 2), (3, 3),
                 (0, 1), (1, 2), (2, 3), (3, 3), (0, 2), (1, 2), (2, 2), (3, 1), (0, 1), (1, 3), (2, 1), (3, 2))
_GROUPS_ABOVE = ((0, 3), (3, 1), (2, 1), (1, 1), (0, 2), (3, 2), (2, 1), (1, 0), (0, 2), (3, 2), (2, 3), (1, 3),
                 (0, 0), (3, 2), (2, 1), (1, 3), (0, 3), (3, 3), (2, 3), (1, 0), (0, 3), (3, 0), (2, 1), (1, 1))
_H = ((0, 2, 0, 0, 0, 0, 1, 1, 2, 0, 0, 0, 2, 2, 1, 1),
      (0, 3, 2, 3, 0, 1, 3, 0, 2, 1, 2, 3, 2, 3, 3, 0),
      (0, 0, 0, 2, 0, 2, 1, 3, 2, 2, 0, 2, 2, 0, 1, 3),
      (0, 1, 2, 1, 0, 3, 3, 2, 2, 3, 2, 1, 2, 1, 3, 2))  # the second half of each row repeats the first

_QUARTERS = (1 + 0j, 1j, -1 + 0j, -1j)


@lru_cache(maxsize=1)
def phase_reference() -> tuple[tuple[int, complex], ...]:
    """(k, z) of the phase reference symbol for the 1536 carriers in rising k."""
    out = []
    for first, groups in ((-768, _GROUPS_BELOW), (1, _GROUPS_ABOVE)):
        for index, (row, n) in enumerate(groups):
            start = first + 32 * index
            out += [(start + j, _QUARTERS[(_H[row][j % 16] + n) % 4]) for j in range(32)]
    return tuple(out)


#: Short form of FIG 0/1 (EN 300 401 table 8): (bit rate in kbit/s, protection level, size in capacity units) of each index.
UEP_TABLE = (
    (32, 5, 16), (32, 4, 21), (32, 3, 24), (32, 2, 29), (32, 1, 35),
    (48, 5, 24), (48, 4, 29), (48, 3, 35), (48, 2, 42), (48, 1, 52),
    (56, 5, 29), (56, 4, 35), (56, 3, 42), (56, 2, 52), (64, 5, 32),
    (64, 4, 42), (64, 3, 48), (64, 2, 58), (64, 1, 70), (80, 5, 40),
    (80, 4, 52), (80, 3, 58), (80, 2, 70), (80, 1, 84), (96, 5, 48),
    (96, 4, 58), (96, 3, 70), (96, 2, 84), (96, 1, 104), (112, 5, 58),
    (112, 4, 70), (112, 3, 84), (112, 2, 104), (128, 5, 64), (128, 4, 84),
    (128, 3, 96), (128, 2, 116), (128, 1, 140), (160, 5, 80), (160, 4, 104),
    (160, 3, 116), (160, 2, 140), (160, 1, 168), (192, 5, 96), (192, 4, 116),
    (192, 3, 140), (192, 2, 168), (192, 1, 208), (224, 5, 116), (224, 4, 140),
    (224, 3, 168), (224, 2, 208), (224, 1, 232), (256, 5, 128), (256, 4, 168),
    (256, 3, 192), (256, 2, 232), (256, 1, 280), (320, 5, 160), (320, 4, 208),
    (320, 2, 280), (384, 5, 192), (384, 3, 280), (384, 1, 416),
)
