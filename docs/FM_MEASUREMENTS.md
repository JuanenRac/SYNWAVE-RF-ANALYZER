# FM measurements

`python/synwave_analyzer/fm.py` works on complex baseband samples; `fm_report.py` takes the channel out of a received block or a recording ([RECEIVER.md](RECEIVER.md)). Only synthetic samples have fed it so far: nothing was measured on hardware.

| Figure | Meaning |
|---|---|
| `carrier_offset_hz` | Mean frequency of the block |
| `peak_deviation_hz`, `over_deviation` | Largest deviation from it; flagged above 75 kHz |
| `pilot_deviation_hz` | Peak deviation of the 19 kHz pilot |
| `pilot_frequency_hz` | Frequency of the pilot, on the clock of the receiver; `null` below 1 kHz of deviation |
| `stereo_band_rms_hz` | RMS deviation from 23 to 53 kHz |
| `rds_band_rms_hz` | RMS deviation around 57 kHz |
| `mpx_power_dbr` | MPX power against a sine of 19 kHz peak deviation (ITU-R BS.412) |
| `bs412_window_complete` | False for a block shorter than 60 s |
| `bs412` | MPX power over the latest measured blocks, up to 60 s: `power_dbr`, `covered_s` and `complete`. A receiver leaves gaps between blocks |
| `rds_deviation_hz` | Peak deviation of the 57 kHz subcarrier, noise of its band included; `null` without a group in the block |

`telemetry` holds the same results as the `mpx` and `rds` objects of the FM telemetry of SYNWAVE-CORE, for the server. What a receiver cannot know (`rds.enabled`) is `null`, and `simulated` says where the samples came from.

## Carrier check

Before any figure, the spread of the envelope of the channel is compared with its mean. Without a steady carrier the answer is `no_carrier` and there are no figures: noise is never read as a station.

## RDS

`rds.py` recovers the 57 kHz subcarrier and decodes PI, PS (name), radiotext, PTY, TP, TA, music or speech, clock time and other frequencies from the groups whose four check words are right; no error correction. `groups_per_second` and `block_error_rate` are those of the latest block, the rate counted from its first good group. A field not received yet is `null`. Characters outside printable ASCII read as `?`. What was read is kept from block to block until the carrier is lost or the PI changes.

Limits: no C++ version, no declared uncertainty, no stereo separation or audio, `mpx_power_dbr` covers one block and `bs412` only the measured blocks, and the peak deviation includes the noise of a weak signal.
