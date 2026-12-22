# FM measurements

`python/synwave_analyzer/fm.py` works on complex baseband samples. Only its own synthetic generator feeds it today: no receiver exists and nothing was measured on hardware.

| Figure | Meaning |
|---|---|
| `carrier_offset_hz` | Mean frequency of the block |
| `peak_deviation_hz`, `over_deviation` | Largest deviation from it; flagged above 75 kHz |
| `pilot_deviation_hz` | Peak deviation of the 19 kHz pilot |
| `stereo_band_rms_hz` | RMS deviation from 23 to 53 kHz |
| `rds_band_rms_hz` | RMS deviation around 57 kHz |
| `mpx_power_dbr` | MPX power against a sine of 19 kHz peak deviation (ITU-R BS.412) |
| `bs412_window_complete` | False for a block shorter than 60 s |

Limits: no C++ version, no declared uncertainty, no stereo separation and no RDS decoding.
