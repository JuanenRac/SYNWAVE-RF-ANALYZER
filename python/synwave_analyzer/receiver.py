# =============================================================================
# SYNWAVE - python/synwave_analyzer/receiver.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Settings of the receiving side (receiver.json) and capture with the `rtl_sdr` program; other receivers are in sources.py.
Reception only."""
from __future__ import annotations

import json
import math
import re
import subprocess
from dataclasses import MISSING, dataclass, field, fields, replace
from pathlib import Path

from .config import ConfigError
from .iq import IqBlock, decode
from .measure import MeasureError

DEFAULT_PATH = Path(__file__).with_name("receiver.json")
DEVICES = ("rtl-sdr", "hackrf", "airspy", "soapysdr")
#: Rates an Airspy R2 or Mini offers that a block can be measured at.
AIRSPY_RATES_HZ = (2_500_000, 3_000_000, 6_000_000)


@dataclass(frozen=True)
class ReceiverConfig:
    #: Frequency to look at.
    frequency_hz: int
    sample_rate_hz: int
    #: Fixed tuner gain. Automatic gain is not offered: levels would not be comparable.
    gain_db: float
    ppm: int
    #: The tuner is set this far above `frequency_hz`, away from the spike every direct-conversion receiver has at its centre.
    tune_offset_hz: int
    device_index: int
    block_seconds: float
    fft_size: int
    averages: int
    waterfall_rows: int
    channel_width_hz: float
    interval_s: float
    listen_host: str
    listen_port: int
    #: SHA-256 of the bearer token, lower-case hexadecimal; empty for none, which is only accepted on this computer.
    token_sha256: str
    #: Program and first arguments, as a list.
    rtl_sdr_command: list[str]
    #: A signal is listed when its bins stand this far above the floor of the spectrum.
    detect_threshold_db: float = 10.0
    #: Narrower stretches are not listed (spurs, the spike at the centre of the receiver).
    detect_min_width_hz: float = 5000.0
    #: Which receiver `serve --rtl` and friends read; only the RTL-SDR is the default.
    device: str = "rtl-sdr"
    hackrf_command: list[str] = field(default_factory=lambda: ["hackrf_transfer"])
    airspy_command: list[str] = field(default_factory=lambda: ["airspy_rx"])
    #: LNA gain of a HackRF (0 to 40 in steps of 8); `gain_db` is its VGA gain. Its RF amplifier stays off.
    hackrf_lna_db: int = 16
    #: Device arguments given to SoapySDR, for instance "driver=lime".
    soapy_args: str = ""
    #: Frequencies whose level is given apart, at most 8.
    markers_hz: list[float] = field(default_factory=list)
    #: De-emphasis of the demodulated audio: 50 in Europe, 75 in the Americas, 0 for none.
    audio_deemphasis_us: float = 50.0
    #: The parts of a report that can be switched off (also at run time, see the service).
    dab_tii: bool = True
    dab_constellation: bool = True
    dab_impulse_response: bool = True
    dab_mask: bool = True
    dab_mask_trace: bool = True
    #: The FM figures, composite spectrum and RDS of a report; off, `fm` says so and nothing is demodulated.
    fm_figures: bool = True
    fm_mask: bool = True
    #: Whether a client may put SIMULATED faults in the synthetic signal; never anything on a received one.
    simulation_faults: bool = True
    #: A recording that `serve --synthetic` plays instead of the synthetic signal; empty for none.
    replay_file: str = ""
    #: Live demodulation to ETI in the service, on a SIMULATED input; off unless switched on (also at run time).
    iq2eti: bool = False
    #: Whether the calibration applies while its file says nothing; off as it comes.
    calibration: bool = False
    #: File of the calibration profiles; empty for ~/.synwave/analyzer_calibration.json.
    calibration_file: str = ""
    #: Occupancy (ITU-R SM.443) and mask of ITU-R SM.1268 of the FM station tuned; off as it comes.
    fm_itu: bool = False
    #: History of deviation and MPX power of the FM station tuned; off as it comes.
    fm_history: bool = False
    #: Length of each line of that history.
    fm_history_interval_s: float = 60.0
    #: Folder where it is kept, one file for each day; empty keeps it in memory only.
    fm_history_dir: str = ""
    #: Days of that history kept on disk; 0 keeps everything.
    fm_history_days: int = 0
    #: Whether the service runs measurement campaigns while their file says nothing; off as it comes.
    campaigns: bool = False
    #: File of the campaigns; empty for ~/.synwave/analyzer_campaigns.json.
    campaign_file: str = ""
    #: Folder of the runs; empty for ~/.synwave/analyzer_campaigns.
    campaign_dir: str = ""
    #: Runs kept of each campaign; 0 keeps everything.
    campaign_keep_runs: int = 0
    #: Transmission mode of the live demodulation, 1 to 4.
    iq2eti_mode: int = 1
    #: The demodulator program built from this repository (`synwave-iq2eti`), and first arguments.
    iq2eti_command: list[str] = field(default_factory=lambda: ["synwave-iq2eti"])

    def __post_init__(self) -> None:
        def need(ok: bool, name: str) -> None:
            if not ok:
                raise ConfigError(f"{name} is out of range")

        need(24_000_000 <= self.frequency_hz <= 1_766_000_000, "frequency_hz")
        need(self.device in DEVICES, "device")
        rate = self.sample_rate_hz
        need({
            "rtl-sdr": 225_001 <= rate <= 300_000 or 900_001 <= rate <= 2_400_000,
            "hackrf": 2_000_000 <= rate <= 8_000_000,
            "airspy": rate in AIRSPY_RATES_HZ,
            "soapysdr": 225_001 <= rate <= 8_000_000,
        }.get(self.device, False), "sample_rate_hz")
        need(self.hackrf_lna_db in range(0, 41, 8), "hackrf_lna_db")
        need(bool(self.hackrf_command), "hackrf_command")
        need(bool(self.airspy_command), "airspy_command")
        need(len(self.markers_hz) <= 8 and all(24_000_000 <= m <= 1_766_000_000 for m in self.markers_hz), "markers_hz")
        need(self.audio_deemphasis_us in (0, 50, 75), "audio_deemphasis_us")
        need(0 < self.gain_db <= 50, "gain_db")
        need(-1000 <= self.ppm <= 1000, "ppm")
        need(abs(self.tune_offset_hz) + self.channel_width_hz / 2 <= self.sample_rate_hz / 2, "tune_offset_hz")
        need(self.device_index >= 0, "device_index")
        need(0.05 <= self.block_seconds <= 70, "block_seconds")
        need(self.fft_size in (256, 512, 1024, 2048, 4096), "fft_size")
        need(1 <= self.averages <= 256, "averages")
        need(1 <= self.waterfall_rows <= 600, "waterfall_rows")
        need(self.channel_width_hz > 0, "channel_width_hz")
        need(0.1 <= self.interval_s <= 3600, "interval_s")
        need(0 <= self.listen_port <= 65535, "listen_port")
        need(bool(self.listen_host), "listen_host")
        need(self.token_sha256 == "" or re.fullmatch(r"[0-9a-f]{64}", self.token_sha256) is not None, "token_sha256")
        need(bool(self.rtl_sdr_command), "rtl_sdr_command")
        need(self.iq2eti_mode in (1, 2, 3, 4), "iq2eti_mode")
        need(1 <= self.fm_history_interval_s <= 3600, "fm_history_interval_s")
        need(self.fm_history_days >= 0, "fm_history_days")
        need(self.campaign_keep_runs >= 0, "campaign_keep_runs")
        need(bool(self.iq2eti_command), "iq2eti_command")
        need(3 <= self.detect_threshold_db <= 60, "detect_threshold_db")
        need(0 <= self.detect_min_width_hz <= 1_000_000, "detect_min_width_hz")

    @property
    def block_samples(self) -> int:
        return int(self.sample_rate_hz * self.block_seconds)


def parse(raw: object) -> ReceiverConfig:
    if not isinstance(raw, dict):
        raise ConfigError("the configuration has to be an object")
    names = {f.name: str(f.type) for f in fields(ReceiverConfig)}
    required = {f.name for f in fields(ReceiverConfig) if f.default is MISSING and f.default_factory is MISSING}
    unknown, missing = sorted(set(raw) - set(names)), sorted(required - set(raw))
    if unknown or missing:
        raise ConfigError(f"unknown keys: {unknown}; missing keys: {missing}")
    values = {}
    for name, kind in names.items():
        if name not in raw:
            continue
        value = raw[name]
        if kind in ("int", "float"):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ConfigError(f"{name} has to be a finite number")
            if kind == "int" and int(value) != value:
                raise ConfigError(f"{name} has to be a whole number")
            values[name] = int(value) if kind == "int" else float(value)
        elif kind == "bool":
            if not isinstance(value, bool):
                raise ConfigError(f"{name} has to be true or false")
            values[name] = value
        elif kind == "str":
            if not isinstance(value, str):
                raise ConfigError(f"{name} has to be a text")
            values[name] = value
        elif kind == "list[float]":
            if not isinstance(value, list) or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                                                      for v in value):
                raise ConfigError(f"{name} has to be a list of numbers")
            values[name] = [float(v) for v in value]
        else:
            if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
                raise ConfigError(f"{name} has to be a list of texts")
            values[name] = list(value)
    return ReceiverConfig(**values)


def load(path: Path | str = DEFAULT_PATH, **overrides: object) -> ReceiverConfig:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ConfigError(f"cannot read {path}: {error}") from error
    config = parse(raw)
    given = {k: v for k, v in overrides.items() if v is not None}
    return replace(config, **given) if given else config


def capture_command(config: ReceiverConfig, count: int) -> list[str]:
    return [
        *config.rtl_sdr_command,
        "-d", str(config.device_index),
        "-f", str(config.frequency_hz + config.tune_offset_hz),
        "-s", str(config.sample_rate_hz),
        "-g", f"{config.gain_db:g}",
        "-p", str(config.ppm),
        "-n", str(count),
        "-",
    ]


def capture_bytes(config: ReceiverConfig, count: int | None = None) -> bytes:
    """Raw cu8 bytes of one block. Fails rather than return less than was asked."""
    count = config.block_samples if count is None else count
    try:
        done = subprocess.run(capture_command(config, count), capture_output=True, check=False,
                              timeout=15.0 + 2.0 * count / config.sample_rate_hz)
    except FileNotFoundError as error:
        raise MeasureError("rtl_sdr was not found: install the rtl-sdr package") from error
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MeasureError(f"rtl_sdr did not run: {error}") from error
    if done.returncode != 0 or len(done.stdout) < 2 * count:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise MeasureError(f"rtl_sdr gave {len(done.stdout) // 2} of {count} samples: {lines[-1] if lines else 'no message'}")
    return done.stdout[: 2 * count]


def capture(config: ReceiverConfig, count: int | None = None) -> IqBlock:
    samples, clipped = decode(capture_bytes(config, count), "cu8")
    return IqBlock(samples, float(config.sample_rate_hz), float(config.frequency_hz + config.tune_offset_hz), "rtl-sdr", clipped)
