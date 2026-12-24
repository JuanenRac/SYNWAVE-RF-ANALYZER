#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/bench_blocks.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Times one block of the analyzer on this computer, on SYNTHETIC signals. Prints a Markdown table.

The time of a whole block is what matters: capture time plus this time is how often a new result can appear.
"""
from __future__ import annotations

import platform
import statistics
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from synwave_analyzer import receiver  # noqa: E402
from synwave_analyzer.dab.receiver import analyse as dab_report  # noqa: E402
from synwave_analyzer.fm_report import fm_report  # noqa: E402
from synwave_analyzer.quality import fm_mask_report  # noqa: E402
from synwave_analyzer.rds import RdsData  # noqa: E402
from synwave_analyzer.scene import synthetic_block  # noqa: E402
from synwave_analyzer.service import Analyzer  # noqa: E402
from synwave_analyzer.spectrum import power_spectrum  # noqa: E402

RUNS = 5


def seconds(work) -> float:
    """Median of RUNS, after one run that is not counted."""
    work()
    taken = []
    for _ in range(RUNS):
        start = time.perf_counter()
        work()
        taken.append(time.perf_counter() - start)
    return statistics.median(taken)


def rows() -> list[tuple[str, float, float]]:
    """(what, seconds of signal in the block, seconds to measure it)."""
    out = []
    for name, settings in (("FM", receiver.load()),
                           ("DAB", receiver.load(Path(receiver.DEFAULT_PATH).with_name("dab_receiver.json")))):
        config = replace(settings, block_seconds=0.5)
        block = synthetic_block(config)
        analyzer = Analyzer(config, lambda block=block: block)
        length = len(block.samples) / block.sample_rate_hz
        offset = config.frequency_hz - block.center_hz
        out.append((f"{name}: whole block ({config.sample_rate_hz / 1e6:g} MS/s)", length, seconds(analyzer.step)))
        out.append((f"{name}: spectrum", length,
                    seconds(lambda: power_spectrum(block.samples, block.sample_rate_hz, config.fft_size, config.averages))))
        if name == "FM":
            out.append(("FM: demodulation, RDS, distortion and mask", length,
                        seconds(lambda: fm_report(block.samples, block.sample_rate_hz, offset, True, RdsData()))))
            out.append(("FM: emission mask alone", length,
                        seconds(lambda: fm_mask_report(block.samples, block.sample_rate_hz, offset))))
        else:
            out.append(("DAB: demodulation and mask", length,
                        seconds(lambda: dab_report(block.samples, block.sample_rate_hz, offset))))
    return out


def main() -> int:
    print(f"Machine: {platform.machine()}, Python {platform.python_version()}. SYNTHETIC signals, median of {RUNS} runs.\n")
    print("| What | Signal in the block (s) | Time to measure it (s) |\n|---|---|---|")
    for what, length, taken in rows():
        print(f"| {what} | {length:.2f} | {taken:.3f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
