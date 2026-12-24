# =============================================================================
# SYNWAVE - python/synwave_analyzer/sources.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Capture from receivers other than the RTL-SDR: HackRF, Airspy and anything SoapySDR drives. All optional, all reception.

HackRF and Airspy are read with their own programs (`hackrf_transfer -r`, `airspy_rx -r`), SoapySDR with its Python
module, which is imported only when asked for. Nothing here has a transmit path: the HackRF program is only ever given
`-r` (receive), with its amplifier and antenna power off. None of the three has been tried with a real device.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .iq import IqBlock, decode
from .measure import MeasureError
from .receiver import ReceiverConfig


def hackrf_command(config: ReceiverConfig, count: int, path: str) -> list[str]:
    return [
        *config.hackrf_command,
        "-r", path,
        "-f", str(config.frequency_hz + config.tune_offset_hz),
        "-s", str(config.sample_rate_hz),
        "-n", str(count),
        "-l", str(config.hackrf_lna_db),
        "-g", str(min(62, 2 * round(config.gain_db / 2))),
        "-a", "0",
        "-p", "0",
    ]


def airspy_command(config: ReceiverConfig, count: int, path: str) -> list[str]:
    return [
        *config.airspy_command,
        "-r", path,
        "-f", f"{(config.frequency_hz + config.tune_offset_hz) / 1e6:.6f}",
        "-a", str(config.sample_rate_hz),
        "-t", "2",
        "-n", str(count),
        "-g", str(min(21, round(config.gain_db))),
    ]


def _run_to_file(command_of, config: ReceiverConfig, count: int, pair_bytes: int) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "block.iq"
        command = command_of(config, count, str(path))
        try:
            done = subprocess.run(command, capture_output=True, check=False, timeout=15.0 + 2.0 * count / config.sample_rate_hz)
        except FileNotFoundError as error:
            raise MeasureError(f"{command[0]} was not found") from error
        except (OSError, subprocess.TimeoutExpired) as error:
            raise MeasureError(f"{command[0]} did not run: {error}") from error
        data = path.read_bytes() if path.is_file() else b""
    if done.returncode != 0 or len(data) < pair_bytes * count:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise MeasureError(f"{command[0]} gave {len(data) // pair_bytes} of {count} samples: {lines[-1] if lines else 'no message'}")
    return data[: pair_bytes * count]


def soapy_capture(config: ReceiverConfig, count: int, soapy=None) -> IqBlock:
    """One block through SoapySDR. `soapy` stands in for the module in the tests."""
    if soapy is None:
        try:
            import SoapySDR as soapy  # type: ignore[import-not-found]
        except ImportError as error:
            raise MeasureError("the SoapySDR Python module is not installed") from error
    rx = soapy.SOAPY_SDR_RX
    out = np.zeros(count, np.complex64)
    try:
        device = soapy.Device(config.soapy_args)
        device.setSampleRate(rx, 0, float(config.sample_rate_hz))
        device.setFrequency(rx, 0, float(config.frequency_hz + config.tune_offset_hz))
        device.setGainMode(rx, 0, False)
        device.setGain(rx, 0, float(config.gain_db))
        stream = device.setupStream(rx, soapy.SOAPY_SDR_CF32)
        try:
            device.activateStream(stream)
            got = 0
            while got < count:
                result = device.readStream(stream, [out[got:]], count - got, timeoutUs=2_000_000)
                if result.ret <= 0:
                    raise MeasureError(f"SoapySDR gave {got} of {count} samples (code {result.ret})")
                got += result.ret
            device.deactivateStream(stream)
        finally:
            device.closeStream(stream)
    except MeasureError:
        raise
    except Exception as error:  # the module raises plain RuntimeError and friends for anything the driver refuses
        raise MeasureError(f"SoapySDR failed: {error}") from error
    if not np.all(np.isfinite(out)):
        raise MeasureError("a sample is not finite")
    clipped = float(np.count_nonzero((np.abs(out.real) >= 1.0) | (np.abs(out.imag) >= 1.0))) / count
    return IqBlock(out.astype(np.complex128).tolist(), float(config.sample_rate_hz),
                   float(config.frequency_hz + config.tune_offset_hz), "soapysdr", clipped)


def capture(config: ReceiverConfig, count: int | None = None) -> IqBlock:
    """One block from the receiver of the settings."""
    count = config.block_samples if count is None else count
    if config.device == "soapysdr":
        return soapy_capture(config, count)
    if config.device == "hackrf":
        data, fmt = _run_to_file(hackrf_command, config, count, 2), "cs8"
    elif config.device == "airspy":
        data, fmt = _run_to_file(airspy_command, config, count, 4), "cs16"
    else:
        from .receiver import capture as rtl_capture

        return rtl_capture(config, count)
    samples, clipped = decode(data, fmt)
    return IqBlock(samples, float(config.sample_rate_hz), float(config.frequency_hz + config.tune_offset_hz), config.device, clipped)
