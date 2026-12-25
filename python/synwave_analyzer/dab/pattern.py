# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/pattern.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""A built-in SIMULATED multiplex, as ETI(NI), for trying the modulator and the measurements without any other program.

Two services; their sub-channels carry a counting pattern, not audio.
"""
from __future__ import annotations

from .eti import SubChannel, crc16, write_frame

EID, ECC, ENSEMBLE_LABEL = 0x4FFF, 0xE1, "SYNWAVE TEST"
#: (service id, label, sub-channel, start CU, size in CU, kbit/s, option, level)
SERVICES = ((0x4001, "Test radio one", 1, 0, 48, 64, 0, 3), (0x4002, "Test radio two", 2, 48, 18, 32, 1, 3))


def _fib(*figs: bytes) -> bytes:
    body = b"".join(figs)
    if len(body) > 30:
        raise ValueError("the FIGs do not fit in one FIB")
    if len(body) < 30:
        body = (body + b"\xff").ljust(30, b"\x00")
    return body + crc16(body).to_bytes(2, "big")


def _fig(kind: int, data: bytes) -> bytes:
    return bytes([kind << 5 | len(data)]) + data


def _label(extension: int, ident: int, text: str) -> bytes:
    data = bytes([extension]) + ident.to_bytes(2, "big") + text.encode("ascii").ljust(16, b"\x00")
    return _fig(1, data + (0xFF00).to_bytes(2, "big"))


def fic(count: int, mode: int = 1) -> bytes:
    """The FIBs of logical frame `count`: three, or four in transmission mode III."""
    cif = count % 5000
    information = _fig(0, bytes([0, EID >> 8, EID & 0xFF, cif // 250, cif % 250]))
    organisation = bytearray([1])
    services = bytearray([2])
    for sid, _, ident, start, size, _, option, level in SERVICES:
        organisation += bytes([ident << 2 | start >> 8, start & 0xFF, 0x80 | option << 4 | (level - 1) << 2 | size >> 8,
                               size & 0xFF])
        services += sid.to_bytes(2, "big") + bytes([1, 63, ident << 2 | 2])  # one primary DAB+ component
    country = _fig(0, bytes([9, 0, ECC, 1]))
    first = _fib(information, _fig(0, bytes(organisation)), _fig(0, bytes(services)))
    second = _fib(_label(0, EID, ENSEMBLE_LABEL) if count % 2 == 0 else _label(1, SERVICES[0][0], SERVICES[0][1]), country)
    third = _fib(_label(1, SERVICES[1][0], SERVICES[1][1]) if count % 2 == 0
                 else _label(1, SERVICES[0][0], SERVICES[0][1]))
    out = first + second + third
    return out + _fib(_label(0, EID, ENSEMBLE_LABEL)) if mode == 3 else out


def eti_frame(count: int, mode: int = 1) -> bytes:
    channels = tuple(
        SubChannel(ident, start, 0x20 | option << 2 | (level - 1),
                   bytes((count + ident * 37 + i) & 0xFF for i in range(bitrate * 3)))
        for _, _, ident, start, _, bitrate, option, level in SERVICES)
    return write_frame(count, fic(count, mode), channels, mode)


def eti_stream(frames: int, mode: int = 1) -> bytes:
    return b"".join(eti_frame(count, mode) for count in range(frames))
