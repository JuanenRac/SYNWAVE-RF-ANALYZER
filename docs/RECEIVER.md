# Receiver, IQ recordings and HTTP API

Reception only: nothing here can transmit. Every level is **relative to the full scale of the receiver (dBFS) and uncalibrated**; it is not power in dBm. Nothing has been tried with a real receiver yet: the tests use synthetic IQ and a stand-in for the capture program.

## Commands

```bash
python -m synwave_analyzer synth demo.cu8                      # a SYNTHETIC recording
python -m synwave_analyzer --frequency 98e6 capture air.cu8    # needs an RTL-SDR and the rtl_sdr program
python -m synwave_analyzer measure demo.cu8
python -m synwave_analyzer serve --synthetic                   # or --file demo.cu8, or --rtl
```

Run them from `python/` with NumPy installed, or after `pip install .`, which installs it.

## Recordings

Interleaved I and Q in a file ending in `.cu8` (what `rtl_sdr` writes), `.cs8`, `.cs16` or `.cf32`. Beside it, `<file>.json` says the sample rate, the tuned frequency (`center_hz`) and the `origin`: `synthetic`, `rtl-sdr` or `recording`. A file without it is a `recording` of unknown origin: the results then say `"simulated": null`, and the sample rate is taken from the settings.

## Settings

`python/synwave_analyzer/receiver.json`, or another file with `--config`: frequency, sample rate, fixed gain (automatic gain is not offered, so that levels can be compared), ppm correction, block length, spectrum size, waterfall rows, channel width and where to listen. The tuner is set `tune_offset_hz` above the frequency looked at, away from the spike at the centre of the receiver.

## HTTP API

For SYNWAVE-SERVER and other clients. Only `GET`; no request changes anything.

| Path | Answer |
|---|---|
| `/api/health` | name and version; no token |
| `/api/v1/analyzer` | state, `clipped_fraction`, `overload` and the channel: power, peak, 99 % occupied bandwidth, floor |
| `/api/v1/analyzer/spectrum` | `first_offset_hz` from the tuned frequency, `bin_hz` and one level for each bin |
| `/api/v1/analyzer/waterfall` | the spectra of the latest blocks, oldest first |
| `/api/v1/analyzer/dab` | the DAB measurements of [DAB.md](DAB.md), when the frequency is in band III |
| `/api/v1/analyzer/fm` | the figures of [FM_MEASUREMENTS.md](FM_MEASUREMENTS.md), the spectrum of the composite and RDS |

Every answer but the health one carries `state` (`waiting`, `ok` or `error`), `error`, `sequence`, `age_s`, `stale`, `origin`, `simulated`, `level_unit` and `calibrated: false`. What was not measured is `null`, never zero. When a capture fails the last results stay, marked stale.

The API listens on `127.0.0.1`. To listen elsewhere, `token_sha256` has to hold the SHA-256 of a long random token, sent as `Authorization: Bearer <token>`; the server speaks plain HTTP, so anything beyond the computer belongs behind a TLS proxy.

## Speed

The measurements are Python with [NumPy](THIRD_PARTY.md). A block of half a second takes about a second to measure on a desktop computer (not timed on the compute module), so the results are a sequence of snapshots, not a continuous watch.
