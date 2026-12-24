# =============================================================================
# SYNWAVE - tests/reference_case.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The SYNTHETIC blocks whose reports are kept in reference_reports.json.

That file was written by the measurements in plain Python, before they used numpy:
    python tests/reference_case.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import receiver as settings  # noqa: E402
from synwave_analyzer.dab import eti, modulator, pattern, receiver  # noqa: E402
from synwave_analyzer.scene import synthetic_block  # noqa: E402
from synwave_analyzer.service import Analyzer  # noqa: E402

FILE = Path(__file__).with_name("reference_reports.json")


def fm_case() -> dict:
    config = settings.load()
    block = synthetic_block(config, count=262144)
    report = Analyzer(config, lambda: block).process(block)
    # The keys added after that file was written have their own tests (test_base_features.py, test_wide_and_quality.py).
    del report["signals"], report["channel"]["snr_estimate_db"]
    del report["channel"]["adjacent_lower_db"], report["channel"]["adjacent_upper_db"]
    del report["fm"]["audio"], report["fm"]["mask"]
    return json.loads(json.dumps(report))


def dab_case() -> dict:
    samples = modulator.modulate(eti.read_stream(pattern.eti_stream(8)))
    samples = modulator.impair(samples, 2048000.0, snr_db=20.0, offset_hz=1200.0, delay=5000)
    report = receiver.analyse(samples, 2048000.0)
    del report["snr_db"], report["impulse_response"], report["constellation"], report["tii"]
    del report["mask"]["trace"], report["mask"]["limits"]
    return json.loads(json.dumps(report))


if __name__ == "__main__":
    FILE.write_text(json.dumps({"fm": fm_case(), "dab": dab_case()}, separators=(",", ":")) + "\n", encoding="utf-8")
