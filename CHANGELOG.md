# Changelog

All notable changes to this project are documented here.

## [Unreleased]

### Added

- Measurement model on synthetic samples (`measure.py`): spectrum with a Hann window, level against full scale, frequency by interpolation, harmonics in dBc with total distortion, noise density, and the uncertainty declared for each figure (systematic terms from the file plus the noise seen in the block, with a coverage factor).
- Seeded synthetic generator (`synth.py`): one tone with harmonics and white noise.
- Parameters in a configuration file (`analyzer.json`, validated by `config.py`): sample rate, block size, full scale, harmonic and noise bins, systematic uncertainty terms, reference clock and coverage factor.
- Tests of level, frequency, harmonics, noise, declared uncertainty over many seeds, configuration and refused input.

### Changed

- The name and e-mail of the author are now in the file headers and in an author section of the README in the eight languages.
- README (eight languages): SYNWAVE-UPDATER added to the related repositories.
- The workflows use the newer pinned versions of the actions they call.

## [0.0.1]

- Repository skeleton: RMS and peak of synthetic samples in Python and C++; tests.
