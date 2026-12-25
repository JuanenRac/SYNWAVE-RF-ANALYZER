# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/eti.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""What the modulator takes from ETI(NI) (ETSI ETS 300 799): frames of 6144 bytes with the FIC and the sub-channels.

This is not an analyzer of the stream; a damaged frame is refused.
"""
from __future__ import annotations

from binascii import crc_hqx
from dataclasses import dataclass

FRAME_BYTES = 6144
FSYNC = (0x073AB6, 0xF8C549)
FIC_BYTES = 96  # for each frame in modes I, II and IV
FIC_BYTES_III = 128


class EtiError(ValueError):
    pass


def crc16(data: bytes) -> int:
    """The CRC of the FIBs and of ETI: x^16 + x^12 + x^5 + 1, preset to ones, inverted."""
    return crc_hqx(data, 0xFFFF) ^ 0xFFFF


@dataclass(frozen=True)
class SubChannel:
    ident: int
    start_cu: int
    #: The protection field of the stream characterisation (table 6 of the ETI standard).
    tpl: int
    data: bytes

    @property
    def bitrate_kbps(self) -> int:
        return len(self.data) // 3  # a logical frame lasts 24 ms


@dataclass(frozen=True)
class EtiFrame:
    #: Frame phase 0 to 7; a transmission frame starts where it is a multiple of four.
    phase: int
    fic: bytes
    subchannels: tuple[SubChannel, ...]
    #: Transmission mode 1 to 4, from the MID field.
    mode: int = 1


def fic_bytes(mode: int) -> int:
    return FIC_BYTES_III if mode == 3 else FIC_BYTES


def read_frame(data: bytes) -> EtiFrame:
    if len(data) != FRAME_BYTES:
        raise EtiError("the stream ends inside a frame")
    if int.from_bytes(data[1:4], "big") not in FSYNC:
        raise EtiError("the frame synchronisation word is wrong")
    ficf, streams = data[5] & 0x80, data[5] & 0x7F
    mode = (data[6] >> 3) & 0x03 or 4  # MID: 01, 10, 11 and 00 are modes I to IV
    fic_size = fic_bytes(mode)
    if not ficf or streams > 64:
        raise EtiError("a frame without FIC, or with too many streams, cannot be modulated")
    end = 8 + 4 * streams
    if crc16(data[4:end + 2]) != int.from_bytes(data[end + 2:end + 4], "big"):
        raise EtiError("the CRC of the header is wrong")
    at = end + 4
    layout = []
    for position in range(8, end, 4):
        word = int.from_bytes(data[position:position + 4], "big")
        layout.append((word >> 26, (word >> 16) & 0x3FF, (word >> 10) & 0x3F, (word & 0x3FF) * 8))
    size = fic_size + sum(item[3] for item in layout)
    if at + size + 2 > FRAME_BYTES or crc16(data[at:at + size]) != int.from_bytes(data[at + size:at + size + 2], "big"):
        raise EtiError("the CRC of the main stream data is wrong")
    fic = bytes(data[at:at + fic_size])
    at += fic_size
    channels = []
    for ident, start, tpl, length in layout:
        channels.append(SubChannel(ident, start, tpl, bytes(data[at:at + length])))
        at += length
    return EtiFrame(data[6] >> 5, fic, tuple(channels), mode)


def write_frame(count: int, fic: bytes, subchannels: tuple[SubChannel, ...], mode: int = 1) -> bytes:
    """One frame, for the built-in test multiplex: frame count and phase follow `count`, no time stamp."""
    length = len(fic) + sum(len(s.data) for s in subchannels)
    words = len(subchannels) + 1 + length // 4
    header = bytearray([count % 250, 0x80 | len(subchannels), (count % 8) << 5 | (mode % 4) << 3 | words >> 8, words & 0xFF])
    for s in subchannels:
        header += (s.ident << 26 | s.start_cu << 16 | s.tpl << 10 | len(s.data) // 8).to_bytes(4, "big")
    header += b"\xff\xff"
    stream = fic + b"".join(s.data for s in subchannels)
    out = bytes([0xFF]) + FSYNC[count % 2].to_bytes(3, "big") + bytes(header) + crc16(bytes(header)).to_bytes(2, "big")
    out += stream + crc16(stream).to_bytes(2, "big") + b"\xff\xff" + b"\xff\xff\xff\xff"
    return out.ljust(FRAME_BYTES, b"\x55")


def read_stream(data: bytes) -> list[EtiFrame]:
    if not data:
        raise EtiError("the file holds no frame")
    return [read_frame(data[at:at + FRAME_BYTES]) for at in range(0, len(data), FRAME_BYTES)]
