# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/coding.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Energy dispersal, punctured convolutional coding and decoding of the FIC and the MSC (EN 300 401 clauses 10 and 11)."""
from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache

from .tables import PRBS, TAIL_VECTOR, puncturing_vector

#: Generator polynomials of clause 11.1.1 (octal), the current bit is the most significant of seven.
GENERATORS = (0o133, 0o171, 0o145, 0o133)
_OUTPUT = tuple(tuple(bin(register & g).count("1") & 1 for g in GENERATORS) for register in range(128))
FIC_PROFILE = ((21, 16), (3, 15))  # clause 11.2.1, modes I, II and IV
FIC_PROFILE_III = ((29, 16), (3, 15))  # clause 11.2.2, mode III


def bits_of(data: bytes) -> list[int]:
    return [(byte >> shift) & 1 for byte in data for shift in range(7, -1, -1)]


def bytes_of(bits: Sequence[int]) -> bytes:
    return bytes(int("".join("1" if b else "0" for b in bits[at:at + 8]), 2) for at in range(0, len(bits), 8))


def scramble(bits: Sequence[int]) -> list[int]:
    """Energy dispersal; the same call removes it."""
    return [bit ^ PRBS[index % len(PRBS)] for index, bit in enumerate(bits)]


@lru_cache(maxsize=64)
def puncturing_mask(profile: tuple[tuple[int, int], ...]) -> tuple[int, ...]:
    """1 for each bit of the mother codeword that is sent: `profile` is ((blocks of 128 bits, puncturing index), ...)."""
    mask: list[int] = []
    for blocks, index in profile:
        mask += puncturing_vector(index) * (4 * blocks)
    return tuple(mask) + TAIL_VECTOR


def convolve(bits: Sequence[int]) -> list[int]:
    """The mother codeword: four bits for each input bit, six zeros closing it."""
    register, out = 0, []
    for bit in [*bits, 0, 0, 0, 0, 0, 0]:
        register = bit << 6 | register >> 1
        out += _OUTPUT[register]
    return out


def encode(bits: Sequence[int], profile: tuple[tuple[int, int], ...]) -> list[int]:
    """Scramble, code and puncture one logical frame or one group of FIBs."""
    mask = puncturing_mask(profile)
    if 4 * len(bits) + 24 != len(mask):
        raise ValueError("the length of the data does not fit the protection profile")
    return [bit for bit, keep in zip(convolve(scramble(bits)), mask) if keep]


def decode(soft: Sequence[float], profile: tuple[tuple[int, int], ...]) -> list[int]:
    """Viterbi decoding of soft values (positive means a 0 was sent) back to the data bits, dispersal removed."""
    mask = puncturing_mask(profile)
    if len(soft) != sum(mask):
        raise ValueError("the length of the codeword does not fit the protection profile")
    values = iter(soft)
    mother = [next(values) if keep else 0.0 for keep in mask]
    steps = len(mother) // 4
    patterns = sorted(set(_OUTPUT))
    number = {pattern: at for at, pattern in enumerate(patterns)}
    # For each new state: the two old states and the output pattern of each branch.
    branches = []
    for new in range(64):
        low = (new & 31) << 1
        branches.append((low, number[_OUTPUT[new >> 5 << 6 | low]], low | 1, number[_OUTPUT[new >> 5 << 6 | low | 1]]))
    floor = -1e30
    metrics = [0.0] + [floor] * 63  # the coder starts in state zero
    history = []
    for step in range(steps):
        a, b, c, d = mother[4 * step:4 * step + 4]
        gain = [(-a if p[0] else a) + (-b if p[1] else b) + (-c if p[2] else c) + (-d if p[3] else d) for p in patterns]
        chosen = bytearray(64)
        following = [0.0] * 64
        for new, (old0, out0, old1, out1) in enumerate(branches):
            first = metrics[old0] + gain[out0]
            second = metrics[old1] + gain[out1]
            if second > first:
                following[new], chosen[new] = second, 1
            else:
                following[new] = first
        metrics = following
        history.append(chosen)
    state, bits = 0, []  # and it ends there
    for chosen in reversed(history):
        bits.append(state >> 5)
        state = (state & 31) << 1 | chosen[state]
    bits.reverse()
    return scramble(bits[:-6])
