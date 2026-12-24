# synwave-iq2eti: from IQ samples to ETI

A DAB demodulator of transmission mode I, written from ETSI EN 300 401 V2.1.1 and ETS 300 799. It reads complex samples at 2.048 MS/s and writes ETI(NI). Its first use is to check, without hardware, what a modulator puts out. **It only reads files (or a pipe); it opens no radio.** It has been tried on synthetic recordings only, never on a real receiver or a real transmitter.

## Use

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
build/synwave-iq2eti recording.cu8 multiplex.eti
```

The input is `.cu8` (also read for `.raw` and `.iq`), `.cs8`, `.cs16` or `.cf32`; `--format` says it for other names and `-` reads standard input. `--search` sets the largest frequency error looked for (200 kHz by default), `--memory` how much of the reference of each carrier is kept from earlier symbols (0 is plain differential detection), and `--subchannel ID:START:A|B:LEVEL:KBPS` describes equal protection sub-channels by hand when the FIC does not. A report in JSON goes to standard error: frames written and lost, FIB CRC errors, frequency and sample clock error and MER.

## What it does

| Step | How |
|---|---|
| Synchronisation | the null symbol against what follows it, the phase reference symbol for the start and the whole carriers of frequency error (confirmed by a second look), the guard intervals for the rest; followed frame by frame, with the sample clock error |
| Demodulation | differential, with a reference that keeps part of the earlier symbols; the turn common to the carriers and its slope are removed symbol by symbol; soft values weighted by the noise around each carrier |
| Decoding | frequency and time de-interleaving, depuncturing, Viterbi on 16-bit soft values, energy dispersal; equal protection (sets A and B) and the 64 profiles of unequal protection |
| FIC | FIG 0/0 (CIF count) and FIG 0/1 (sub-channels) of the FIBs whose CRC is right |
| Output | one ETI(NI) frame for each logical frame, with frame count and phase taken from the CIF count |

On air go the FIC and the sub-channels, and those come back byte for byte. What is not broadcast cannot: the signalling channel of the ETI header (MNSC) is written empty and there is no time stamp. Time de-interleaving needs sixteen CIFs, so the last fifteen logical frames of a recording are not written.

## Measured against others

The workflow `iq2eti.yml` builds multiplexes with ODR-DabMux, modulates them with ODR-DabMod, adds noise, frequency and clock error, echoes and an interfering carrier with a fixed seed, decodes the recordings and compares every byte. It does the same with the model of the modulator of SYNWAVE-FPGA, and runs two other demodulators, dab2eti (dabtools) and eti-cmdline (eti-stuff), on the same recordings. None of their code is in this repository; they are fetched and run by the workflow.

Measured in GitHub Actions on recordings of 12 s (501 logical frames of 24 ms), five sub-channels unless said. A cell is the number of logical frames whose sub-channel data came out without one wrong byte, and the frames that were written; a demodulator is not marked down for numbering its frames otherwise. SNR is signal over noise in the whole 2.048 MHz.

| Case | synwave-iq2eti | dab2eti | eti-cmdline |
|---|---|---|---|
| Clean recording | 477 of 477 | 432 of 432 | 346 of 360 |
| SNR 5 dB | 222 of 477 | 0 of 148 | 54 of 352 |
| SNR 6 dB | 461 of 477 | nothing | 286 of 352 |
| SNR 7 dB | 477 of 477 | 4 of 88 | 334 of 352 |
| SNR 10 dB | 477 of 477 | 282 of 308 | 339 of 352 |
| SNR 12 dB | 477 of 477 | 306 of 308 | 339 of 352 |
| Frequency error of 5 kHz | 477 of 477 | 344 of 344 | 339 of 352 |
| Frequency error of 35 kHz (above / below) | 477 / 477 | nothing / nothing | 339 of 352 / 255 of 268 |
| Frequency error of 100 or 190 kHz | 477 of 477 | nothing | nothing |
| Sample clock 100 ppm off (slow / fast receiver) | 473 / 477, all right | 139 of 432 / 358 of 376 | 344 of 360 / 342 of 359 |
| Echo of 200 us at -3 dB | 477 of 477 | 425 of 432 | 343 of 360 |
| Echo of 100 us as strong as the signal | 477 of 477 | nothing | 155 of 360 |
| Multiplex filled to 864 capacity units | 473 of 473 | 344 of 344 | 337 of 348 |
| Model of the SYNWAVE-FPGA modulator | 485 of 485 | 0 of 440 | 347 of 401 |
| Same, 10 dB, frequency and clock error | 485 of 485 | 0 of 232 | 92 of 108 |
| Processor seconds for each second of signal, all cases | 0.049 | 0.135 | 0.624 |

In every case of the bench synwave-iq2eti gives at least as many right frames as the other two, and every frame it writes is right from 7 dB on. Sub-channels of both sets of equal protection and all 64 profiles of unequal protection are among the cases.

Read it with these limits in mind. The other two are made to be used live with a radio: they take one to six seconds to lock, which counts against them on a short recording. dab2eti reads only from a tuner, so a stand-in library hands it the recording and imitates retuning; with a real tuner its frequency figures may differ. Their processor time includes what they do while they wait. welle.io has not been measured. These are computer figures; the speed on the compute module has not been measured.

## Limits

- Transmission mode I only, and a sample rate of 2.048 MS/s only.
- No live input from a radio yet; a recorder that writes to a pipe is not tried.
- A change of the configuration of the multiplex is followed from the FIC, without applying it at the announced instant: a few frames around it can be wrong.
- Tried with static echoes; not with a moving receiver (fading).
- Transmitter identification (TII) is ignored.
