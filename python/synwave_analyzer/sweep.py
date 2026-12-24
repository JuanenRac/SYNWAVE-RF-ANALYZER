# =============================================================================
# SYNWAVE - python/synwave_analyzer/sweep.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""A band wider than the receiver sees at once: one tuning after another, the middle of each kept. Reception only.

The tunings are not taken at the same time, so something that comes and goes can be missed. The bins at the centre of each
tuning, where the receiver adds its own spike, are filled from their neighbours.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace

from .iq import IqBlock
from .measure import MeasureError
from .receiver import ReceiverConfig
from .signals import detect
from .spectrum import db, power_spectrum

#: Part of each tuning that is kept: the filter of the receiver rolls off towards the ends.
USABLE = 0.75
#: Bins on each side of the centre that are replaced.
SPIKE_BINS = 2
MAX_TUNINGS = 1000


@dataclass(frozen=True)
class Sweep:
    first_hz: float
    bin_hz: float
    power: list[float]
    enbw_bins: float
    tunings: int
    clipped_fraction: float
    origin: str

    @property
    def simulated(self) -> bool | None:
        return None if self.origin == "recording" else self.origin == "synthetic"

    def signals(self, config: ReceiverConfig) -> list[dict]:
        return detect(self.first_hz, self.bin_hz, self.power, self.enbw_bins, config.detect_threshold_db,
                      config.detect_min_width_hz)

    def csv(self) -> str:
        simulated = {True: "true", False: "false", None: ""}[self.simulated]
        rows = (f"{self.first_hz + i * self.bin_hz:.0f},{db(p):.2f},{simulated}" for i, p in enumerate(self.power))
        return "frequency_hz,level_dbfs,simulated\n" + "\n".join(rows) + "\n"


def sweep(config: ReceiverConfig, start_hz: float, stop_hz: float, capture: Callable[[ReceiverConfig, float], IqBlock]) -> Sweep:
    """`capture(config, center_hz)` gives one block tuned to `center_hz`."""
    if not 24_000_000 <= start_hz < stop_hz <= 1_766_000_000:
        raise MeasureError("the sweep needs 24 MHz <= start < stop <= 1766 MHz")
    size = config.fft_size
    bin_hz = config.sample_rate_hz / size
    half = int(size * USABLE / 2)
    step = 2 * half
    wanted = int(math.ceil((stop_hz - start_hz) / bin_hz))
    tunings = -(-wanted // step)
    if tunings > MAX_TUNINGS:
        raise MeasureError(f"the band needs {tunings} tunings, more than {MAX_TUNINGS}")
    power: list[float] = []
    clipped, origins, enbw = 0.0, set(), 1.0
    for index in range(tunings):
        center = start_hz + (index * step + half) * bin_hz
        block = capture(replace(config, tune_offset_hz=0), float(round(center)))
        spectrum = power_spectrum(block.samples, block.sample_rate_hz, size, config.averages)
        values = list(spectrum.power)
        middle = size // 2
        edge = (values[middle - SPIKE_BINS - 1] + values[middle + SPIKE_BINS + 1]) / 2.0
        values[middle - SPIKE_BINS:middle + SPIKE_BINS + 1] = [edge] * (2 * SPIKE_BINS + 1)
        power += values[middle - half:middle + half]
        clipped = max(clipped, block.clipped_fraction)
        origins.add(block.origin)
        enbw = spectrum.enbw_bins
    origin = origins.pop() if len(origins) == 1 else "recording"
    return Sweep(float(start_hz), bin_hz, power[:wanted], enbw, tunings, clipped, origin)
