# Receiver, IQ recordings and HTTP API

Reception only: nothing here can transmit, whatever the receiver. Every level is **relative to the full scale of the receiver (dBFS)**; it is not power in dBm unless a [calibration](CALIBRATION.md) against your own reference holds, and then dBm is given beside it. Nothing has been tried with a real receiver yet: the tests use synthetic IQ and a stand-in for the capture program.

## Commands

```bash
python -m synwave_analyzer synth demo.cu8                      # a SYNTHETIC recording
python -m synwave_analyzer --frequency 98e6 capture air.cu8    # needs an RTL-SDR and the rtl_sdr program
python -m synwave_analyzer measure demo.cu8
python -m synwave_analyzer serve --synthetic                   # or --file demo.cu8, or --rtl
python -m synwave_analyzer serve --rtl --log history.csv       # one CSV line for each block
python -m synwave_analyzer sweep band.csv --start 87.5e6 --stop 108e6 --rtl
python -m synwave_analyzer serve --rtl --history spectrum/    # one line each minute, one file each day
python -m synwave_analyzer history spectrum/                  # which signals it holds and how often
```

Run them from `python/` with NumPy installed, or after `pip install .`, which installs it.

`serve --synthetic` gives a simulated FM station (98.0 MHz) and a simulated DAB multiplex (block 12C, 227.360 MHz) with the identification of two transmitters: tune to either. Both are marked as simulated. The first block of each tuning takes a few seconds to make.

## Trying without a radio

| Simulated fault (`simulation_fault`) | What it shows |
|---|---|
| `none` | a clean signal |
| `weak_signal` | noise: low MER and SNR in DAB |
| `echo` | DAB only: a second path at 280 µs, outside the guard interval |
| `spectral_regrowth` | the spectrum mask exceeded (raised shoulders in DAB, a spur 400 kHz away in FM) |
| `frequency_error` | the carrier moved 2 kHz (DAB) or 3 kHz (FM) |
| `over_deviation` | FM only: deviation past 75 kHz |
| `no_tii` | DAB only: no transmitter identification |

`POST /api/v1/analyzer/options` with `{"simulation_fault": "echo"}` chooses one; only the synthetic signal takes it, the answers stay marked as simulated, and a restart goes back to `none`. `"simulation_faults": false` in the settings refuses every fault.

To measure a recording instead, give `serve --file demo.cu8`, or set `"replay_file": "/path/demo.cu8"` in the settings: `serve --synthetic` (what the service of SYNWAVE-OS runs) then plays that file, marked with the origin its sidecar says.

## Seeing it in SYNWAVE-SERVER, Studio and the screen

The panels of the analyzer stay empty until the server is told where the analyzer is. With both on one computer, start `serve` and set `SYNWAVE_ANALYZER_URL=http://127.0.0.1:8095` for the server. The analyzer looks at one frequency, the one of its settings: one FM station or one DAB block.

## Switching parts of the report

`POST /api/v1/analyzer/options` also takes `{"features": {"dab_tii": false}}` (`dab_tii`, `dab_constellation`, `dab_impulse_response`, `dab_mask`, `dab_mask_trace`, `fm_figures`, `fm_mask`). `GET /api/v1/analyzer` says what is set in `options`.

## Signals, traces and long periods

- `signals` (in `/api/v1/analyzer`) lists what stands `detect_threshold_db` above the floor and is at least `detect_min_width_hz` wide: frequency, width, power, estimated signal to noise ratio, the band (`fm_broadcast`, `dab_band_iii`) and the DAB block. It finds energy, not stations: a spur of the receiver is listed too.
- `spectrum` also carries `max_hold` and `average`, over the `trace_blocks` since the tuning last changed.
- `channel.snr_estimate_db` is the power of the channel over the floor found outside it. An estimate: `null` when the channel does not stand out or leaves too little outside.
- `--log` adds one line for each block, or for each failure, to a CSV file. The file is not rotated.

## Bands, markers and time

- Each entry of `signals` says since when it has been there (`first_seen`, seconds since 1970) and in how many blocks (`blocks_seen`). A signal missing for five blocks starts again; so does a change of tuning.
- `spectrum.bands` names the bands in view (FM, air band, 2 m, marine VHF, DAB band III, 70 cm, PMR446, UHF television, 868 MHz), after the allocations usual in ITU Region 1. A label, not a licence table.
- Markers: `markers_hz` in the settings or `POST /api/v1/analyzer/markers` with `{"markers_hz": [...]}` (up to 8). The answer and the spectrum carry each one with `level_dbfs` and `delta_db` against the first; `null` outside what is seen.
- `channel.adjacent_lower_db` and `adjacent_upper_db` are the power of a band of the same width beside the channel, against it; `null` outside the recording.
- `--history FOLDER` keeps the strongest level of each frequency (at most 512 values) for each `--history-seconds`, one JSON-lines file for each UTC day, each line marked simulated or not. `--history-days` removes older history files; 0, the default, keeps them all.

## Other receivers

Optional, chosen with `--hackrf`, `--airspy` or `--soapy` instead of `--rtl` (or `device` in the settings), and **never tried with a real device**:

| Receiver | Needs | Widths (MS/s) |
|---|---|---|
| HackRF | the `hackrf_transfer` program | 2.048, 2.4, 4.096, 8 |
| Airspy R2 or Mini | the `airspy_rx` program | 2.5, 3, 6 (what the model offers) |
| SoapySDR | its Python module; `soapy_args` names the device | as the RTL-SDR |

The HackRF program is only ever given `-r` (receive), with its amplifier and antenna power off; SoapySDR is only opened for reception. DAB needs 2.048 MS/s, so an Airspy does not demodulate it.

## Sweep

`sweep` covers a band wider than the receiver sees: one tuning after another, the middle three quarters of each kept. It writes `frequency_hz,level_dbfs,simulated` to a CSV file and prints the signals found. The tunings are not taken at the same time, and the bins at the centre of each are filled from their neighbours. Over HTTP, `POST /api/v1/analyzer/sweep` with `start_hz` and `stop_hz` asks for one (at most 400 tunings); it runs between two live blocks, which stop meanwhile, and `GET /api/v1/analyzer/sweep` gives its `status` (`idle`, `pending`, `done`, `error`), levels (at most 4096), signals and bands. A second request while one waits is refused with 409. With `--synthetic` there is one station at `--frequency`.

## Recordings

Interleaved I and Q in a file ending in `.cu8` (what `rtl_sdr` writes), `.cs8`, `.cs16` or `.cf32`. Beside it, `<file>.json` says the sample rate, the tuned frequency (`center_hz`) and the `origin`: `synthetic`, `rtl-sdr` or `recording`. A file without it is a `recording` of unknown origin: the results then say `"simulated": null`, and the sample rate is taken from the settings.

## Settings

`python/synwave_analyzer/receiver.json`, or another file with `--config` (also `device`, `markers_hz` and `audio_deemphasis_us`: 50, 75 or 0): frequency, sample rate, fixed gain (automatic gain is not offered, so that levels can be compared), ppm correction, block length, spectrum size, waterfall rows, channel width, where to listen, and optionally `detect_threshold_db` and `detect_min_width_hz`. The tuner is set `tune_offset_hz` above the frequency looked at, away from the spike at the centre of the receiver.

## HTTP API

For SYNWAVE-SERVER and other clients. Everything is read with `GET`; what can be changed is where the receiver listens, the markers, the request of a sweep and the options.

| Path | Answer |
|---|---|
| `/api/health` | name and version; no token |
| `/api/v1/analyzer` | state, `clipped_fraction`, `overload` and the channel: power, peak, 99 % occupied bandwidth, floor, estimated SNR; `signals` |
| `/api/v1/analyzer/spectrum` | `first_offset_hz` from the tuned frequency, `bin_hz` and one level for each bin, with `max_hold`, `average` and `trace_blocks` |
| `/api/v1/analyzer/waterfall` | the spectra of the latest blocks, oldest first |
| `/api/v1/analyzer/dab` | the DAB measurements of [DAB.md](DAB.md), when the frequency is in band III |
| `/api/v1/analyzer/sweep` | the latest sweep asked for |
| `/api/v1/analyzer/calibration` | the calibration switch, its profiles and the measurements not yet saved |
| `/api/v1/analyzer/fm` | the figures of [FM_MEASUREMENTS.md](FM_MEASUREMENTS.md), the spectrum of the composite and RDS |

## Tuning

`POST /api/v1/analyzer/tuning` with `Content-Type: application/json` and one or more of `frequency_hz` (24 MHz to 1766 MHz), `sample_rate_hz` (the width seen: 1024000, 1536000, 2048000 or 2400000) and `gain_db` (above 0, up to 50). It is reception only. The channel and the offset of the tuner follow the band (band III: DAB; elsewhere: FM). The answer is `{"tuning": ...}`; the last results are dropped until the next block is measured. The settings file is not rewritten: a restart goes back to it. A recording answers 409; `serve --no-tuning` refuses every change in the same way. With a `token_sha256` the request needs the token; without one it is accepted from this computer only.

`GET /api/v1/analyzer` carries `tuning`: `tunable`, `frequency_hz`, `sample_rate_hz`, `gain_db` and `spans_hz`. Moving between band III and the rest also changes the width to 2.048 or back to 1.024 MS/s when none is asked for. With `--synthetic` the pretend stations stay where they are (98.0 MHz and 227.360 MHz, or the frequency of the settings file for its band): tuning away leaves noise, and the gain changes nothing.

## Answers

Every answer but the health one carries `state` (`waiting`, `ok` or `error`), `error`, `sequence`, `age_s`, `stale`, `origin`, `simulated`, `level_unit`, `calibrated` and `calibration` ([CALIBRATION.md](CALIBRATION.md)). What was not measured is `null`, never zero. When a capture fails the last results stay, marked stale.

The API listens on `127.0.0.1`. To listen elsewhere, `token_sha256` has to hold the SHA-256 of a long random token, sent as `Authorization: Bearer <token>`; the server speaks plain HTTP, so anything beyond the computer belongs behind a TLS proxy.

## Speed

The measurements are Python with [NumPy](THIRD_PARTY.md). A block of half a second is measured in about a quarter of a second on an arm64 build machine (table below) and in up to about a second on a busy desktop computer; the next one starts `interval_s` (0.2 s) later, so the results are a sequence of snapshots, not a continuous watch.

Time to measure one block on a 64-bit Arm build machine (GitHub `ubuntu-24.04-arm`, Python 3.11, synthetic signals, median of 5 runs). A Compute Module 5 has not been measured. The workflow `Time per block` measures it again with each change.

| What | Signal in the block (s) | Time to measure it (s) |
|---|---|---|
| FM: whole block (1.024 MS/s) | 0.50 | 0.203 |
| FM: spectrum | 0.50 | 0.012 |
| FM: demodulation, RDS, distortion and mask | 0.50 | 0.191 |
| FM: emission mask alone | 0.50 | 0.016 |
| DAB: whole block (2.048 MS/s) | 0.50 | 0.231 |
| DAB: spectrum | 0.50 | 0.022 |
| DAB: demodulation and mask | 0.50 | 0.206 |
