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

RESULTS

## Limits

- Transmission mode I only, and a sample rate of 2.048 MS/s only.
- No live input from a radio yet; a recorder that writes to a pipe is not tried.
- A change of the configuration of the multiplex is followed from the FIC, without applying it at the announced instant: a few frames around it can be wrong.
- Tried with static echoes; not with a moving receiver (fading).
- Transmitter identification (TII) is ignored.
