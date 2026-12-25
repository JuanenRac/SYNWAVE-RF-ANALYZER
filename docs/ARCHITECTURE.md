# SYNWAVE-RF-ANALYZER architecture

Acquisition and measurement on a coupled sample of the output signal.

Results travel to the server with their quality. Measuring never grants permission to transmit, and no receiver or converter has been chosen.

Flow: Coupled sample (synthetic today) -> SYNWAVE-RF-ANALYZER (level metrics) -> Server (results with quality).

## DAB

The DAB modulator and the DAB measurements are described in [DAB.md](https://github.com/JuanenRac/SYNWAVE-RF-ANALYZER/blob/main/docs/DAB.md).

## Today

A measurement model on synthetic samples, in Python and in C++ with the same steps: spectrum with a Hann window, level, frequency, harmonics with total distortion and noise density, each figure with its declared uncertainty. A seeded synthetic generator and a portable noise source make one seed give the same block in both languages, and a parity test checks that they agree. Parameters live in a configuration file. Tests included. In Python it also demodulates FM and measures the composite on synthetic samples. It also writes DAB multiplexes to IQ files (nothing is transmitted) and measures them: synchronisation, occupancy, spectrum mask, MER and the FIC. A C++ demodulator turns a DAB recording back into ETI(NI), tried on synthetic files only. The measurements use NumPy. The analyzer also lists the signals that stand out of the noise floor with an estimated signal to noise ratio, keeps max hold and average traces, gives the DAB impulse response and constellation, sweeps a band wider than the receiver sees at once and writes CSV logs; tried on synthetic signals only.

It also measures the distortion of a test tone, the FM emission mask of FCC 47 CFR 73.317 and the power of the adjacent channels, and has markers, band names, a sweep over HTTP and a spectrum history over long periods. Reception with HackRF, Airspy or SoapySDR is optional and has never been tried with a real device. It also identifies the transmitters of a DAB recording (TII) and takes simulated faults on its synthetic signal.

Levels can be made absolute with a calibration against a reference that you provide: an assistant (`calibrate`, or the HTTP API) measures the offset to dBm and the frequency error of the receiver and keeps them in profiles for each antenna and attenuator. It is off as it comes; without a profile that holds, levels stay relative. Tried on synthetic captures only. See `docs/CALIBRATION.md`. SYNWAVE-SERVER offers the same steps at `/api/analyzer/calibration`; a profile saved through it spans 5 MHz unless another span is given.

![Architecture](../images/architecture.svg)
