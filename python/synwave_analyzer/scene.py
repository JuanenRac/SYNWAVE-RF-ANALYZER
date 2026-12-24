# =============================================================================
# SYNWAVE - python/synwave_analyzer/scene.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""SYNTHETIC IQ of one FM station, for tests and for trying the interface without a receiver. Nothing is received."""
from __future__ import annotations

import cmath
import math

from .fm import synthesize_fm
from .iq import IqBlock
from .rds import group_bits, station_groups, waveform
from .receiver import ReceiverConfig
from .synth import PortableNoise


def synthetic_block(config: ReceiverConfig, *, level: float = 0.5, noise: float = 0.005, count: int | None = None, seed: int = 1) -> IqBlock:
    """A station at `frequency_hz` with a tone, a pilot and RDS (name SIMULATE), tuned `tune_offset_hz` above it, with noise."""
    count = config.block_samples if count is None else count
    rate = float(config.sample_rate_hz)
    bits = [b for group in station_groups(0xF201, "SIMULATE", "SYNTHETIC signal, nothing is received", pty=10) for b in group_bits(group)]
    carrier = synthesize_fm(rate, count, mono_hz=30000.0, pilot_hz=6750.0, extra=waveform(bits, rate, count, 3000.0))
    step = -2.0 * math.pi * config.tune_offset_hz / rate
    generator = PortableNoise(seed)
    samples = [level * s * cmath.exp(1j * step * i) + complex(generator.gauss(noise), generator.gauss(noise)) for i, s in enumerate(carrier)]
    return IqBlock(samples, rate, float(config.frequency_hz + config.tune_offset_hz), "synthetic")
