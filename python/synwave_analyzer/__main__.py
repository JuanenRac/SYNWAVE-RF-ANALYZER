# =============================================================================
# SYNWAVE - python/synwave_analyzer/__main__.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Command line: make a synthetic recording, capture one with an RTL-SDR, measure a file and serve the results.

    python -m synwave_analyzer synth out.cu8
    python -m synwave_analyzer capture out.cu8 --frequency 98.0e6
    python -m synwave_analyzer measure out.cu8
    python -m synwave_analyzer serve --rtl | --hackrf | --airspy | --soapy | --file out.cu8 | --synthetic
                                [--log blocks.csv] [--history folder]
    python -m synwave_analyzer history folder
    python -m synwave_analyzer calibrate --rtl | --synthetic [--lang es]   # assistant: level and frequency references
    python -m synwave_analyzer calibration list | enable | disable | select NAME | delete NAME
    python -m synwave_analyzer sweep band.csv --start 87.5e6 --stop 108e6 --rtl | --synthetic
    python -m synwave_analyzer campaign list | save plan.json | delete NAME | enable | disable | runs
    python -m synwave_analyzer campaign run NAME --rtl | --synthetic
    python -m synwave_analyzer campaign report RUN --out report.pdf [--lang es]
    python -m synwave_analyzer campaign compare RUN_A RUN_B --out changes.csv
    python -m synwave_analyzer dab-synth dab.cu8 [--eti multiplex.eti]   # a DAB file, nothing is transmitted
    python -m synwave_analyzer dab-live out.eti --synthetic | --rtl [--mode 1] [--seconds 5]   # live IQ to ETI
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from dataclasses import replace
from pathlib import Path

from . import calibration, campaigns, iq, receiver, reports, sources, survey, wizard
from . import sweep as sweeping
from .config import ConfigError
from .dab import eti, modulator, pattern, tables
from .dab.live import LiveDemodulator, ReceiverInput, SimulatedInput
from .measure import MeasureError
from .scene import Scene, synthetic_block
from .service import Analyzer, Source, make_server
from .survey import SpectrumHistory


def synthetic_tuner(scene: Scene | int):
    """The source of the SYNTHETIC stations of `scene` (or of a scene with one at that frequency), which stay where they are
    while the receiver is tuned around them."""
    if isinstance(scene, int):
        scene = Scene(scene)

    def tune(config: receiver.ReceiverConfig) -> Source:
        made: list = []

        def read() -> iq.IqBlock:
            if not made:
                made.append(scene.block(config))
            return made[0]

        return read

    return tune


def device_tuner(config: receiver.ReceiverConfig) -> Source:
    return lambda: sources.capture(config)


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
    """A SYNTHETIC recording of a DAB multiplex, from an ETI(NI) file (which says its mode) or from the built-in test
    multiplex in the mode asked for."""
    if args.frames < 1:
        raise MeasureError("at least one transmission frame is needed")
    if args.eti:
        data = Path(args.eti).read_bytes()[: args.frames * tables.CIFS_PER_FRAME * eti.FRAME_BYTES + 3 * eti.FRAME_BYTES]
    else:
        data = pattern.eti_stream(args.frames * tables.MODES[args.mode].cifs, args.mode)
    try:
        frames = eti.read_stream(data)
    except eti.EtiError as error:
        raise MeasureError(f"ETI: {error}") from error
    rate = float(tables.SAMPLE_RATE_HZ * args.oversample)
    transmitters = []
    for text in args.tii:
        main_id, _, sub_id = text.partition(":")
        if not (main_id.isdigit() and sub_id.isdigit()):
            raise MeasureError("--tii is MAIN:SUB, two whole numbers")
        transmitters.append((int(main_id), int(sub_id), 0.0, 0.0))
    samples = modulator.modulate(frames, args.oversample, args.window, transmitters)
    samples = modulator.impair(samples, rate, args.snr, args.offset_hz, args.delay)
    center = DAB_CENTER_HZ if args.frequency is None else round(args.frequency)
    iq.write_file(args.out, iq.encode(samples, iq.format_of(Path(args.out))), rate, center, "synthetic")


def dab_live(args: argparse.Namespace, config: receiver.ReceiverConfig, frequency: int | None) -> int:
    """Demodulate a live input to ETI for a while: SIMULATED, or an RTL-SDR (reception only)."""
    if not args.seconds or args.seconds <= 0:
        raise MeasureError("--seconds has to be positive")
    mode = config.iq2eti_mode if args.mode is None else args.mode
    command = [args.iq2eti] if args.iq2eti else config.iq2eti_command
    if args.rtl:
        source = ReceiverInput(replace(config, frequency_hz=DAB_CENTER_HZ if frequency is None else frequency))
    else:
        source = SimulatedInput(mode)
    with open(args.out, "wb") as out:
        live = LiveDemodulator(source, command, mode, output=out, seconds=args.seconds)
        live.start()
        try:
            live.wait()
        except KeyboardInterrupt:
            pass
        finally:
            live.stop()
    status = live.status()
    print(json.dumps(status, indent=2))
    return 0 if status["eti_frames"] and status["state"] != "error" else 1


def campaign_store(config: receiver.ReceiverConfig) -> campaigns.Store:
    return campaigns.Store(config.campaign_file or campaigns.default_file(), config.campaign_dir or campaigns.default_directory(),
                           config.campaigns, config.campaign_keep_runs)


def write_report(document: dict, out: str, language: str, as_csv, as_pdf) -> None:
    if out.lower().endswith(".pdf"):
        Path(out).write_bytes(as_pdf(document, language))
    elif out.lower().endswith(".csv"):
        Path(out).write_text(as_csv(document), encoding="utf-8", newline="")
    else:
        raise MeasureError("--out ends in .csv or .pdf")


def campaign_command(args: argparse.Namespace, config: receiver.ReceiverConfig, device: str | None, store_of: str) -> int:
    store = campaign_store(config)
    wanted = {"save": 1, "delete": 1, "run": 1, "report": 1, "compare": 2}.get(args.action, 0)
    if len(args.names) != wanted:
        raise MeasureError(f"campaign {args.action} takes {wanted} name(s)")
    if args.action in ("enable", "disable"):
        store.set_enabled(args.action == "enable")
    elif args.action == "save":
        store.save(json.loads(Path(args.names[0]).read_text(encoding="utf-8")))
    elif args.action == "delete":
        store.delete(args.names[0])
    if args.action in ("list", "save", "delete", "enable", "disable"):
        print(json.dumps({"enabled": store.switch, "error": store.error, "campaigns": list(store.campaigns.values())}, indent=2))
    elif args.action == "runs":
        print(json.dumps(store.summaries(), indent=2))
    elif args.action in ("report", "compare"):
        if args.action == "report":
            document = store.load_run(args.names[0])
            writers = reports.run_csv, reports.run_pdf
        else:
            document = campaigns.compare(store.load_run(args.names[0]), store.load_run(args.names[1]))
            writers = reports.compare_csv, reports.compare_pdf
        if args.out:
            write_report(document, args.out, args.lang, *writers)
        else:
            print(json.dumps(document, indent=2))
    else:
        if device is not None:
            tuner = device_tuner
        elif args.synthetic:
            tuner = synthetic_tuner(config.frequency_hz)
        else:
            raise MeasureError("say what to receive with: --rtl or --synthetic")
        analyzer = Analyzer(config, tuner(config), tuner=tuner, store=store,
                            calibrator=calibration.Calibration(store_of, config.calibration))
        # Asked for by name on the command line: it runs whether the service switch is on or not.
        campaign = store.get(args.names[0])
        now = analyzer.clock()
        analyzer.job = campaigns.Job(campaign, store.new_id(campaign["name"], now), now)
        switch, store.switch = store.switch, False
        while analyzer.job is not None:
            analyzer._run_campaign()
        store.switch = switch
        if analyzer.campaign_error:
            raise MeasureError(analyzer.campaign_error)
        run = store.load_run(store.run_ids()[-1])
        if args.out:
            write_report(run, args.out, args.lang, reports.run_csv, reports.run_pdf)
        print(json.dumps(run, indent=2))
        return 0 if run["status"] == "done" else 1
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="synwave_analyzer", description="Receive-only analyzer. Levels are relative until calibrated.")
    top.add_argument("--config", default=str(receiver.DEFAULT_PATH), help="receiver settings file")
    top.add_argument("--frequency", type=float, help="frequency to look at, in hertz")
    top.add_argument("--calibration", help="file of the calibration profiles (calibration_file of the settings)")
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
    dab.add_argument("--window", type=int, help="raised cosine between symbols, in samples (64 in mode I); 0 for none")
    dab.add_argument("--mode", type=int, default=1, choices=(1, 2, 3, 4), help="transmission mode of the test multiplex")
    dab.add_argument("--snr", type=float, help="add simulated noise, in dB within the multiplex")
    dab.add_argument("--offset-hz", type=float, default=0.0, help="add a simulated frequency error")
    dab.add_argument("--delay", type=int, default=0, help="start the recording this many samples late")
    dab.add_argument("--tii", action="append", default=[], metavar="MAIN:SUB",
                     help="simulate the identification of a transmitter (main 0-69, sub 0-23); may be repeated")
    live = commands.add_parser("dab-live", help="demodulate a live input to ETI; reception only")
    live.add_argument("out", help="ETI(NI) file to write")
    live.add_argument("--mode", type=int, choices=(1, 2, 3, 4), help="transmission mode (iq2eti_mode of the settings)")
    live.add_argument("--seconds", type=float, default=5.0, help="length of signal to take")
    live.add_argument("--iq2eti", help="the synwave-iq2eti program (iq2eti_command of the settings)")
    feed = live.add_mutually_exclusive_group(required=True)
    feed.add_argument("--rtl", action="store_true", help="receive with an RTL-SDR (never tried with a real device)")
    feed.add_argument("--synthetic", action="store_true", help="SIMULATED multiplex at the pace of a receiver")
    band = commands.add_parser("sweep", help="measure a band wider than the receiver sees at once")
    band.add_argument("out", help="CSV file to write")
    band.add_argument("--start", type=float, required=True, help="first frequency, in hertz")
    band.add_argument("--stop", type=float, required=True, help="last frequency, in hertz")
    band.add_argument("--seconds", type=float, default=0.1, help="time on each tuning")
    how = band.add_mutually_exclusive_group(required=True)
    how.add_argument("--rtl", action="store_true", help="receive with an RTL-SDR")
    how.add_argument("--synthetic", action="store_true", help="SYNTHETIC signal at --frequency, marked as simulated")
    for name in ("hackrf", "airspy", "soapy"):
        how.add_argument(f"--{name}", action="store_true", help=f"receive with {name} (optional, reception only)")
    assistant = commands.add_parser("calibrate", help="assistant: make a calibration profile against your references")
    feed_of = assistant.add_mutually_exclusive_group(required=True)
    feed_of.add_argument("--rtl", action="store_true", help="receive with an RTL-SDR")
    feed_of.add_argument("--synthetic", action="store_true", help="SIMULATED signal: the profile is marked as simulated")
    for name in ("hackrf", "airspy", "soapy"):
        feed_of.add_argument(f"--{name}", action="store_true", help=f"receive with {name} (optional, reception only)")
    assistant.add_argument("--lang", choices=wizard.LANGUAGES, default="en", help="language of the questions")
    profiles = commands.add_parser("calibration", help="list, switch, select and delete calibration profiles")
    profiles.add_argument("action", choices=("list", "enable", "disable", "select", "delete"))
    profiles.add_argument("name", nargs="?", help="profile, for delete and select (select without a name selects none)")
    plan = commands.add_parser("campaign", help="measurement campaigns: routes of frequencies, reports, comparison")
    plan.add_argument("action", choices=("list", "save", "delete", "enable", "disable", "runs", "run", "report", "compare"))
    plan.add_argument("names", nargs="*", help="campaign (run, delete), file (save), run (report) or two runs (compare)")
    plan.add_argument("--out", help="report to write (.csv or .pdf)")
    plan.add_argument("--lang", choices=reports.LANGUAGES, default="en", help="language of a PDF")
    plan_feed = plan.add_mutually_exclusive_group()
    plan_feed.add_argument("--rtl", action="store_true", help="receive with an RTL-SDR")
    plan_feed.add_argument("--synthetic", action="store_true", help="SYNTHETIC signal, marked as simulated")
    for name in ("hackrf", "airspy", "soapy"):
        plan_feed.add_argument(f"--{name}", action="store_true", help=f"receive with {name} (optional, reception only)")
    past = commands.add_parser("history", help="list the signals of a spectrum history")
    past.add_argument("directory")
    serve = commands.add_parser("serve", help="answer the results over HTTP")
    source = serve.add_mutually_exclusive_group(required=True)
    source.add_argument("--rtl", action="store_true", help="receive with an RTL-SDR")
    source.add_argument("--file", help="play a recording over and over")
    source.add_argument("--synthetic", action="store_true", help="SYNTHETIC signal, marked as simulated")
    for name in ("hackrf", "airspy", "soapy"):
        source.add_argument(f"--{name}", action="store_true", help=f"receive with {name} (optional, reception only)")
    serve.add_argument("--history", help="folder for the spectrum history, one file for each day")
    serve.add_argument("--history-seconds", type=float, default=60.0, help="length of each line of the history")
    serve.add_argument("--history-days", type=int, default=0, help="days of history kept; 0 keeps everything")
    serve.add_argument("--log", help="CSV file that gets one line for each measured block")
    serve.add_argument("--no-tuning", action="store_true", help="do not let clients change frequency, width or gain")
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        frequency = None if args.frequency is None else round(args.frequency)
        device = next((device for flag, device in (("rtl", "rtl-sdr"), ("hackrf", "hackrf"), ("airspy", "airspy"),
                                                   ("soapy", "soapysdr")) if getattr(args, flag, False)), None)
        # A receiver that does not reach the rate of the settings file gets its narrowest one.
        rate = None
        if device in ("hackrf", "airspy"):
            loaded = receiver.load(args.config).sample_rate_hz
            if device == "hackrf" and loaded < 2_000_000:
                rate = 2_048_000
            if device == "airspy" and loaded not in receiver.AIRSPY_RATES_HZ:
                rate = receiver.AIRSPY_RATES_HZ[0]
        seconds = None if args.command == "dab-live" else getattr(args, "seconds", None)
        config = receiver.load(args.config, frequency_hz=frequency, block_seconds=seconds, device=device,
                               sample_rate_hz=rate)
        store = args.calibration or config.calibration_file or calibration.default_path()
        if args.command == "campaign":
            return campaign_command(args, config, device, store)
        if args.command == "calibration":
            calibrator = calibration.Calibration(store, config.calibration)
            if args.action in ("enable", "disable"):
                calibrator.set_enabled(args.action == "enable")
            elif args.action == "select":
                calibrator.select(args.name)
            elif args.action == "delete":
                calibrator.delete(args.name)
            document = calibrator.document()
            document.pop("draft")
            print(json.dumps(document, indent=2))
        elif args.command == "calibrate":
            if device is not None:
                def take(settings: receiver.ReceiverConfig) -> iq.IqBlock:
                    return sources.capture(settings)
            else:
                scene = Scene(config.frequency_hz)

                def take(settings: receiver.ReceiverConfig) -> iq.IqBlock:
                    return scene.block(settings)
            return wizard.run(calibration.Calibration(store, config.calibration), config, take, args.lang)
        elif args.command == "synth":
            block = synthetic_block(config)
            iq.write_file(args.out, iq.encode(block.samples, iq.format_of(Path(args.out))), block.sample_rate_hz,
                          block.center_hz, "synthetic")
        elif args.command == "dab-synth":
            dab_synth(args)
        elif args.command == "dab-live":
            return dab_live(args, config, frequency)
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
            if device is not None:
                def tuned(settings: receiver.ReceiverConfig, center: float) -> iq.IqBlock:
                    return sources.capture(replace(settings, frequency_hz=round(center)))
            else:
                # The station stays at its frequency; the sweep tunes around it.
                def tuned(settings: receiver.ReceiverConfig, center: float) -> iq.IqBlock:
                    return synthetic_block(replace(settings, frequency_hz=config.frequency_hz), center_hz=center)
            found = sweeping.sweep(config, args.start, args.stop, tuned)
            Path(args.out).write_text(found.csv(), encoding="utf-8")
            print(json.dumps({"level_unit": "dBFS", "calibrated": False, "simulated": found.simulated, "tunings": found.tunings,
                              "clipped_fraction": found.clipped_fraction, "signals": found.signals(config)}, indent=2))
        elif args.command == "history":
            print(json.dumps({"level_unit": "dBFS", "calibrated": False,
                              **survey.occupancy(args.directory, config.detect_threshold_db, config.detect_min_width_hz)}, indent=2))
        else:
            tuner, sweeper, scene = None, None, None
            if device is not None:
                tuner = device_tuner
                read = tuner(config)

                def sweeper(settings: receiver.ReceiverConfig, center: float) -> iq.IqBlock:
                    return sources.capture(replace(settings, frequency_hz=round(center)))
            elif args.file or config.replay_file:
                read = file_source(args.file or config.replay_file, config)
            else:
                scene = Scene(config.frequency_hz)
                tuner = synthetic_tuner(scene)
                read = tuner(config)

                def sweeper(settings: receiver.ReceiverConfig, center: float) -> iq.IqBlock:
                    return scene.block(settings, center)

            if args.no_tuning:
                tuner, sweeper = None, None
            maker = None
            if scene is not None:
                def maker(mode: int) -> LiveDemodulator:
                    return LiveDemodulator(SimulatedInput(mode), config.iq2eti_command, mode)

            analyzer = Analyzer(config, read, tuner=tuner, sweeper=sweeper, scene=scene, live=maker,
                                calibrator=calibration.Calibration(store, config.calibration),
                                recording=bool(device is None and (args.file or config.replay_file)),
                                store=campaign_store(config))
            if args.history:
                if args.history_seconds <= 0 or args.history_days < 0:
                    raise ConfigError("--history-seconds has to be positive and --history-days not negative")
                analyzer.history = SpectrumHistory(args.history, args.history_seconds, args.history_days)
            analyzer.log = args.log
            server = make_server(analyzer)
            stop = threading.Event()
            threading.Thread(target=analyzer.run, args=(stop,), daemon=True).start()
            if config.iq2eti and maker is not None:
                analyzer.set_live({"enabled": True})
            print(f"http://{config.listen_host}:{server.server_address[1]}/api/v1/analyzer", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                if analyzer.history is not None:
                    analyzer.history.flush()
                analyzer.fm_monitor.flush()
                stop.set()
                analyzer.stop_live()
                server.server_close()
    except (MeasureError, ConfigError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
