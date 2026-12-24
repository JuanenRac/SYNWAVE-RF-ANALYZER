# =============================================================================
# SYNWAVE - python/synwave_analyzer/__main__.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Command line: make a synthetic recording, capture one with an RTL-SDR, measure a file and serve the results.

    python -m synwave_analyzer synth out.cu8
    python -m synwave_analyzer capture out.cu8 --frequency 98.0e6
    python -m synwave_analyzer measure out.cu8
    python -m synwave_analyzer serve --rtl | --file out.cu8 | --synthetic
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

from . import iq, receiver
from .config import ConfigError
from .measure import MeasureError
from .scene import synthetic_block
from .service import Analyzer, Source, make_server


def file_source(path: str, config: receiver.ReceiverConfig) -> Source:
    """Blocks of a recording one after another, from the start again at the end."""
    position = 0

    def read() -> iq.IqBlock:
        nonlocal position
        if position:
            try:
                block = iq.read_file(path, config.sample_rate_hz, config.block_samples, position)
            except MeasureError:
                block = None
            # A tail shorter than a block is left out: the recording starts again.
            if block is not None and len(block.samples) == config.block_samples:
                position += len(block.samples)
                return block
        block = iq.read_file(path, config.sample_rate_hz, config.block_samples)
        position = len(block.samples)
        return block

    return read


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="synwave_analyzer", description="Receive-only analyzer. Levels are relative, not calibrated.")
    top.add_argument("--config", default=str(receiver.DEFAULT_PATH), help="receiver settings file")
    top.add_argument("--frequency", type=float, help="frequency to look at, in hertz")
    commands = top.add_subparsers(dest="command", required=True)
    for name, text in (("synth", "write a SYNTHETIC recording"), ("capture", "record one block with an RTL-SDR")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("out", help="file to write (.cu8 for capture)")
        sub.add_argument("--seconds", type=float, help="length of the recording")
    commands.add_parser("measure", help="measure the first block of a recording").add_argument("file")
    serve = commands.add_parser("serve", help="answer the results over HTTP")
    source = serve.add_mutually_exclusive_group(required=True)
    source.add_argument("--rtl", action="store_true", help="receive with an RTL-SDR")
    source.add_argument("--file", help="play a recording over and over")
    source.add_argument("--synthetic", action="store_true", help="SYNTHETIC signal, marked as simulated")
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        frequency = None if args.frequency is None else round(args.frequency)
        config = receiver.load(args.config, frequency_hz=frequency, block_seconds=getattr(args, "seconds", None))
        if args.command == "synth":
            block = synthetic_block(config)
            iq.write_file(args.out, iq.encode(block.samples, iq.format_of(Path(args.out))), block.sample_rate_hz,
                          block.center_hz, "synthetic")
        elif args.command == "capture":
            if iq.format_of(Path(args.out)) != "cu8":
                raise MeasureError("an RTL-SDR recording is a .cu8 file")
            iq.write_file(args.out, receiver.capture_bytes(config), config.sample_rate_hz,
                          config.frequency_hz + config.tune_offset_hz, "rtl-sdr")
        elif args.command == "measure":
            block = iq.read_file(args.file, config.sample_rate_hz, config.block_samples)
            result = Analyzer(config, lambda: block).process(block)
            result.pop("spectrum")
            result["fm"].pop("mpx_spectrum", None)
            print(json.dumps({"level_unit": "dBFS", "calibrated": False, **result}, indent=2))
        else:
            if args.rtl:
                read = lambda: receiver.capture(config)  # noqa: E731
            elif args.file:
                read = file_source(args.file, config)
            else:
                block = synthetic_block(config)
                read = lambda: block  # noqa: E731
            analyzer = Analyzer(config, read)
            server = make_server(analyzer)
            stop = threading.Event()
            threading.Thread(target=analyzer.run, args=(stop,), daemon=True).start()
            print(f"http://{config.listen_host}:{server.server_address[1]}/api/v1/analyzer", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                stop.set()
                server.server_close()
    except (MeasureError, ConfigError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
