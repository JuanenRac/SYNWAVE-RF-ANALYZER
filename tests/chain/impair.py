# =============================================================================
# SYNWAVE - tests/chain/impair.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Damages a recording of complex float samples in a controlled, SIMULATED way, and writes it as cu8 or cf32.

    python tests/chain/impair.py IN.cf32 OUT.cu8 [--snr DB] [--offset HZ] [--ppm N] [--echo DELAY:DB] [--delay N] [--seed N] [--tone HZ:DB]

SNR is signal power over noise power in the whole 2.048 MHz. The clock error resamples by windowed sinc interpolation.
"""
from __future__ import annotations

import argparse

import numpy as np

RATE = 2_048_000


def resample(samples: np.ndarray, ppm: float, taps: int = 16) -> np.ndarray:
    """What a receiver whose sample clock runs `ppm` parts per million fast would record."""
    length = len(samples)
    samples = np.concatenate((np.zeros(taps), samples, np.zeros(taps)))  # nothing is cut off at either end
    times = taps + np.arange(int(length * (1 + ppm * 1e-6))) / (1 + ppm * 1e-6)
    times = times[times < length + taps - 1]
    out = np.zeros(len(times), dtype=np.complex128)
    for first in range(0, len(times), 65536):
        t = times[first:first + 65536]
        base = np.floor(t).astype(np.int64)
        lags = np.arange(-taps + 1, taps + 1)
        x = (t - base)[:, None] - lags[None, :]
        kernel = np.sinc(x) * (0.54 + 0.46 * np.cos(np.pi * x / taps))
        out[first:first + 65536] = (samples[base[:, None] + lags[None, :]] * kernel).sum(axis=1)
    return out


def impair(samples: np.ndarray, snr_db: float | None = None, offset_hz: float = 0.0, ppm: float = 0.0,
           echo: tuple[int, float] | None = None, delay: int = 0, seed: int = 1,
           tone: tuple[float, float] | None = None) -> np.ndarray:
    out = np.asarray(samples, dtype=np.complex128)
    if echo is not None:
        lag, level = echo
        second = np.concatenate((np.zeros(lag), out[:len(out) - lag]))
        out = out + second * 10 ** (level / 20) * np.exp(1j * 1.1)
    if ppm:
        out = resample(out, ppm)
    out = np.concatenate((np.zeros(delay, dtype=out.dtype), out))
    power = float(np.mean(np.abs(out[delay:]) ** 2))
    if offset_hz:
        out = out * np.exp(2j * np.pi * offset_hz / RATE * np.arange(len(out)))
    if tone is not None:
        # An unmodulated carrier: its frequency from the centre and its power over that of one of the 1536 carriers.
        frequency, level = tone
        amplitude = np.sqrt(power / 1536 * 10 ** (level / 10))
        out = out + amplitude * np.exp(2j * np.pi * frequency / RATE * np.arange(len(out)))
    if snr_db is not None:
        source = np.random.default_rng(seed)
        sigma = np.sqrt(power / 10 ** (snr_db / 10) / 2)
        out = out + sigma * (source.standard_normal(len(out)) + 1j * source.standard_normal(len(out)))
    return out


def write(path: str, samples: np.ndarray) -> None:
    if path.endswith(".cf32"):
        samples.astype(np.complex64).tofile(path)
        return
    # 8 bits: the level leaves room for the peaks of OFDM and the noise, as a tuner with a fixed gain would.
    rms = float(np.sqrt(np.mean(np.abs(samples) ** 2)))
    scale = 32.0 / rms if rms > 0 else 1.0
    values = np.empty(2 * len(samples))
    values[0::2], values[1::2] = samples.real * scale, samples.imag * scale
    np.clip(np.floor(values + 128.0), 0, 255).astype(np.uint8).tofile(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input")
    parser.add_argument("output")
    parser.add_argument("--snr", type=float)
    parser.add_argument("--offset", type=float, default=0.0)
    parser.add_argument("--ppm", type=float, default=0.0)
    parser.add_argument("--tone", help="frequency in Hz and level in dB over one carrier, for example 200300:3")
    parser.add_argument("--echo", help="delay in samples and level in dB, for example 200:-6")
    parser.add_argument("--delay", type=int, default=0)
    parser.add_argument("--seed", type=int, default=1)
    options = parser.parse_args()
    samples = np.fromfile(options.input, dtype=np.complex64)
    echo = None
    if options.echo:
        lag, level = options.echo.split(":")
        echo = (int(lag), float(level))
    tone = None
    if options.tone:
        frequency, level = options.tone.split(":")
        tone = (float(frequency), float(level))
    write(options.output,
          impair(samples, options.snr, options.offset, options.ppm, echo, options.delay, options.seed, tone))


if __name__ == "__main__":
    main()
