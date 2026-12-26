# Changelog

All notable changes to this project are documented here.

## [Unreleased]

- The DAB modulator of this package is compared sample by sample with the reference DAB modulator of SYNWAVE, that of SYNWAVE-RF, in the four transmission modes, with oversampling, the symbol window, a loop and the TII of two transmitters (`tests/test_modulator_reference.py`, skipped unless `SYNWAVE_DABMOD` names the program).
- README files and architecture page (eight languages) brought up to date with what is merged.
- Measurement campaigns (`campaigns.py`): a route of frequencies or a range, by hand or on a schedule (every so many minutes, or daily at UTC times), one record for each run, reports in CSV and PDF (PDF in eight languages) and the comparison of two runs; command `campaign` and `/api/v1/analyzer/campaigns`. Off as it comes. Tried on synthetic signals only. See `docs/CAMPAIGNS.md`.
- FM occupancy (99 % bandwidth, ITU-R SM.443) and the spectrum mask of ITU-R SM.1268 Annex 1 (`fm_itu`), and the history of deviation and MPX power with the statistics of its Annex 2 (`fm_history`, `GET /api/v1/analyzer/fm/history`). Both off as they come; an indication, never a certification. Tried on synthetic signals only.
- The FM telemetry gives `mpx.power_dbr` over the window of ITU-R BS.412 (up to 60 s of measured blocks) instead of one block, so that it can be compared with what SYNWAVE-BROADCAST generates under the same names. Tried on synthetic samples only.
- The FM figures of a report can be switched off (`fm_figures`, on as it comes).

## [0.0.6] - Calibration of level and frequency against a reference

### Documentation

- README (eight languages): the calibration through SYNWAVE-SERVER and its 5 MHz span; levels are relative only without a calibration profile.

### Added

- Calibration against a reference you give: level (dBFS to dBm) and frequency error (ppm), off as it comes (`calibration` in the settings, `calibration enable` or the API). Tried on synthetic captures only, never on a real device.
- Calibration profiles for each antenna and attenuator, saved in a file (`calibration_file`), selected and deleted with `calibration` or `POST /api/v1/analyzer/calibration`.
- Assistant: `calibrate` asks for the references in eight languages; the same steps over `POST /api/v1/analyzer/calibration` (`measure_level`, `measure_frequency`, `save`).
- A profile applies only to the receiver, gain, ppm and frequency range it was made with; otherwise the answer says why and levels stay relative.
- Answers carry `power_dbm`, `level_dbm` and `frequency_corrected_hz` beside the figures in dBFS (null without a calibration) and a `calibration` object; `calibrated` is true only while the level profile holds.
- The CSV log has the columns `power_dbm` and `calibration_profile`; a log already started keeps its own.

## [0.0.5] - All four DAB modes, live demodulation, transmitter identification and masks

- `synwave-iq2eti`: transmission modes II, III and IV (`--mode`), besides mode I, with the FIC of four FIBs of mode III; tried on synthetic recordings only.
- The modulator makes all four modes (`dab-synth --mode`); transmitter identification stays with mode I.
- Live input to ETI: `dab-live`, from a SIMULATED multiplex at the pace of a receiver or from the stream of an RTL-SDR (reception only, never tried with a real device).
- The service has a switch for the live demodulation on the simulated input (`iq2eti` in the settings, `GET` and `POST /api/v1/analyzer/iq2eti`), off as it comes.
- `synwave-iq2eti --report-every` writes its report while it runs, and flushes each ETI frame to a pipe.

- README (eight languages) and architecture page: what the repository does today and the current number of automated tests.
- CI: a push starts the workflow only on `main`, so a pull request is checked once.

### Added

- Transmitter identification (TII, EN 300 401 clause 14.8): the DAB report lists the transmitters with main and sub identifier, level and delay; `dab-synth --tii` puts it in a SIMULATED recording.
- The DAB and FM reports carry the measured curve and the limits of their spectrum masks, to draw them; the DAB impulse response says the guard interval and the strongest path beyond it.
- `serve --synthetic` holds a simulated FM station and a simulated DAB multiplex at once, and takes simulated faults (`POST /api/v1/analyzer/options`); tuning to band III takes the width DAB needs.
- Each part of the report (TII, constellation, impulse response, masks) has a switch, in the settings and at run time.
- `replay_file` in the settings: the service of the simulation plays a recording instead.
- Distortion (THD and THD+N) of a test tone in the demodulated FM audio, with de-emphasis; no figure for programme or silence.
- FM emission mask of FCC 47 CFR 73.317 with a verdict for each zone; a zone the receiver cannot see gets no verdict.
- Power of the adjacent channels.
- Sweep of a wide band over HTTP (`POST` and `GET /api/v1/analyzer/sweep`), with its signals and band names.
- Band names for the spectrum and the signals (FM, air band, amateur, marine, DAB, UHF).
- Markers (`markers_hz`, `POST /api/v1/analyzer/markers`) with level and difference.
- Each listed signal says since when it has been there.
- Spectrum history over long periods (`serve --history`, `history`), one file for each day.
- Optional reception with HackRF, Airspy and SoapySDR (`--hackrf`, `--airspy`, `--soapy`); never tried with a real device.
- Time per block measured on arm64 (`tools/bench_blocks.py`).

### Changed

- The CSV log has columns for distortion and the FM mask; a log already started keeps its own.

## [0.0.4] - FM and DAB measurements

- DAB demodulator from IQ samples to ETI(NI), `synwave-iq2eti` (C++, standard library only): transmission mode I from `.cu8`, `.cs8`, `.cs16` or `.cf32` at 2.048 MS/s or from a pipe, with time and frequency synchronisation (frequency error up to 200 kHz, sample clock error followed), Viterbi decoding, equal and unequal error protection and the sub-channels read from the FIC. It gives back the FIC and the sub-channels of the modulated ETI byte for byte. Tried on synthetic recordings only, never on a radio. See `docs/IQ2ETI.md`.

- Bench of the demodulator (`iq2eti.yml`, `tests/chain/`): multiplexes of ODR-DabMux modulated by ODR-DabMod and by the model of SYNWAVE-FPGA, with seeded noise, frequency and clock error, echoes and an interfering carrier, compared byte by byte; dab2eti and eti-cmdline are run on the same recordings.

### Added

- Tuning from a client: `POST /api/v1/analyzer/tuning` changes the frequency, the width (1.024 to 2.4 MS/s) and the gain of an RTL-SDR or of the synthetic signal, from the next block on. Reception only; a recording cannot be tuned, `serve --no-tuning` refuses every change, and `GET /api/v1/analyzer` says what is set in `tuning`.
- The next block now starts 0.2 s after the one before (it was 2 s), so that the spectrum is refreshed sooner.
- List of the signals that stand out of the floor (`signals` in `/api/v1/analyzer`), with width, power, estimated signal to noise ratio, broadcast band and DAB block. Two optional settings, `detect_threshold_db` and `detect_min_width_hz`.
- Estimated signal to noise ratio of the channel (`channel.snr_estimate_db`).
- Max hold and average traces in `/api/v1/analyzer/spectrum` since the tuning last changed.
- DAB: signal to noise ratio from the null symbol, channel impulse response and constellation points.
- `sweep` command: a band wider than the receiver sees at once, to a CSV file, with the signals found.
- `serve --log`: one CSV line for each measured block or failure, for long periods.
- `serve --synthetic` gives a simulated DAB multiplex when the frequency is in band III. `docs/RECEIVER.md` says how to connect the analyzer to SYNWAVE-SERVER.

All of it is tried on synthetic signals only; levels stay relative and uncalibrated.

- The Python measurements use NumPy (new dependency, `numpy>=1.26`, BSD-3-Clause, `docs/THIRD_PARTY.md`): Fourier transforms, filters, FM demodulation, pilot, RDS mixing, spectrum and the DAB synchronisation, demodulation and MER. Same results, checked against the plain Python they replace and against whole reports written by it. On a desktop computer an FM block is measured about 4 times faster and a DAB one about 8 times; not timed on the compute module, and nothing has been tried on real hardware.

### Changed

- Project manifest: `evidence` is now `simulator`, from `tests/test_receiver_service.py` (the receiver service on a simulated signal, `unittest`). The maturity does not change; nothing has run on hardware.
- README (eight languages) and architecture page: the demodulator from IQ samples to ETI, the signal list, traces, echoes, constellation, sweep and log, and the number of automated tests.

## [0.0.3] - FM and DAB measurements

### Added

- RDS: music or speech, clock time (group 4A), other frequencies, groups per second and block error rate.
- FM: peak deviation of the RDS subcarrier, MPX power over the latest measured blocks up to 60 s (`bs412`), and a `telemetry` object with the `mpx` and `rds` names of the FM telemetry of SYNWAVE-CORE. Tried on synthetic samples only.
- DAB: sub-channels with unequal error protection are read from the FIC with their size, bit rate and level, so the used capacity is given for them too.
- README (eight languages) and architecture page: the DAB modulator and measurements under what is here today and the number of automated tests.
- DAB modulator to an IQ file (`dab-synth`, `dab/modulator.py`): transmission mode I from an ETI(NI) file, or from a built-in simulated test multiplex, with simulated noise, frequency error and late start. It only writes files, always marked as synthetic; nothing is transmitted.
- DAB measurements of a recording (`dab/receiver.py`): synchronisation and frequency error, occupied bandwidth, active carriers, null symbol depth, MER, the spectrum mask of EN 300 401 and the multiplex read from the FIC with the names of the DAB telemetry of SYNWAVE-CORE. In `measure`, in `GET /api/v1/analyzer/dab` and with `dab_receiver.json`. Tried on synthetic files only. See `docs/DAB.md`.
- IQ recordings (`iq.py`): `.cu8`, `.cs8`, `.cs16` and `.cf32` with a `.json` file beside each that says the sample rate, the tuned frequency and the origin, so that synthetic data is always marked as simulated and a file of unknown origin as neither.
- Capture with an RTL-SDR through the `rtl_sdr` program (`receiver.py`, `receiver.json`), with a fixed gain; a short or failed capture is an error. Not tried with a real receiver.
- Averaged spectrum, waterfall and channel figures (power, peak, occupied bandwidth, floor, clipping), all in dB relative to full scale and uncalibrated (`spectrum.py`).
- Read-only HTTP API for the server and other clients (`service.py`): state, spectrum, waterfall and FM; on this computer only unless a token is set. Command line `python -m synwave_analyzer` with `synth`, `capture`, `measure` and `serve`. See `docs/RECEIVER.md`.
- RDS decoding (PI, name, radiotext, PTY, TP, TA), pilot frequency, spectrum of the composite and a carrier check, so that noise is never read as a station.

### Changed

- The FFT of the Python model works in place of recursion, with the same operations and several times faster.
- The pilot is correlated in short pieces, so a few hertz off 19 kHz no longer lowers its reading.

- README (eight languages): the quick facts give the number of automated tests. The list of repositories includes SYNWAVE-IOS.

### Changed

- The project manifest and the texts of the README files (eight languages) describe what the repository does today in place of calling it a skeleton.
- README (eight languages) brought up to date from the shared sources: what is here today and the features row of the status table now say what is in the repository.

### Added

- FM demodulation and composite figures on synthetic complex samples (`fm.py`, Python only): carrier offset, peak deviation and over-deviation flag, 19 kHz pilot, energy of the stereo subcarrier and of the RDS band, and MPX power against a 19 kHz tone, marked incomplete under 60 s. No uncertainty is declared for these yet. See `docs/FM_MEASUREMENTS.md`.

## [0.0.2] - First release

### Added

- Manual package build (`package-build.yml`, started by hand): the Python wheel and source archive of the analyzer, with `SHA256SUMS` and a build-provenance attestation. The files are not signed and no release is published by it.
- Measurement model on synthetic samples (`measure.py`): spectrum with a Hann window, level against full scale, frequency by interpolation, harmonics in dBc with total distortion, noise density, and the uncertainty declared for each figure (systematic terms from the file plus the noise seen in the block, with a coverage factor).
- Seeded synthetic generator (`synth.py`): one tone with harmonics and white noise.
- Parameters in a configuration file (`analyzer.json`, validated by `config.py`): sample rate, block size, full scale, harmonic and noise bins, systematic uncertainty terms, reference clock and coverage factor.
- Tests of level, frequency, harmonics, noise, declared uncertainty over many seeds, configuration and refused input.
- The measurement model in C++ (`include/synwave/measure.hpp`): the same steps as `measure.py` (Hann window, FFT, level, frequency, harmonics, noise density and declared uncertainty), with its own synthetic generator and a portable noise source (splitmix64 and Box-Muller) that the Python side repeats, so one seed gives the same block in both languages (`PortableNoise` and `noise_source="portable"` in `synth.py`).
- C++ tests of the model (`tests/test_measure.cpp`) and a measuring program (`tests/measure_cli.cpp`) that prints every figure for the cases in `tests/parity_cases.txt`.
- Parity test (`tests/test_parity.py`): Python and C++ measure the same cases with a fixed seed and must agree within a tight tolerance, parameters included; it runs after the CMake build and fails, instead of skipping, when the C++ program is missing under CI.
- C++ tests of the limits and failures of the model (`tests/test_measure_limits.cpp`): refused blocks (wrong length, values that are not finite, silent or too short blocks, block sizes that are not a power of two), the FFT, the Hann window and the unit conversions at their edges, known answers and statistics of the portable noise source, other sample rates, block sizes and full scale, the choice of harmonics, the case with no noise estimate, and properties that hold for any block (scale, polarity, coverage factor); more cases for the level calculation.
- Python tests of the limits and failures of the configuration and the generator (`tests/test_config_limits.py`): every range at its edge, values that are not finite, files that cannot be read, tones near the bottom and the top of the spectrum, blocks of the wrong length or with a value that is not finite, and the edges of the portable noise source.

### Fixed

- The configuration loader now refuses a value that is not finite (NaN or infinity) with a `ConfigError` for every key; before, infinity passed the range checks and a NaN or infinity in a whole-number key raised a bare `ValueError` or `OverflowError`. A file that is not valid UTF-8 is now a `ConfigError` too.

### Changed

- READMEs regenerated from the shared source.
- The name and e-mail of the author are now in the file headers and in an author section of the README in the eight languages.
- README (eight languages): SYNWAVE-UPDATER added to the related repositories.
- The workflows use the newer pinned versions of the actions they call.

## [0.0.1]

- Repository skeleton: RMS and peak of synthetic samples in Python and C++; tests.
