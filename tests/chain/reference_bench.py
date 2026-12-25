# =============================================================================
# SYNWAVE - tests/chain/reference_bench.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""synwave-iq2eti against a multiplexer and a modulator written by others, and against other demodulators. SIMULATION only.

    python3 tests/chain/reference_bench.py --ours BINARY --work DIRECTORY [--dab2eti "COMMAND"] [--eti-cmdline BINARY]
                                           [--fpga-model BINARY] [--report FILE.md]

ODR-DabMux builds multiplexes of pseudo-random sub-channels (odr-dabmux and odr-dabmod on the PATH), ODR-DabMod modulates
them (in transmission mode III, which the multiplexer cannot build, it modulates the test multiplex of this repository), impair.py damages the recording with a fixed seed, and every decoded byte is compared with the ETI the multiplexer
wrote. With --fpga-model (fpga_vectors.cpp) the multiplexes with equal protection go also through the model of the
modulator of SYNWAVE-FPGA. The other demodulators are run on the same recordings. The exit code is 1 when synwave-iq2eti misses a byte in a
case it has to decode; the others are only reported.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python"))
import compare_eti  # noqa: E402
import impair  # noqa: E402
from synwave_analyzer.dab import pattern  # noqa: E402

# (bit rate, protection level) of the 64 rows of the unequal protection table, with the capacity units of each.
UEP = [(32, 5, 16), (32, 4, 21), (32, 3, 24), (32, 2, 29), (32, 1, 35), (48, 5, 24), (48, 4, 29), (48, 3, 35),
       (48, 2, 42), (48, 1, 52), (56, 5, 29), (56, 4, 35), (56, 3, 42), (56, 2, 52), (64, 5, 32), (64, 4, 42),
       (64, 3, 48), (64, 2, 58), (64, 1, 70), (80, 5, 40), (80, 4, 52), (80, 3, 58), (80, 2, 70), (80, 1, 84),
       (96, 5, 48), (96, 4, 58), (96, 3, 70), (96, 2, 84), (96, 1, 104), (112, 5, 58), (112, 4, 70), (112, 3, 84),
       (112, 2, 104), (128, 5, 64), (128, 4, 84), (128, 3, 96), (128, 2, 116), (128, 1, 140), (160, 5, 80),
       (160, 4, 104), (160, 3, 116), (160, 2, 140), (160, 1, 168), (192, 5, 96), (192, 4, 116), (192, 3, 140),
       (192, 2, 168), (192, 1, 208), (224, 5, 116), (224, 4, 140), (224, 3, 168), (224, 2, 208), (224, 1, 232),
       (256, 5, 128), (256, 4, 168), (256, 3, 192), (256, 2, 232), (256, 1, 280), (320, 5, 160), (320, 4, 208),
       (320, 2, 280), (384, 5, 192), (384, 3, 280), (384, 1, 416)]
EEP_UNITS = {"EEP_A": (8, (12, 8, 6, 4)), "EEP_B": (32, (27, 21, 18, 15))}


def size_of(profile: str, rate: int, level: int) -> int:
    if profile == "UEP":
        return next(size for r, p, size in UEP if (r, p) == (rate, level))
    step, units = EEP_UNITS[profile]
    return rate // step * units[level - 1]


def pack(rows: list[tuple[str, int, int]]) -> list[list[tuple[str, int, int]]]:
    """Splits sub-channels into as many multiplexes as their capacity units ask for (at most 18 in each)."""
    out: list[list] = [[]]
    used = 0
    for row in rows:
        size = size_of(*row)
        if used + size > 864 or len(out[-1]) == 18:
            out.append([])
            used = 0
        out[-1].append(row)
        used += size
    return out


def multiplexes() -> dict[str, list[tuple[str, int, int]]]:
    out = {"mixed": [("EEP_A", 64, 3), ("EEP_A", 8, 1), ("EEP_B", 96, 2), ("UEP", 128, 3), ("EEP_A", 96, 3)],
           "full": [("EEP_A", 128, 3)] * 9}
    every_eep = [("EEP_A", rate, level) for rate in (8, 16, 40, 128) for level in (1, 2, 3, 4)]
    every_eep += [("EEP_B", rate, level) for rate in (32, 64, 384) for level in (1, 2, 3, 4)]
    for number, rows in enumerate(pack(every_eep)):
        out[f"eep{number}"] = rows
    for number, rows in enumerate(pack([("UEP", rate, level) for rate, level, _ in UEP])):
        out[f"uep{number}"] = rows
    out["fpga"] = [("EEP_A", 64, 3), ("EEP_A", 8, 1), ("EEP_B", 96, 2), ("EEP_A", 128, 4), ("EEP_A", 8, 2)]
    for mode in (2, 3, 4):
        out[f"mode{mode}"] = out["mixed"]
    return out


def mode_of(mux: str) -> int:
    """The transmission mode of a multiplex of the bench."""
    return int(mux[4:]) if mux.startswith("mode") else 1


def layer_two_file(path: Path, rate: int, frames: int = 512) -> None:
    """MPEG-1 Layer II frames at 48 kHz with a pseudo-random content: what an audio sub-channel of the multiplexer reads."""
    index = (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384).index(rate) + 1
    mode = 0x00 if rate >= 224 else 0xC0  # stereo where Layer II asks for it, mono below
    source = np.random.default_rng(rate)
    header = bytes((0xFF, 0xFD, index << 4 | 0x04, mode))
    path.write_bytes(b"".join(header + source.integers(0, 255, 3 * rate - 4, dtype=np.uint8).tobytes() for _ in range(frames)))


def mux_config(rows: list[tuple[str, int, int]], frames: int, eti: Path, mode: int = 1) -> str:
    text = [f"general {{\n    dabmode {mode}\n    nbframes {frames}\n    syslog false\n    tist false\n}}",
            'ensemble {\n    id 0x4fff\n    ecc 0xe1\n    local-time-offset 0\n    label "Bench"\n    shortlabel "Bench"\n}']
    services, subchannels, components = [], [], []
    for n, (profile, rate, level) in enumerate(rows, 1):
        services.append(f'    s{n} {{\n        id 0x{0x4000 + n:04x}\n        label "S{n}"\n    }}')
                # Every component is an audio one, as in a broadcast: DAB+ with equal protection, MPEG Layer II with unequal.
        if profile == "UEP":
            kind, audio = "audio", eti.with_name(f"layer2_{rate}.mp2")
            layer_two_file(audio, rate)
        else:
            kind, audio = "dabplus", eti.with_name(f"dabplus_{rate}.dabp")
            audio.write_bytes(np.random.default_rng(rate).integers(0, 256, 3 * rate * 512, dtype=np.uint8).tobytes())
        protocol, uri = "file", audio.as_posix()
        subchannels.append(f"    c{n} {{\n        type {kind}\n        bitrate {rate}\n        id {n}\n"
                           f"        protection-profile {profile}\n        protection {level}\n"
                           f'        inputproto {protocol}\n        inputuri "{uri}"\n    }}')
        components.append(f"    p{n} {{\n        service s{n}\n        subchannel c{n}\n    }}")
    for name, items in (("services", services), ("subchannels", subchannels), ("components", components)):
        text.append(name + " {\n" + "\n".join(items) + "\n}")
    text.append(f'outputs {{\n    out "file://{eti.as_posix()}?type=raw"\n}}')
    return "\n".join(text) + "\n"


def reference_vectors(name: str, rows: list, frames: int, work: Path) -> tuple[Path, np.ndarray]:
    """The ETI of the multiplexer and the samples of the modulator for it."""
    eti, config, ini, samples = (work / f"{name}{suffix}" for suffix in (".eti", ".mux", ".ini", ".ref.cf32"))
    eti.unlink(missing_ok=True)
    if mode_of(name) == 3:
        # ODR-DabMux 4.4 stops on the fourth FIB of mode III.
        eti.write_bytes(pattern.eti_stream(frames, 3))
    else:
        config.write_text(mux_config(rows, frames, eti, mode_of(name)), encoding="utf-8")
        subprocess.run(["odr-dabmux", str(config)], check=True, capture_output=True, timeout=600)
    ini.write_text(f"[log]\nsyslog=0\n[input]\ntransport=file\nsource={eti}\nloop=0\n[modulator]\nmode={mode_of(name)}\ngainmode=var\n"
                   f"rate=2048000\n[tii]\nenable=0\n[output]\noutput=file\n[fileoutput]\nfilename={samples}\n"
                   f"format=complexf\n", encoding="utf-8")
    subprocess.run(["odr-dabmod", str(ini)], check=True, capture_output=True, timeout=600)
    return eti, np.fromfile(samples, dtype=np.complex64)


def timed(command: list[str], stdout_path: Path | None = None, timeout: int = 900) -> tuple[float, float, str]:
    """(processor seconds, elapsed seconds, the end of stderr) of a run; the exit code is not judged."""
    before = os.times()
    start = time.monotonic()
    out = open(stdout_path, "wb") if stdout_path else subprocess.DEVNULL
    try:
        done = subprocess.run(command, stdout=out, stderr=subprocess.PIPE, timeout=timeout, check=False)
        err = done.stderr.decode("utf-8", "replace")[-2000:]
    except subprocess.TimeoutExpired:
        err = "timed out"
    finally:
        if stdout_path:
            out.close()
    after = os.times()
    cpu = after.children_user - before.children_user + after.children_system - before.children_system
    return cpu, time.monotonic() - start, err


#: name: (impairment, multiplex, has to be decoded without a wrong byte by synwave-iq2eti)
CASES = {
    "clean": ({}, "mixed", True),
    **{f"snr{v}": ({"snr_db": float(v), "offset_hz": 1234.0, "delay": 3000}, "mixed", v >= 8) for v in (5, 6, 7, 8, 9, 10, 12)},
    **{f"offset{v:+d}kHz": ({"snr_db": 15.0, "offset_hz": v * 1000.0 + 250.0, "delay": 500}, "mixed", abs(v) <= 190)
       for v in (-190, -100, -35, -5, 5, 35, 100, 190)},
    **{f"clock{v:+d}ppm": ({"snr_db": 15.0, "ppm": float(v)}, "mixed", True) for v in (-100, -50, 50, 100)},
    "echo_200us_-3dB": ({"snr_db": 15.0, "echo": (400, -3.0)}, "mixed", True),
    "echo_equal_100us": ({"snr_db": 18.0, "echo": (205, 0.0)}, "mixed", True),
    "carrier_interferer": ({"snr_db": 15.0, "tone": (200_300.0, 3.0)}, "mixed", True),
    "full_multiplex": ({"snr_db": 15.0, "offset_hz": 2500.0}, "full", True),
    **{name: ({"snr_db": 15.0, "delay": 100}, name, True) for name in multiplexes() if name.startswith(("eep", "uep"))},
    "fpga_model_clean": ({}, "fpga", True),
    "fpga_model_noisy": ({"snr_db": 10.0, "offset_hz": -7400.0, "delay": 4000, "ppm": 30.0}, "fpga", True),
    # Transmission modes II to IV; the other demodulators are only made for mode I.
    **{f"mode{m}_clean": ({}, f"mode{m}", True) for m in (2, 3, 4)},
    **{f"mode{m}_noisy": ({"snr_db": 12.0, "offset_hz": 21_300.0, "delay": 2000, "ppm": 30.0}, f"mode{m}", True) for m in (2, 3, 4)},
}


def judge(original: Path, decoded: Path) -> dict:
    if not decoded.is_file():
        return {"decoded_frames": 0, "identical": 0, "data_right": 0}
    return compare_eti.compare(compare_eti.frames_of(str(original)), compare_eti.frames_of(str(decoded)))


def cell(result: dict, total: int) -> str:
    """Logical frames whose sub-channel data came out without a wrong byte, the frames written, and from when."""
    if not result["decoded_frames"]:
        return "nothing"
    first = result["first_data_right"]
    since = "" if first is None else f", from {first * 0.024:.1f} s"
    return f"{result['data_right']}/{total} of {result['decoded_frames']}{since}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ours", required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--dab2eti", help="command that decodes the cu8 file given as its last argument to stdout")
    parser.add_argument("--eti-cmdline", help="eti-cmdline built for raw files")
    parser.add_argument("--frames", type=int, default=500, help="logical frames of each multiplex, 24 ms each")
    parser.add_argument("--only", help="case names that contain this text")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--fpga-model", help="fpga_vectors built against a checkout of SYNWAVE-FPGA")
    options = parser.parse_args()
    work = options.work.resolve()
    work.mkdir(parents=True, exist_ok=True)

    vectors: dict[str, tuple[Path, np.ndarray]] = {}
    tools = ["synwave-iq2eti"] + (["dab2eti"] if options.dab2eti else []) + (["eti-cmdline"] if options.eti_cmdline else [])
    table = ["Frames of sub-channel data without a wrong byte / frames of the recording, of those written, and when the",
             "first right one was sent.", "", "| Case | " + " | ".join(tools) + " |", "|---" * (len(tools) + 1) + "|"]
    speed = {tool: [0.0, 0.0] for tool in tools}  # processor seconds, seconds of signal
    failures = []
    for case, (damage, mux, required) in CASES.items():
        if (options.only and options.only not in case) or (case.startswith("fpga") and not options.fpga_model):
            continue
        if mux not in vectors:
            vectors[mux] = reference_vectors(mux, multiplexes()[mux], options.frames, work)
            if mux == "fpga":
                eti, samples = vectors[mux][0], work / "fpga.model.cf32"
                subprocess.run([options.fpga_model, str(eti), str(samples)], check=True, timeout=600)
                vectors[mux] = (eti, np.fromfile(samples, dtype=np.complex64))
        original, clean = vectors[mux]
        recording = work / "case.cu8"
        impair.write(str(recording), impair.impair(clean, **damage))
        seconds = recording.stat().st_size / 2 / 2_048_000
        total = original.stat().st_size // 6144
        row = [case]
        for tool in tools:
            if tool != "synwave-iq2eti" and mode_of(mux) != 1:
                row.append("mode I only")
                continue
            out = work / "case.eti"
            out.unlink(missing_ok=True)
            if tool == "synwave-iq2eti":
                cpu, _, err = timed([options.ours, str(recording), str(out), "--mode", str(mode_of(mux))])
            elif tool == "dab2eti":
                cpu, _, err = timed([*shlex.split(options.dab2eti), str(recording)], out)
            else:
                cpu, _, err = timed([options.eti_cmdline, "-F", str(recording), "-O", str(out)], timeout=120)
            result = judge(original, out)
            row.append(cell(result, total))
            speed[tool][0] += cpu
            speed[tool][1] += seconds
            if tool == "synwave-iq2eti":
                # Time de-interleaving keeps the last 15 logical frames; the modulator and a frame that is not whole at
                # the start of the recording take a few transmission frames more.
                complete = result["decoded_frames"] >= total - 32 and result["identical"] == result["decoded_frames"]
                if required and not complete:
                    failures.append(f"{case}: {json.dumps(result)} {err}")
            elif not result["decoded_frames"]:
                print(f"--- {case} {tool}: {err[-600:]}", flush=True)
        table.append("| " + " | ".join(row) + " |")
        print(table[-1], flush=True)

    table += ["", "| Demodulator | Processor seconds for each second of signal |", "|---|---|"]
    table += [f"| {tool} | {cpu / signal:.3f} |" for tool, (cpu, signal) in speed.items() if signal]
    text = "\n".join(table) + "\n"
    print(text)
    if options.report:
        options.report.write_text(text, encoding="utf-8")
    for failure in failures:
        print("REFERENCE_BENCH=FAIL", failure, file=sys.stderr)
    if not failures:
        print("REFERENCE_BENCH=PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
