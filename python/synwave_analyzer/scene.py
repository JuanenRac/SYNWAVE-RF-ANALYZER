# =============================================================================
# SYNWAVE - python/synwave_analyzer/scene.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""SYNTHETIC IQ of one station, for tests and for trying the interface without a receiver. Nothing is received.

In band III it is a DAB multiplex with a test pattern and the identification of two simulated transmitters; anywhere else,
an FM station. A `Scene` holds one of each, and the fault being tried.
"""
from __future__ import annotations

import cmath
import math
from dataclasses import replace

from .dab import eti, modulator, pattern, tables
from .fm import synthesize_fm
from .iq import IqBlock
from .measure import MeasureError
from .rds import group_bits, station_groups, waveform
from .receiver import ReceiverConfig
from .synth import PortableNoise


#: SNR of the synthetic multiplex: clean enough to pass both spectrum masks, so a trial raises no alarm.
DAB_SNR_DB = 50.0
#: The stations of a scene, unless the settings name another frequency of the same band.
FM_STATION_HZ = 98_000_000
DAB_STATION_HZ = 227_360_000
#: SIMULATED faults for trying the measurements and their alarms.
FAULTS = ("none", "weak_signal", "echo", "spectral_regrowth", "frequency_error", "over_deviation", "no_tii")
#: (main id, sub id, level in dB, delay in microseconds): two transmitters of a simulated single frequency network.
TRANSMITTERS = ((12, 3, 0.0, 0.0), (41, 9, -12.0, 40.0))
#: Transmission frames made and then repeated: two, so that the identification is in every other one.
_MADE_FRAMES = 2


def _is_dab(frequency_hz: float) -> bool:
    return 174_000_000 <= frequency_hz <= 240_000_000


class Scene:
    """One simulated FM station and one simulated DAB multiplex, and the fault being tried."""

    def __init__(self, frequency_hz: int = FM_STATION_HZ) -> None:
        self.fm_hz = FM_STATION_HZ if _is_dab(frequency_hz) else frequency_hz
        self.dab_hz = frequency_hz if _is_dab(frequency_hz) else DAB_STATION_HZ
        self.fault = "none"

    def block(self, config: ReceiverConfig, center_hz: float | None = None) -> IqBlock:
        """What a receiver set as `config` sees: the station of the band it is tuned to."""
        tuned = config.frequency_hz + config.tune_offset_hz if center_hz is None else center_hz
        station = self.dab_hz if _is_dab(config.frequency_hz) else self.fm_hz
        return synthetic_block(replace(config, frequency_hz=station), center_hz=tuned, fault=self.fault)


def synthetic_dab(config: ReceiverConfig, center_hz: float, count: int, seed: int = 1, fault: str = "none") -> IqBlock:
    """The test multiplex of `dab-synth` at `frequency_hz`, seen by a receiver tuned to `center_hz`."""
    rate = float(config.sample_rate_hz)
    oversample = config.sample_rate_hz // tables.SAMPLE_RATE_HZ
    if config.sample_rate_hz % tables.SAMPLE_RATE_HZ or oversample not in (1, 2, 4):
        raise MeasureError("a synthetic DAB signal needs 2.048, 4.096 or 8.192 MS/s (dab_receiver.json)")
    stream = pattern.eti_stream(_MADE_FRAMES * tables.CIFS_PER_FRAME)
    once = modulator.modulate(eti.read_stream(stream), oversample, 64, () if fault == "no_tii" else TRANSMITTERS)
    # The time interleaver runs around the input, so the frames can be repeated.
    samples = (once * (count // len(once) + 1))[:count]
    offset = config.frequency_hz - center_hz + (2000.0 if fault == "frequency_error" else 0.0)
    echo = (round(280e-6 * rate), -3.0) if fault == "echo" else None
    samples = modulator.impair(samples, rate, 9.0 if fault == "weak_signal" else DAB_SNR_DB, offset, 0, seed, echo,
                               0.06 if fault == "spectral_regrowth" else 0.0)
    return IqBlock(samples, rate, center_hz, "synthetic")


def synthetic_block(config: ReceiverConfig, *, level: float = 0.5, noise: float = 0.005, count: int | None = None, seed: int = 1,
                    center_hz: float | None = None, fault: str = "none") -> IqBlock:
    """A station at `frequency_hz` with a tone, a pilot and RDS (name SIMULATE), tuned `tune_offset_hz` above it, with noise.

    `center_hz` tunes elsewhere; a station outside what is then seen leaves only the noise.
    """
    if fault == "weak_signal":
        noise = max(noise, level / 3.0)
    center = float(config.frequency_hz + config.tune_offset_hz) if center_hz is None else float(center_hz)
    count = config.block_samples if count is None else count
    rate = float(config.sample_rate_hz)
    offset = config.frequency_hz - center
    generator = PortableNoise(seed)
    if abs(offset) > rate / 2.0 - 100_000.0:
        return IqBlock([complex(generator.gauss(noise), generator.gauss(noise)) for _ in range(count)], rate, center, "synthetic")
    if 174_000_000 <= config.frequency_hz <= 240_000_000:
        return synthetic_dab(config, center, count, seed, fault)
    bits = [b for group in station_groups(0xF201, "SIMULATE", "SYNTHETIC signal, nothing is received", pty=10) for b in group_bits(group)]
    carrier = synthesize_fm(rate, count, mono_hz=80000.0 if fault == "over_deviation" else 30000.0, pilot_hz=6750.0,
                            extra=waveform(bits, rate, count, 3000.0))
    step = 2.0 * math.pi * (offset + (3000.0 if fault == "frequency_error" else 0.0)) / rate
    samples = [level * s * cmath.exp(1j * step * i) + complex(generator.gauss(noise), generator.gauss(noise)) for i, s in enumerate(carrier)]
    if fault == "spectral_regrowth":
        # A spurious emission 400 kHz above the carrier, or below it where the recording ends before that.
        spur = offset + (400_000.0 if offset + 400_000.0 < rate / 2.0 else -400_000.0)
        turn = 2.0 * math.pi * spur / rate
        samples = [s + 0.05 * level * cmath.exp(1j * turn * i) for i, s in enumerate(samples)]
    return IqBlock(samples, rate, center, "synthetic")
