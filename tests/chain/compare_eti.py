# =============================================================================
# SYNWAVE - tests/chain/compare_eti.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Compares what a demodulator wrote with the ETI(NI) that was modulated, byte by byte, on what travels on air.

    python tests/chain/compare_eti.py ORIGINAL DECODED [--json]

On air go the FIC and the data of each sub-channel (with its place, protection and size); ERR, MNSC, the time stamp
and the phase of the alternating sync word do not, so they are not compared for that; frames equal in all their 6144 bytes are counted apart. Frames are paired by the frame count and the FIC, in order. Exit code 0 when every
decoded frame equals its original, 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import sys

FRAME_BYTES = 6144


def parse(frame: bytes) -> dict | None:
    """The parts of a frame that are compared; None when the header cannot be followed."""
    if len(frame) != FRAME_BYTES:
        return None
    ficf, count = frame[5] >> 7, frame[5] & 0x7F
    header_end = 8 + 4 * count
    if count > 64:
        return None
    mode = (frame[6] >> 3) & 0x03
    at = header_end + 4
    fic_size = (128 if mode == 3 else 96) if ficf else 0
    streams = {}
    fic = frame[at:at + fic_size]
    at += fic_size
    for position in range(8, header_end, 4):
        word = int.from_bytes(frame[position:position + 4], "big")
        length = (word & 0x3FF) * 8
        streams[word >> 26] = ((word >> 16) & 0x3FF, (word >> 10) & 0x3F, frame[at:at + length])
        at += length
    return {"raw": frame, "sync": frame[1:4], "fct": frame[4], "fp": frame[6] >> 5, "mode": mode, "fl": (frame[6] & 7) << 8 | frame[7],
            "fic": fic, "streams": streams}


def frames_of(path: str) -> list[dict | None]:
    with open(path, "rb") as source:
        data = source.read()
    return [parse(data[at:at + FRAME_BYTES]) for at in range(0, len(data) - FRAME_BYTES + 1, FRAME_BYTES)]


def content(frame: dict) -> tuple:
    """The sub-channels of a frame as they are on air, whatever its number."""
    return tuple(sorted((ident, data) for ident, (_, _, data) in frame["streams"].items()))


def compare(original: list, decoded: list) -> dict:
    where = {}
    for number, frame in enumerate(original):
        where.setdefault(frame["fct"], []).append(number)
    totals = {"original_frames": len(original), "decoded_frames": len(decoded), "paired": 0, "identical": 0, "whole_frames_identical": 0,
              "fic_wrong": 0,
              "header_wrong": 0, "stream_bytes": 0, "stream_bytes_wrong": 0, "stream_bits_wrong": 0, "first_original": None}
    # Sub-channel data found in the original at any place: a demodulator that numbers its frames otherwise is not
    # taken for one that decodes wrongly. The multiplexes of the bench do not repeat their data.
    known = {content(frame): number for number, frame in reversed(list(enumerate(original)))}
    found = [known[content(f)] for f in decoded if f is not None and content(f) in known]
    totals["data_right"] = len(found)
    totals["first_data_right"] = min(found, default=None)
    last = -1
    for frame in decoded:
        if frame is None:
            continue
        # The next original frame with this count; the FIC settles which one when the stream holds more than one.
        options = [n for n in where.get(frame["fct"], []) if n > last]
        if not options:
            continue
        number = next((n for n in options if original[n]["fic"] == frame["fic"]), options[0])
        last = number
        wanted = original[number]
        totals["paired"] += 1
        if totals["first_original"] is None:
            totals["first_original"] = number
        fic_ok = frame["fic"] == wanted["fic"]
        header_ok = all(frame[name] == wanted[name] for name in ("fp", "mode", "fl")) and \
            {k: v[:2] + (len(v[2]),) for k, v in frame["streams"].items()} == \
            {k: v[:2] + (len(v[2]),) for k, v in wanted["streams"].items()}
        same = fic_ok and header_ok
        for ident, (_, _, data) in wanted["streams"].items():
            other = frame["streams"].get(ident, (0, 0, b""))[2]
            padded = other[:len(data)].ljust(len(data), b"\0")
            wrong = sum(a != b for a, b in zip(data, padded))
            totals["stream_bytes"] += len(data)
            totals["stream_bytes_wrong"] += wrong
            totals["stream_bits_wrong"] += bin(int.from_bytes(data, "big") ^ int.from_bytes(padded, "big")).count("1")
            same = same and wrong == 0 and len(other) == len(data)
        totals["fic_wrong"] += not fic_ok
        totals["header_wrong"] += not header_ok
        totals["identical"] += same
        totals["whole_frames_identical"] += frame["raw"] == wanted["raw"]
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("original")
    parser.add_argument("decoded")
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args()
    totals = compare(frames_of(options.original), frames_of(options.decoded))
    print(json.dumps(totals) if options.json else "\n".join(f"{k}: {v}" for k, v in totals.items()))
    return 0 if totals["decoded_frames"] and totals["identical"] == totals["decoded_frames"] else 1


if __name__ == "__main__":
    sys.exit(main())
