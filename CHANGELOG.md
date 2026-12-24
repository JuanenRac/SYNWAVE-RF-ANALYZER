# Changelog

All notable changes to this project are documented here.

## [Unreleased]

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
