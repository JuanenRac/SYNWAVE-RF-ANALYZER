# DAB: a file to measure, and the measurements

Written from ETSI EN 300 401 V2.1.1, transmission mode I. **Nothing here transmits:** the modulator writes a file of IQ samples and opens no radio. Everything has been tried on synthetic files only, never on a real receiver or a real transmitter. Levels are relative and uncalibrated.

To go from a recording back to the multiplex, sub-channel data included, see [IQ2ETI.md](IQ2ETI.md).

## Make a file

```bash
python -m synwave_analyzer dab-synth dab.cu8                          # a SIMULATED test multiplex
python -m synwave_analyzer dab-synth dab.cu8 --eti multiplex.eti      # the frames of an ETI(NI) file
python -m synwave_analyzer dab-synth mask.cf32 --oversample 2         # 4.096 MS/s, to see the mask further out
python -m synwave_analyzer dab-synth bad.cu8 --snr 12 --offset-hz 3500 --delay 5000
python -m synwave_analyzer --config synwave_analyzer/dab_receiver.json measure dab.cu8
```

Run them from `python/`, or after `pip install .`. The recording is always marked `synthetic`, also when the ETI file comes from a real multiplexer.

The test multiplex has two services whose sub-channels carry a counting pattern, not audio. From an ETI file only equal error protection is modulated; unequal error protection (usual for DAB with MPEG Layer II) and a reconfiguration within the file are refused. Transmitter identification (TII) is not generated. The time interleaver runs around the whole file, so a player can loop it.

## What is measured

`measure`, and `GET /api/v1/analyzer/dab` while the frequency of the settings is in band III. The sample rate has to be 2.048, 4.096 or 8.192 MS/s; the higher ones are meant for files made without noise above the multiplex.

| Field | Meaning |
|---|---|
| `status` | `ok`, `no_dab_signal` (with `reason`) or `sample_rate_not_supported` |
| `sync` | first sample of a transmission frame, frames analysed, frequency error in hertz and how far the phase reference symbol stands out |
| `occupancy` | 99 % occupied bandwidth, active carriers of 1536 and depth of the null symbol |
| `mer_db` | modulation error ratio, one gain for each carrier; on a very poor signal wrong decisions make it read too well |
| `snr_db` | signal to noise ratio within the carriers, from the null symbol; `null` when there is no noise to read. Identification of the transmitter (TII), sent in that symbol by real stations, would make it read low |
| `impulse_response` | level in dB of each path against the strongest one, from `first_us` in steps of `step_us`: echoes and other transmitters of the network |
| `constellation` | 384 differential symbols of the first frame, `i` and `q`, scaled to a mean size of one |
| `mask` | worst margin in dB against both out-of-band masks of EN 300 401 clause 15.4 (negative: exceeded), per 4 kHz |
| `multiplex` | `ensemble`, `capacity`, `subchannels`, `services` and `fic`, with the names of the DAB telemetry of SYNWAVE-CORE |

What the FIC does not say, or what is not read, is `null`: audio levels, DLS and slideshow are never filled. A sub-channel with unequal error protection (DAB with MPEG Layer II) is read with its size, bit rate and level from table 8; the modulator still refuses it.

## Limits of the spectrum mask

- Only the band of the recording is checked: `checked_up_to_offset_hz` says how far. At 2.048 MS/s that is about 1 MHz, and what lies beyond folds back into it; the mask goes out to 3 MHz.
- The noise, the filters and the dynamic range of the receiver are part of what is measured. An 8 bit receiver cannot show levels as low as the far end of the mask, so a failure there may be the receiver's and not the transmitter's.
- It is no substitute for a calibrated spectrum analyzer.

## Speed

Python with [NumPy](THIRD_PARTY.md): making or measuring a few frames of 96 ms takes about a second on a desktop computer (not timed on the compute module). The results are snapshots, not a continuous watch.
