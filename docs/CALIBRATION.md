# Calibration against a reference

Reception only. The analyzer reads levels in dB relative to the full scale of the receiver (dBFS) and frequencies with the error of the receiver's crystal. A calibration profile adds, **beside** those figures, power in dBm and the corrected frequency. It is **off as it comes**, it is never guessed, and it has been tried on synthetic captures only, never with a real device.

The result is only as good as the reference you give: the analyzer cannot check it.

## What you need

- A signal whose **level** you know, in dBm, at the input of the antenna chain (before the attenuator): for instance a signal generator, or a level read with a calibrated instrument.
- A signal whose **frequency** you know exactly: an unmodulated carrier, or an FM station.

Either step can be left out: a profile may hold only a level or only a frequency.

## Assistant

```bash
python -m synwave_analyzer calibrate --rtl --lang es     # en es de fr it ja zh pt
python -m synwave_analyzer calibrate --synthetic         # to try it: the profile is marked as simulated
python -m synwave_analyzer calibration list
python -m synwave_analyzer calibration enable            # or disable
python -m synwave_analyzer calibration select roof       # without a name: none
python -m synwave_analyzer calibration delete roof
```

Saving a profile selects it. The assistant asks whether to switch the calibration on. A running `serve` reads the file when it starts: use the API to change it while it runs.

## Settings

| Key of `receiver.json` | Meaning |
|---|---|
| `calibration` | the switch while the file says nothing; `false` as it comes |
| `calibration_file` | the file of the profiles; empty: `~/.synwave/analyzer_calibration.json` (`--calibration FILE` overrides it) |

## When a profile applies

A profile is one antenna with one attenuator. Change either and select (or make) another one.

| `level_reason`, `frequency_reason` | Meaning |
|---|---|
| `null` | it applies |
| `disabled` | the calibration is off |
| `no_block` | nothing measured yet |
| `no_profile` | no profile selected |
| `no_level`, `no_frequency` | the profile was saved without that step |
| `recording` | a file is being played: the gain it was taken with is not known |
| `other_receiver` | another kind of receiver or `device_index`; a simulated profile never applies to a received signal, nor the other way round |
| `other_gain` | `gain_db` (or the LNA gain of a HackRF) differs |
| `other_ppm` | the `ppm` setting differs from the one the error was measured with |
| `other_frequency` | further than `span_hz` (5 MHz by default) from the reference frequency |
| `overload` | the block is clipped |

Signals and markers further than `span_hz` from the reference have `power_dbm` / `level_dbm` null. The sweep, the waterfall, the traces and the spectrum history stay in dBFS.

## HTTP API

`GET /api/v1/analyzer/calibration` gives `calibration_profiles`: `enabled`, `profile`, `profiles`, `draft` (measured, not yet saved) and `status`. `POST` to the same path, with `Content-Type: application/json` and the token if there is one, takes one `action`:

| `action` | Other keys |
|---|---|
| `enable` | `enabled` (true or false) |
| `measure_level` | `reference_hz`, `reference_dbm` |
| `measure_frequency` | `reference_hz`, `method`: `carrier` (default) or `fm_station` |
| `save` | `name`, `antenna`, `attenuator_db`, `span_hz` |
| `discard` | drops the measurements not saved |
| `select` | `profile` (a name, or null) |
| `delete` | `name` |

The measurements use the latest block: tune first (`/tuning`) so that the reference is in view. Refusals: 400 for a bad value, 409 `not_measured` when there is no usable signal (too weak, overloaded, stale, a recording, more than 200 ppm away), 500 `not_saved` when the file cannot be written.

Every answer of the analyzer carries `calibrated` (true only while the level of the selected profile applies) and `calibration`: `enabled`, `profile`, `simulated_profile`, `level_applied`, `level_reason`, `level_offset_db`, `frequency_applied`, `frequency_reason`, `frequency_error_ppm`. `level_unit` stays `dBFS`: the figures in dBm are separate keys (`channel.power_dbm`, `signals[].power_dbm`, `markers[].level_dbm`), and `frequency_corrected_hz` (also in each signal). All are null when not known.

`level_offset_db` is what to add to a level in dBFS of the spectrum around the reference to read dBm.
