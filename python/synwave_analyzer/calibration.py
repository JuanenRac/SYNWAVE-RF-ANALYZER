# =============================================================================
# SYNWAVE - python/synwave_analyzer/calibration.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Calibration against a reference given by the user: level (dBFS to dBm) and frequency (parts per million).

One profile for each antenna and attenuator, kept in a JSON file, off as it comes. A figure is absolute only while the
receiver is set as it was when the profile was made; otherwise it stays relative and the reason is said. Nothing is guessed.
"""
from __future__ import annotations

import json
import math
import os
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import ConfigError
from .fm_report import fm_report
from .iq import IqBlock
from .measure import MeasureError, hann
from .rds import RdsData
from .receiver import ReceiverConfig
from .spectrum import channel, power_spectrum

STORE_VERSION = 1
PROFILES_MAX = 32
TEXT_MAX = 60
#: A level reference has to stand this far above the floor, or it is not taken for one.
MIN_SNR_DB = 10.0
REFERENCE_DBM = (-150.0, 30.0)
ATTENUATOR_DB = (0.0, 120.0)
#: How far from the reference frequency a level profile holds (the response of a tuner changes with frequency).
DEFAULT_SPAN_HZ = 5_000_000.0
SPAN_HZ = (1_000.0, 100_000_000.0)
#: A frequency error beyond this is another signal, not the reference.
MAX_ERROR_PPM = 200.0
#: The carrier of a reference is looked for this far around its frequency.
SEARCH_HZ = 30_000.0
MAX_FFT = 1 << 19
METHODS = ("carrier", "fm_station")


def default_path() -> Path:
    return Path.home() / ".synwave" / "analyzer_calibration.json"


@dataclass(frozen=True)
class Conditions:
    """What the receiver was when a block was taken."""

    origin: str
    device_index: int
    gain_db: float
    lna_db: int
    ppm: int
    frequency_hz: float
    #: A file is being played: the gain it was taken with is not known.
    recording: bool = False


def conditions_of(config: ReceiverConfig, origin: str, recording: bool = False) -> Conditions:
    return Conditions(origin, config.device_index, config.gain_db, config.hackrf_lna_db, config.ppm,
                      float(config.frequency_hz), recording)


def level_reason(profile: dict | None, now: Conditions) -> str | None:
    """Why the level of `profile` does not hold `now`; None when it does."""
    if profile is None:
        return "no_profile"
    level = profile.get("level")
    if level is None:
        return "no_level"
    if now.recording:
        return "recording"
    if (level["origin"], level["device_index"]) != (now.origin, now.device_index):
        return "other_receiver"
    if level["gain_db"] != now.gain_db or (now.origin == "hackrf" and level["lna_db"] != now.lna_db):
        return "other_gain"
    if abs(now.frequency_hz - level["reference_hz"]) > profile["span_hz"]:
        return "other_frequency"
    return None


def frequency_reason(profile: dict | None, now: Conditions) -> str | None:
    if profile is None:
        return "no_profile"
    found = profile.get("frequency")
    if found is None:
        return "no_frequency"
    if now.recording:
        return "recording"
    if (found["origin"], found["device_index"]) != (now.origin, now.device_index):
        return "other_receiver"
    if found["ppm"] != now.ppm:
        return "other_ppm"
    return None


# --- measuring the reference ------------------------------------------------------------------------------------------


def _number(value: object, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ConfigError(f"{name} has to be a number from {low:g} to {high:g}")
    return float(value)


def _offset_of(block: IqBlock, reference_hz: float) -> float:
    if block.center_hz is None:
        raise MeasureError("the block does not say where the receiver was tuned")
    offset = reference_hz - block.center_hz
    if abs(offset) > block.sample_rate_hz / 2.0 - SEARCH_HZ:
        raise MeasureError("the reference is outside what the receiver sees: tune to it first")
    return offset


def measure_level(block: IqBlock, config: ReceiverConfig, reference_hz: object, reference_dbm: object,
                  recording: bool = False) -> dict:
    """The offset from dBFS to dBm, from a signal of `reference_dbm` at `reference_hz`."""
    reference_hz = _number(reference_hz, "reference_hz", 24e6, 1766e6)
    reference_dbm = _number(reference_dbm, "reference_dbm", *REFERENCE_DBM)
    if recording:
        raise MeasureError("a recording cannot be calibrated: the gain it was taken with is not known")
    if block.clipped_fraction > 0.001:
        raise MeasureError("the receiver is overloaded: lower the gain or add attenuation")
    offset = _offset_of(block, reference_hz)
    spectrum = power_spectrum(block.samples, block.sample_rate_hz, config.fft_size, config.averages)
    found = channel(spectrum, offset, config.channel_width_hz)
    if found.snr_estimate_db is None or found.snr_estimate_db < MIN_SNR_DB:
        raise MeasureError("no signal stands out at the reference frequency")
    now = conditions_of(config, block.origin)
    return {
        "offset_db": round(reference_dbm - found.power_dbfs, 2),
        "reference_dbm": reference_dbm,
        "reference_hz": reference_hz,
        "measured_dbfs": round(found.power_dbfs, 2),
        "gain_db": now.gain_db,
        "lna_db": now.lna_db,
        "origin": now.origin,
        "device_index": now.device_index,
    }


def carrier_offset(block: IqBlock, expected_hz: float) -> float:
    """The offset from the tuned frequency of the strongest line within `SEARCH_HZ` of `expected_hz`."""
    samples = np.asarray(block.samples, dtype=np.complex128)
    size = min(MAX_FFT, 1 << (len(samples).bit_length() - 1))
    if size < 4096:
        raise MeasureError("the block is too short to measure a frequency")
    power = np.abs(np.fft.fft(samples[:size] * np.asarray(hann(size)))) ** 2
    bin_hz = block.sample_rate_hz / size
    first, last = math.ceil((expected_hz - SEARCH_HZ) / bin_hz), math.floor((expected_hz + SEARCH_HZ) / bin_hz)
    around = power[np.arange(first, last + 1) % size]
    peak = int(np.argmax(around)) + first
    if around.max() < 100.0 * float(np.median(power)) or peak in (first, last):
        raise MeasureError("no carrier stands out near the reference frequency")
    low, mid, high = (math.log(max(float(power[(peak + k) % size]), 1e-30)) for k in (-1, 0, 1))
    curve = low - 2.0 * mid + high
    return (peak + (0.5 * (low - high) / curve if curve else 0.0)) * bin_hz


def measure_frequency(block: IqBlock, config: ReceiverConfig, reference_hz: object, method: object = "carrier",
                      recording: bool = False) -> dict:
    """The frequency error of the receiver, from a signal known to be at `reference_hz`: an unmodulated `carrier`, or an
    `fm_station`, whose mean frequency is its carrier."""
    reference_hz = _number(reference_hz, "reference_hz", 24e6, 1766e6)
    if method not in METHODS:
        raise ConfigError(f"method is one of {', '.join(METHODS)}")
    if recording:
        raise MeasureError("a recording cannot be calibrated")
    offset = _offset_of(block, reference_hz)
    if method == "carrier":
        seen = block.center_hz + carrier_offset(block, offset)
    else:
        report = fm_report(block.samples, block.sample_rate_hz, offset, block.simulated, RdsData(), with_mask=False)
        if report["status"] != "ok":
            raise MeasureError("there is no FM station at the reference frequency")
        seen = reference_hz + report["carrier_offset_hz"]
    error = (seen / reference_hz - 1.0) * 1e6
    if abs(error) > MAX_ERROR_PPM:
        raise MeasureError(f"an error of {error:.0f} ppm is not a receiver error: check the reference")
    now = conditions_of(config, block.origin)
    return {
        "error_ppm": round(error, 3),
        "reference_hz": reference_hz,
        "measured_hz": round(seen, 1),
        "method": method,
        "ppm": now.ppm,
        "origin": now.origin,
        "device_index": now.device_index,
    }


# --- profiles ---------------------------------------------------------------------------------------------------------


def _text(value: object, name: str, required: bool = False) -> str:
    if not isinstance(value, str) or len(value) > TEXT_MAX or not value.isprintable() or (required and not value.strip()):
        raise ConfigError(f"{name} is a text of up to {TEXT_MAX} characters" + (", not empty" if required else ""))
    return value.strip()


def _checked(profile: object) -> dict:
    """A profile read from the file, or an error: a damaged one never gives a figure."""
    keys = {"level": ("offset_db", "reference_hz", "gain_db", "lna_db", "device_index", "origin"),
            "frequency": ("error_ppm", "ppm", "device_index", "origin")}
    if not isinstance(profile, dict) or not {"antenna", "attenuator_db", "span_hz", "level", "frequency"} <= set(profile):
        raise ConfigError("a profile is incomplete")
    _number(profile["span_hz"], "span_hz", *SPAN_HZ)
    for part, names in keys.items():
        found = profile[part]
        if found is None:
            continue
        if not isinstance(found, dict) or not set(names) <= set(found):
            raise ConfigError(f"the {part} of a profile is incomplete")
        for name in names:
            if name != "origin":
                _number(found[name], name, -2e9, 2e9)
    return profile


class Calibration:
    """The switch, the profiles and the one selected, in a file; and the measurements not yet saved, in memory."""

    def __init__(self, path: Path | str | None = None, enabled: bool = False) -> None:
        """`path` None keeps everything in memory. `enabled` is the switch while the file says nothing."""
        self.path = None if path is None else Path(path)
        self.lock = threading.Lock()
        self.enabled = enabled
        self.active: str | None = None
        self.profiles: dict[str, dict] = {}
        #: The measurements of the profile being made: "level" and "frequency".
        self.draft: dict[str, dict] = {}
        if self.path is not None and self.path.exists():
            self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if raw["version"] != STORE_VERSION or not isinstance(raw["enabled"], bool) or len(raw["profiles"]) > PROFILES_MAX:
                raise ConfigError("unknown version or values")
            self.profiles = {name: _checked(profile) for name, profile in raw["profiles"].items()}
            self.enabled = raw["enabled"]
            self.active = raw["active"] if raw["active"] in self.profiles else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise ConfigError(f"cannot read the calibration file {self.path}: {error}") from error

    def _save(self) -> None:
        if self.path is None:
            return
        data = {"version": STORE_VERSION, "enabled": self.enabled, "active": self.active, "profiles": self.profiles}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_name(self.path.name + ".tmp")
        partial.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        os.replace(partial, self.path)

    def set_enabled(self, enabled: object) -> None:
        if not isinstance(enabled, bool):
            raise ConfigError("enabled has to be true or false")
        with self.lock:
            self.enabled = enabled
            self._save()

    def select(self, name: object) -> None:
        with self.lock:
            if name is not None and (not isinstance(name, str) or name not in self.profiles):
                raise ConfigError("there is no such profile")
            self.active = name
            self._save()

    def delete(self, name: object) -> None:
        with self.lock:
            if not isinstance(name, str) or name not in self.profiles:
                raise ConfigError("there is no such profile")
            del self.profiles[name]
            if self.active == name:
                self.active = None
            self._save()

    def keep(self, kind: str, measured: dict) -> None:
        with self.lock:
            self.draft[kind] = measured

    def discard(self) -> None:
        with self.lock:
            self.draft = {}

    def save_profile(self, name: object, antenna: object = "", attenuator_db: object = 0.0,
                     span_hz: object = DEFAULT_SPAN_HZ) -> dict:
        """Make a profile of the measurements taken, and select it. The switch is left as it is."""
        name, antenna = _text(name, "name", True), _text(antenna, "antenna")
        attenuator = _number(attenuator_db, "attenuator_db", *ATTENUATOR_DB)
        span = _number(span_hz, "span_hz", *SPAN_HZ)
        with self.lock:
            if not self.draft:
                raise MeasureError("measure a reference before saving a profile")
            if len({(m["origin"], m["device_index"]) for m in self.draft.values()}) > 1:
                raise MeasureError("level and frequency were measured with different receivers: discard and measure again")
            if name not in self.profiles and len(self.profiles) >= PROFILES_MAX:
                raise ConfigError(f"at most {PROFILES_MAX} profiles")
            origin = next(iter(self.draft.values()))["origin"]
            profile = {"antenna": antenna, "attenuator_db": attenuator, "span_hz": span, "simulated": origin == "synthetic",
                       "level": self.draft.get("level"), "frequency": self.draft.get("frequency")}
            self.profiles[name], self.active, self.draft = profile, name, {}
            self._save()
            return profile

    def status(self, now: Conditions | None) -> dict:
        """The switch, the profile and what of it applies to a block taken as `now` says."""
        with self.lock:
            profile = self.profiles.get(self.active) if self.active else None
            reasons = {}
            for part, why in (("level", level_reason), ("frequency", frequency_reason)):
                reasons[part] = "disabled" if not self.enabled else "no_block" if now is None else why(profile, now)
            return {
                "enabled": self.enabled,
                "profile": self.active,
                "simulated_profile": None if profile is None else profile.get("simulated"),
                "level_applied": reasons["level"] is None,
                "level_reason": reasons["level"],
                "level_offset_db": profile["level"]["offset_db"] if reasons["level"] is None else None,
                "frequency_applied": reasons["frequency"] is None,
                "frequency_reason": reasons["frequency"],
                "frequency_error_ppm": profile["frequency"]["error_ppm"] if reasons["frequency"] is None else None,
            }

    def level_span(self) -> tuple[float, float] | None:
        """(reference frequency, half width) where the level of the selected profile holds."""
        with self.lock:
            profile = self.profiles.get(self.active) if self.active else None
            if profile is None or profile["level"] is None:
                return None
            return profile["level"]["reference_hz"], profile["span_hz"]

    def document(self) -> dict:
        with self.lock:
            return {"enabled": self.enabled, "profile": self.active, "profiles": dict(self.profiles), "draft": dict(self.draft)}


def apply(result: dict, status: dict, profile_span: tuple[float, float] | None) -> dict:
    """A copy of the figures of a block with the absolute ones beside the relative ones; null where there is none.

    `profile_span` is (reference frequency, half width) of the level profile: signals and markers further away stay relative.
    """
    offset, ppm = status["level_offset_db"], status["frequency_error_ppm"]
    if result.get("clipped_fraction", 0.0) > 0.001:
        offset = None

    def dbm(level: float | None, frequency: float | None) -> float | None:
        if offset is None or level is None or frequency is None or profile_span is None:
            return None
        return round(level + offset, 2) if abs(frequency - profile_span[0]) <= profile_span[1] else None

    def corrected(frequency: float | None) -> int | None:
        return None if ppm is None or frequency is None else round(frequency / (1.0 + ppm * 1e-6))

    out = dict(result)
    if result.get("channel") is not None:
        out["channel"] = {**result["channel"],
                          "power_dbm": dbm(result["channel"]["power_dbfs"], result.get("frequency_hz"))}
    if result.get("signals") is not None:
        out["signals"] = [{**s, "power_dbm": dbm(s["power_dbfs"], s.get("frequency_hz")),
                           "frequency_corrected_hz": corrected(s.get("frequency_hz"))} for s in result["signals"]]
    out["frequency_corrected_hz"] = corrected(result.get("frequency_hz"))
    return out
