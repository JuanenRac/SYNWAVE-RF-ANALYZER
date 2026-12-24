# =============================================================================
# SYNWAVE - python/synwave_analyzer/scene.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""SYNTHETIC IQ of one station, for tests and for trying the interface without a receiver. Nothing is received.

In band III it is a DAB multiplex with a test pattern; anywhere else, an FM station.
"""
from __future__ import annotations

import cmath
import math

from .dab import eti, modulator, pattern, tables
from .fm import synthesize_fm
from .iq import IqBlock
from .measure import MeasureError
from .rds import group_bits, station_groups, waveform
from .receiver import ReceiverConfig
from .synth import PortableNoise


#: SNR of the synthetic multiplex: clean enough to pass both spectrum masks, so a trial raises no alarm.
DAB_SNR_DB = 50.0


def synthetic_dab(config: ReceiverConfig, center_hz: float, count: int, seed: int = 1) -> IqBlock:
    """The test multiplex of `dab-synth` at `frequency_hz`, seen by a receiver tuned to `center_hz`."""
    rate = float(config.sample_rate_hz)
    oversample = config.sample_rate_hz // tables.SAMPLE_RATE_HZ
    if config.sample_rate_hz % tables.SAMPLE_RATE_HZ or oversample not in (1, 2, 4):
        raise MeasureError("a synthetic DAB signal needs 2.048, 4.096 or 8.192 MS/s (dab_receiver.json)")
    frames = count // (tables.TF * oversample) + 1
    stream = pattern.eti_stream(frames * tables.CIFS_PER_FRAME)
    samples = modulator.modulate(eti.read_stream(stream), oversample, 64)
    samples = modulator.impair(samples, rate, DAB_SNR_DB, config.frequency_hz - center_hz, 0, seed)
    return IqBlock(samples[:count], rate, center_hz, "synthetic")


def synthetic_block(config: ReceiverConfig, *, level: float = 0.5, noise: float = 0.005, count: int | None = None, seed: int = 1,
                    center_hz: float | None = None) -> IqBlock:
    """A station at `frequency_hz` with a tone, a pilot and RDS (name SIMULATE), tuned `tune_offset_hz` above it, with noise.

    `center_hz` tunes elsewhere; a station outside what is then seen leaves only the noise.
    """
    center = float(config.frequency_hz + config.tune_offset_hz) if center_hz is None else float(center_hz)
    count = config.block_samples if count is None else count
    rate = float(config.sample_rate_hz)
    offset = config.frequency_hz - center
    generator = PortableNoise(seed)
    if abs(offset) > rate / 2.0 - 100_000.0:
        return IqBlock([complex(generator.gauss(noise), generator.gauss(noise)) for _ in range(count)], rate, center, "synthetic")
    if 174_000_000 <= config.frequency_hz <= 240_000_000:
        return synthetic_dab(config, center, count, seed)
    bits = [b for group in station_groups(0xF201, "SIMULATE", "SYNTHETIC signal, nothing is received", pty=10) for b in group_bits(group)]
    carrier = synthesize_fm(rate, count, mono_hz=30000.0, pilot_hz=6750.0, extra=waveform(bits, rate, count, 3000.0))
    step = 2.0 * math.pi * offset / rate
    samples = [level * s * cmath.exp(1j * step * i) + complex(generator.gauss(noise), generator.gauss(noise)) for i, s in enumerate(carrier)]
    return IqBlock(samples, rate, center, "synthetic")
