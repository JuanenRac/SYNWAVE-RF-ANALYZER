# =============================================================================
# SYNWAVE - python/synwave_analyzer/__main__.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Command line: make a synthetic recording, capture one with an RTL-SDR, measure a file and serve the results.

    python -m synwave_analyzer synth out.cu8
    python -m synwave_analyzer capture out.cu8 --frequency 98.0e6
    python -m synwave_analyzer measure out.cu8
    python -m synwave_analyzer serve --rtl | --file out.cu8 | --synthetic [--log history.csv]
    python -m synwave_analyzer sweep band.csv --start 87.5e6 --stop 108e6 --rtl | --synthetic
    python -m synwave_analyzer dab-synth dab.cu8 [--eti multiplex.eti]   # a DAB file, nothing is transmitted
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from dataclasses import replace
from pathlib import Path

from . import iq, receiver
from . import sweep as sweeping
from .config import ConfigError
from .dab import eti, modulator, pattern, tables
from .measure import MeasureError
from .scene import synthetic_block
from .service import Analyzer, Source, make_server


def synthetic_tuner(station_hz: int):
    """The source of a SYNTHETIC station that stays at `station_hz` while the receiver is tuned around it."""

    def tune(config: receiver.ReceiverConfig) -> Source:
        made: list = []

        def read() -> iq.IqBlock:
            if not made:
                made.append(synthetic_block(replace(config, frequency_hz=station_hz),
                                            center_hz=config.frequency_hz + config.tune_offset_hz))
            return made[0]

        return read

    return tune


def rtl_tuner(config: receiver.ReceiverConfig) -> Source:
    return lambda: receiver.capture(config)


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


#: Block 12C of band III, where a DAB recording is centred unless --frequency says otherwise.
DAB_CENTER_HZ = 227_360_000


def dab_synth(args: argparse.Namespace) -> None:
    """A SYNTHETIC recording of a DAB multiplex, from an ETI(NI) file or from the built-in test multiplex."""
    if args.frames < 1:
        raise MeasureError("at least one transmission frame is needed")
    if args.eti:
        data = Path(args.eti).read_bytes()[: args.frames * tables.CIFS_PER_FRAME * eti.FRAME_BYTES + 3 * eti.FRAME_BYTES]
    else:
        data = pattern.eti_stream(args.frames * tables.CIFS_PER_FRAME)
    try:
        frames = eti.read_stream(data)
    except eti.EtiError as error:
        raise MeasureError(f"ETI: {error}") from error
    rate = float(tables.SAMPLE_RATE_HZ * args.oversample)
    samples = modulator.modulate(frames, args.oversample, args.window)
    samples = modulator.impair(samples, rate, args.snr, args.offset_hz, args.delay)
    center = DAB_CENTER_HZ if args.frequency is None else round(args.frequency)
    iq.write_file(args.out, iq.encode(samples, iq.format_of(Path(args.out))), rate, center, "synthetic")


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
    dab = commands.add_parser("dab-synth", help="write a SYNTHETIC DAB recording; nothing is transmitted")
    dab.add_argument("out", help="file to write (.cu8, .cs8, .cs16 or .cf32)")
    dab.add_argument("--eti", help="ETI(NI) file to modulate; without it a simulated test multiplex")
    dab.add_argument("--frames", type=int, default=3, help="transmission frames of 96 ms")
    dab.add_argument("--oversample", type=int, default=1, choices=(1, 2, 4), help="times 2.048 MS/s")
    dab.add_argument("--window", type=int, default=64, help="raised cosine between symbols, in samples; 0 for none")
    dab.add_argument("--snr", type=float, help="add simulated noise, in dB within the multiplex")
    dab.add_argument("--offset-hz", type=float, default=0.0, help="add a simulated frequency error")
    dab.add_argument("--delay", type=int, default=0, help="start the recording this many samples late")
    band = commands.add_parser("sweep", help="measure a band wider than the receiver sees at once")
    band.add_argument("out", help="CSV file to write")
    band.add_argument("--start", type=float, required=True, help="first frequency, in hertz")
    band.add_argument("--stop", type=float, required=True, help="last frequency, in hertz")
    band.add_argument("--seconds", type=float, default=0.1, help="time on each tuning")
    how = band.add_mutually_exclusive_group(required=True)
    how.add_argument("--rtl", action="store_true", help="receive with an RTL-SDR")
    how.add_argument("--synthetic", action="store_true", help="SYNTHETIC signal at --frequency, marked as simulated")
    serve = commands.add_parser("serve", help="answer the results over HTTP")
    source = serve.add_mutually_exclusive_group(required=True)
    source.add_argument("--rtl", action="store_true", help="receive with an RTL-SDR")
    source.add_argument("--file", help="play a recording over and over")
    source.add_argument("--synthetic", action="store_true", help="SYNTHETIC signal, marked as simulated")
    serve.add_argument("--log", help="CSV file that gets one line for each measured block")
    serve.add_argument("--no-tuning", action="store_true", help="do not let clients change frequency, width or gain")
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
        elif args.command == "dab-synth":
            dab_synth(args)
        elif args.command == "capture":
            if iq.format_of(Path(args.out)) != "cu8":
                raise MeasureError("an RTL-SDR recording is a .cu8 file")
            iq.write_file(args.out, receiver.capture_bytes(config), config.sample_rate_hz,
                          config.frequency_hz + config.tune_offset_hz, "rtl-sdr")
        elif args.command == "measure":
            block = iq.read_file(args.file, config.sample_rate_hz, config.block_samples)
            result = Analyzer(config, lambda: block).process(block)
            result.pop("spectrum")
            result["dab"].pop("constellation", None)
            result["dab"].pop("impulse_response", None)
            result["fm"].pop("mpx_spectrum", None)
            result["fm"].get("telemetry", {}).get("mpx", {}).pop("spectrum", None)
            print(json.dumps({"level_unit": "dBFS", "calibrated": False, **result}, indent=2))
        elif args.command == "sweep":
            if args.rtl:
                def tuned(settings: receiver.ReceiverConfig, center: float) -> iq.IqBlock:
                    return receiver.capture(replace(settings, frequency_hz=round(center)))
            else:
                # The station stays at its frequency; the sweep tunes around it.
                def tuned(settings: receiver.ReceiverConfig, center: float) -> iq.IqBlock:
                    return synthetic_block(replace(settings, frequency_hz=config.frequency_hz), center_hz=center)
            found = sweeping.sweep(config, args.start, args.stop, tuned)
            Path(args.out).write_text(found.csv(), encoding="utf-8")
            print(json.dumps({"level_unit": "dBFS", "calibrated": False, "simulated": found.simulated, "tunings": found.tunings,
                              "clipped_fraction": found.clipped_fraction, "signals": found.signals(config)}, indent=2))
        else:
            tuner = None
            if args.rtl:
                tuner = rtl_tuner
                read = tuner(config)
            elif args.file:
                read = file_source(args.file, config)
            else:
                tuner = synthetic_tuner(config.frequency_hz)
                read = tuner(config)
            analyzer = Analyzer(config, read, tuner=None if args.no_tuning else tuner)
            analyzer.log = args.log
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
