# =============================================================================
# SYNWAVE - python/synwave_analyzer/wizard.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The calibration assistant of the command line: asks for the references, measures them and saves a profile.

Reception only. An empty answer skips a step; nothing is saved without a measurement.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from . import calibration
from .config import ConfigError
from .iq import IqBlock
from .measure import MeasureError
from .receiver import ReceiverConfig

TEXTS_PATH = Path(__file__).with_name("calibration_texts.json")
LANGUAGES = ("en", "es", "de", "fr", "it", "ja", "zh", "pt")


def texts(language: str) -> dict[str, str]:
    return json.loads(TEXTS_PATH.read_text(encoding="utf-8"))[language]


def _number(text: str) -> float:
    try:
        return float(text.replace(",", "."))
    except ValueError as error:
        raise ConfigError(f"{text!r} is not a number") from error


def run(calibrator: calibration.Calibration, config: ReceiverConfig, take: Callable[[ReceiverConfig], IqBlock],
        language: str = "en", ask: Callable[[str], str] = input, say: Callable[[str], None] = print) -> int:
    """0 when a profile was saved, 1 when not. `take` gives a block of the receiver set as it is told."""
    words = texts(language)

    def answer(key: str) -> str:
        return ask(words[key] + " ").strip()

    def measured(kind: str) -> None:
        """One step, until it is measured or skipped."""
        while True:
            typed = answer(f"ask_{kind}_hz")
            if not typed:
                return
            try:
                reference_hz = _number(typed)
                settings = replace(config, frequency_hz=round(reference_hz))
                if kind == "level":
                    typed_level = answer("ask_level_dbm")
                    if not typed_level:
                        return
                    reference_dbm = _number(typed_level)
                    found = calibration.measure_level(take(settings), settings, reference_hz, reference_dbm)
                    say(words["measured_level"].format(measured=found["measured_dbfs"], offset=found["offset_db"]))
                else:
                    method = "fm_station" if answer("ask_method") == "2" else "carrier"
                    found = calibration.measure_frequency(take(settings), settings, reference_hz, method)
                    say(words["measured_frequency"].format(error=found["error_ppm"]))
                calibrator.keep(kind, found)
                return
            except (MeasureError, ConfigError) as error:
                say(words["failed"].format(error=error))

    calibrator.discard()
    say(words["intro"])
    try:
        measured("level")
        measured("frequency")
        if not calibrator.draft:
            say(words["nothing"])
            return 1
        while True:
            try:
                name, antenna = answer("ask_name"), answer("ask_antenna")
                if not name:
                    say(words["nothing"])
                    return 1
                attenuator = answer("ask_attenuator")
                calibrator.save_profile(name, antenna, _number(attenuator) if attenuator else 0.0)
                break
            except ConfigError as error:
                say(words["failed"].format(error=error))
        say(words["saved"].format(name=name))
        if not calibrator.enabled and answer("ask_enable").lower() in words["yes"].split():
            calibrator.set_enabled(True)
        say(words["enabled" if calibrator.enabled else "disabled"])
    except (EOFError, KeyboardInterrupt):
        say(words["nothing"])
        return 1
    finally:
        calibrator.discard()
    return 0
