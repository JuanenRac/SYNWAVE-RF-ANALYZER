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

## Comparing with what is generated

SYNWAVE-BROADCAST says what it generates under the names of `telemetry.mpx`, in the same units:

| Name | Unit | Here | In the generator |
|---|---|---|---|
| `deviation_peak_hz` | Hz, peak | in the latest block (`peak_deviation_hz`) | since the last status |
| `power_dbr` | dBr, ITU-R BS.412 | over the measured blocks of up to 60 s (`bs412`) | over up to 60 s |
| `pilot_deviation_hz` | Hz, peak | correlation at 19 kHz | pilot loop |
| `pilot_frequency_hz` | Hz | on the clock of the receiver | on the sample rate of the signal |
| `rds_deviation_hz` | Hz, peak | 99.9 % of the envelope, noise of its band included | mean of the demodulated envelope |

`telemetry.mpx.power_dbr` is the figure of the window, while `mpx_power_dbr` is that of one block. A received figure also carries what the transmitter
and the receiver add; no tolerance between the two is declared.

## Occupancy and the ITU mask (`itu`)

Off as it comes: `fm_itu` in the settings or `POST /api/v1/analyzer/options`. With a station, `fm.itu` adds up the blocks since the tuning last changed:

- `occupancy`: `obw_99_hz` (99 % of the power, ITU-R SM.443) with `lower_offset_hz` and `upper_offset_hz`, and `width_26db_hz`, within 250 kHz of the carrier and above the noise.
- `mask`: ITU-R SM.1268 Annex 1. Resolution bandwidth 10 kHz, max hold, the strongest point as 0 dB, straight lines through (74 kHz, 0 dB), (107.5 kHz, -15 dB), (124 kHz, -30 dB) and (152.5 kHz, -40 dB) on both sides. `passed` is `false` when a point above the limit stands clear of the noise, `null` when the noise is too near the limit to tell (`reason`: `noise`) or the receiver does not see 152.5 kHz on both sides (`out_of_view`). The method asks for 5 minutes: `complete` says whether `covered_s` reached them. `curve` holds the offsets, levels and limits to draw it.

The Recommendation calls this a "go - no go" indication that does not replace a measurement of the deviation.

## History of deviation and MPX power

Off as it comes: `fm_history`. `GET /api/v1/analyzer/fm/history` gives `statistics` and `series`; `POST` to the same path with `{"action": "reset"}` empties both.

- `series`: one line for each `fm_history_interval_s` (60 s): time, frequency, whether simulated, peak deviation, share of samples above 77 kHz, MPX power, pilot and RDS deviation. The last one says `open` while it is still being filled. At most 1440 are kept in memory; with `fm_history_dir` each closed line also goes to `fm-YYYYMMDD.jsonl` (`fm_history_days` 0 keeps all).
- `statistics` (ITU-R SM.1268 Annex 2), since the tuning last changed: shares of samples above 75 and 77 kHz, peak, distribution in steps of 1 kHz, highest MPX power over 60 s. `deviation_passed` is `false` as soon as more than 1e-6 of the samples pass 77 kHz, `mpx_passed` when the power passes 0.2 dBr; `true` only after 15 minutes of measured blocks, `null` before. No uncertainty is declared, and a noisy reception raises the peaks.

## Switching it off

`fm_figures` (in the settings or `POST /api/v1/analyzer/options`, on as it comes) switches off the FM figures, the composite and RDS: `fm` is then
`{"status": "off"}`.

## Distortion of the audio (`audio`)

The mono audio (L+R, up to 15 kHz) is taken from the composite and de-emphasised (`audio_deemphasis_us`). A figure is only given while a **test tone** from 50 Hz to 7.5 kHz holds at least 90 % of the audio: `tone_hz`, `tone_deviation_hz`, `thd_percent`, `thd_db` (harmonics 2 to 10 that fit under 15 kHz) and `thd_n_percent`. With programme or silence the answer is `{"status": "no_tone"}`. The distortion of the receiver is part of the figure.

## Emission mask (`mask`)

The limits of FCC 47 CFR 73.317 around the carrier, against the power of the unmodulated carrier:

| Distance from the carrier | Limit |
|---|---|
| 120 to 240 kHz | -25 dB |
| 240 to 600 kHz | -35 dB |
| beyond 600 kHz | -80 dB |

Each zone has `passed` (`true`, `false` or `null`), `worst_margin_db` and `worst_offset_hz`. A zone outside the recording, or whose limit lies less than 6 dB above the noise of the receiver, gets `null` and the reason: it is never counted as passed. An 8-bit receiver cannot judge the -80 dB zone. `passed` of the whole is `false` with any zone failed, `true` when the first two passed, otherwise `null`. A neighbouring station received off the air fails the mask too: judge a transmitter on a cable with enough attenuation in front of the receiver. It is a check on the bench, not a certification.

`telemetry` holds the same results as the `mpx` and `rds` objects of the FM telemetry of SYNWAVE-CORE, for the server. What a receiver cannot know (`rds.enabled`) is `null`, and `simulated` says where the samples came from.

## Carrier check

Before any figure, the spread of the envelope of the channel is compared with its mean. Without a steady carrier the answer is `no_carrier` and there are no figures: noise is never read as a station.

## RDS

`rds.py` recovers the 57 kHz subcarrier and decodes PI, PS (name), radiotext, PTY, TP, TA, music or speech, clock time and other frequencies from the groups whose four check words are right; no error correction. `groups_per_second` and `block_error_rate` are those of the latest block, the rate counted from its first good group. A field not received yet is `null`. Characters outside printable ASCII read as `?`. What was read is kept from block to block until the carrier is lost or the PI changes.

Limits: no C++ version, no declared uncertainty, no stereo separation, `mpx_power_dbr` covers one block and `bs412` only the measured blocks, and the peak deviation includes the noise of a weak signal.
