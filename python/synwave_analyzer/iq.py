# =============================================================================
# SYNWAVE - python/synwave_analyzer/iq.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""IQ recordings: raw interleaved I and Q in a file, with what is known about it in `<file>.json` beside it.

Levels read from them are relative to the full scale of the format. Nothing here is calibrated: they are not power in dBm.
"""
from __future__ import annotations

import json
import math
import sys
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .measure import MeasureError

#: cu8 is what `rtl_sdr` writes.
FORMATS = {"cu8": ("B", 127.4, 128.0), "cs8": ("b", 0.0, 128.0), "cs16": ("h", 0.0, 32768.0), "cf32": ("f", 0.0, 1.0)}
#: Where the samples come from. "recording" is a file of unknown origin.
ORIGINS = ("synthetic", "rtl-sdr", "hackrf", "airspy", "soapysdr", "recording")


@dataclass(frozen=True)
class IqBlock:
    samples: list[complex]
    sample_rate_hz: float
    center_hz: float | None
    origin: str
    #: Fraction of the values at the ends of the range of the format.
    clipped_fraction: float = 0.0

    @property
    def simulated(self) -> bool | None:
        """None when nobody knows where the samples came from."""
        return None if self.origin == "recording" else self.origin == "synthetic"


def decode(data: bytes, fmt: str) -> tuple[list[complex], float]:
    """(samples, clipped fraction) of raw bytes; a trailing incomplete pair is left out."""
    if fmt not in FORMATS:
        raise MeasureError(f"unknown IQ format {fmt}")
    code, zero, scale = FORMATS[fmt]
    values = array(code)
    pair = 2 * values.itemsize
    values.frombytes(data[: len(data) - len(data) % pair])
    if sys.byteorder == "big" and values.itemsize > 1:
        values.byteswap()
    if not values:
        raise MeasureError("no samples")
    if fmt == "cf32":
        if not all(map(math.isfinite, values)):
            raise MeasureError("a sample is not finite")
        clipped = sum(1 for v in values if abs(v) >= 1.0)
    else:
        low, high = {"cu8": (0, 255), "cs8": (-128, 127), "cs16": (-32768, 32767)}[fmt]
        clipped = values.count(low) + values.count(high)
    real = [(v - zero) / scale for v in values]
    return list(map(complex, real[0::2], real[1::2])), clipped / len(values)


def encode(samples: Sequence[complex], fmt: str) -> bytes:
    if fmt not in FORMATS:
        raise MeasureError(f"unknown IQ format {fmt}")
    code, zero, scale = FORMATS[fmt]
    flat = [part for s in samples for part in (s.real, s.imag)]
    if fmt == "cf32":
        values = array(code, flat)
    else:
        low, high = {"cu8": (0, 255), "cs8": (-128, 127), "cs16": (-32768, 32767)}[fmt]
        values = array(code, (max(low, min(high, round(v * scale + zero))) for v in flat))
    if sys.byteorder == "big" and values.itemsize > 1:
        values.byteswap()
    return values.tobytes()


def format_of(path: Path) -> str:
    fmt = path.suffix.lstrip(".").lower()
    if fmt not in FORMATS:
        raise MeasureError(f"the file name has to end in one of: {', '.join(FORMATS)}")
    return fmt


def sidecar(path: Path) -> Path:
    return path.with_name(path.name + ".json")


def write_file(path: Path | str, data: bytes, sample_rate_hz: float, center_hz: float | None, origin: str) -> None:
    path = Path(path)
    format_of(path)
    if origin not in ORIGINS:
        raise MeasureError(f"unknown origin {origin}")
    path.write_bytes(data)
    meta = {"sample_rate_hz": sample_rate_hz, "center_hz": center_hz, "origin": origin}
    sidecar(path).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


def read_file(path: Path | str, sample_rate_hz: float | None = None, max_samples: int | None = None, offset: int = 0) -> IqBlock:
    """Read a recording from sample `offset`. The sample rate comes from the sidecar file, or from the caller."""
    path = Path(path)
    fmt = format_of(path)
    meta: dict = {}
    if sidecar(path).is_file():
        try:
            meta = json.loads(sidecar(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise MeasureError(f"cannot read {sidecar(path)}: {error}") from error
        if not isinstance(meta, dict):
            raise MeasureError(f"{sidecar(path)} has to hold an object")
    rate = meta.get("sample_rate_hz", sample_rate_hz)
    center = meta.get("center_hz")
    origin = meta.get("origin", "recording")
    if not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= 0:
        raise MeasureError("the sample rate of the file is not known")
    if center is not None and (not isinstance(center, (int, float)) or not math.isfinite(center) or center < 0):
        raise MeasureError("the centre frequency of the file is not valid")
    if origin not in ORIGINS:
        raise MeasureError(f"unknown origin {origin}")
    pair = 2 * array(FORMATS[fmt][0]).itemsize
    try:
        with path.open("rb") as handle:
            handle.seek(offset * pair)
            data = handle.read(-1 if max_samples is None else max_samples * pair)
    except OSError as error:
        raise MeasureError(f"cannot read {path}: {error}") from error
    samples, clipped = decode(data, fmt)
    return IqBlock(samples, float(rate), None if center is None else float(center), origin, clipped)
