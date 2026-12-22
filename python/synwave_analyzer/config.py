# =============================================================================
# SYNWAVE - python/synwave_analyzer/config.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Parameters of the measurement, read from a configuration file (analyzer.json)."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, fields
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("analyzer.json")


class ConfigError(ValueError):
    """The configuration file is missing a key, has an unknown one or a value out of range."""


@dataclass(frozen=True)
class AnalyzerConfig:
    sample_rate_hz: float
    block_size: int
    full_scale_amplitude: float
    main_lobe_half_width_bins: int
    harmonics_count: int
    harmonic_search_bins: int
    harmonic_edge_margin_bins: int
    noise_exclusion_bins: int
    noise_min_bins: int
    level_systematic_db: float
    frequency_systematic_bins: float
    reference_clock_ppm: float
    coverage_factor: float

    def __post_init__(self) -> None:
        def need(ok: bool, name: str) -> None:
            if not ok:
                raise ConfigError(f"{name} is out of range")

        need(self.sample_rate_hz > 0, "sample_rate_hz")
        need(self.block_size >= 64 and self.block_size & (self.block_size - 1) == 0, "block_size (a power of two, 64 or more)")
        need(self.full_scale_amplitude > 0, "full_scale_amplitude")
        need(self.main_lobe_half_width_bins >= 2, "main_lobe_half_width_bins")
        need(self.harmonics_count >= 0, "harmonics_count")
        need(self.harmonic_search_bins >= 0, "harmonic_search_bins")
        need(self.harmonic_edge_margin_bins >= 0, "harmonic_edge_margin_bins")
        need(self.noise_exclusion_bins >= self.main_lobe_half_width_bins, "noise_exclusion_bins")
        need(self.noise_min_bins >= 1, "noise_min_bins")
        need(self.level_systematic_db >= 0, "level_systematic_db")
        need(self.frequency_systematic_bins >= 0, "frequency_systematic_bins")
        need(self.reference_clock_ppm >= 0, "reference_clock_ppm")
        need(self.coverage_factor >= 1, "coverage_factor")

    @property
    def bin_hz(self) -> float:
        return self.sample_rate_hz / self.block_size


def parse(raw: object) -> AnalyzerConfig:
    if not isinstance(raw, dict):
        raise ConfigError("the configuration has to be an object")
    names = {field.name: field.type for field in fields(AnalyzerConfig)}
    unknown = sorted(set(raw) - set(names))
    missing = sorted(set(names) - set(raw))
    if unknown:
        raise ConfigError(f"unknown keys: {', '.join(unknown)}")
    if missing:
        raise ConfigError(f"missing keys: {', '.join(missing)}")
    values = {}
    for name, kind in names.items():
        value = raw[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{name} has to be a number")
        if not math.isfinite(value):
            raise ConfigError(f"{name} has to be a finite number")
        if kind in (int, "int"):
            if int(value) != value:
                raise ConfigError(f"{name} has to be a whole number")
            values[name] = int(value)
        else:
            values[name] = float(value)
    return AnalyzerConfig(**values)


def load(path: Path | str = DEFAULT_PATH) -> AnalyzerConfig:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:  # ValueError covers a malformed JSON text and bytes that are not UTF-8
        raise ConfigError(f"cannot read {path}: {error}") from error
    return parse(raw)
