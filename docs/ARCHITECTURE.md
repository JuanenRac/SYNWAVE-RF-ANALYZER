# SYNWAVE-RF-ANALYZER architecture

Acquisition and measurement on a coupled sample of the output signal.

Results travel to the server with their quality. Measuring never grants permission to transmit, and no receiver or converter has been chosen.

Flow: Coupled sample (synthetic today) -> SYNWAVE-RF-ANALYZER (level metrics) -> Server (results with quality).

## DAB

The DAB modulator and the DAB measurements are described in [DAB.md](https://github.com/JuanenRac/SYNWAVE-RF-ANALYZER/blob/main/docs/DAB.md).

## Today

A measurement model on synthetic samples, in Python and in C++ with the same steps: spectrum with a Hann window, level, frequency, harmonics with total distortion and noise density, each figure with its declared uncertainty. A seeded synthetic generator and a portable noise source make one seed give the same block in both languages, and a parity test checks that they agree. Parameters live in a configuration file. Tests included. In Python it also demodulates FM and measures the composite on synthetic samples. It also writes DAB multiplexes to IQ files (nothing is transmitted) and measures them: synchronisation, occupancy, spectrum mask, MER and the FIC. The measurements use NumPy.

![Architecture](../images/architecture.svg)
