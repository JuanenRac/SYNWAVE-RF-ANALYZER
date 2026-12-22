# Changelog

All notable changes to this project are documented here.

## [Unreleased]

### Added

- Measurement model on synthetic samples (`measure.py`): spectrum with a Hann window, level against full scale, frequency by interpolation, harmonics in dBc with total distortion, noise density, and the uncertainty declared for each figure (systematic terms from the file plus the noise seen in the block, with a coverage factor).
- Seeded synthetic generator (`synth.py`): one tone with harmonics and white noise.
- Parameters in a configuration file (`analyzer.json`, validated by `config.py`): sample rate, block size, full scale, harmonic and noise bins, systematic uncertainty terms, reference clock and coverage factor.
- Tests of level, frequency, harmonics, noise, declared uncertainty over many seeds, configuration and refused input.
- The measurement model in C++ (`include/synwave/measure.hpp`): the same steps as `measure.py` (Hann window, FFT, level, frequency, harmonics, noise density and declared uncertainty), with its own synthetic generator and a portable noise source (splitmix64 and Box-Muller) that the Python side repeats, so one seed gives the same block in both languages (`PortableNoise` and `noise_source="portable"` in `synth.py`).
- C++ tests of the model (`tests/test_measure.cpp`) and a measuring program (`tests/measure_cli.cpp`) that prints every figure for the cases in `tests/parity_cases.txt`.
- Parity test (`tests/test_parity.py`): Python and C++ measure the same cases with a fixed seed and must agree within a tight tolerance, parameters included; it runs after the CMake build and fails, instead of skipping, when the C++ program is missing under CI.

### Changed

- READMEs regenerated from the shared source.
- The name and e-mail of the author are now in the file headers and in an author section of the README in the eight languages.
- README (eight languages): SYNWAVE-UPDATER added to the related repositories.
- The workflows use the newer pinned versions of the actions they call.

## [0.0.1]

- Repository skeleton: RMS and peak of synthetic samples in Python and C++; tests.
