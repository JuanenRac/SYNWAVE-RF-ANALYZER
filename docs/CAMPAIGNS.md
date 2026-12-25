# Measurement campaigns

Reception only. A campaign is a route of frequencies the analyzer measures one after another, by hand or on a schedule; each run is kept, turned into a CSV or PDF report and compared with another. **Off as it comes**: the switch of the whole, and the switch of each campaign for its schedule. Tried on synthetic signals only, never with a real receiver.

## A campaign

```json
{
  "name": "city route",
  "enabled": true,
  "frequencies": [{"frequency_hz": 98000000, "label": "site A"}, 100500000],
  "blocks": 2,
  "schedule": {"daily_at_utc": ["08:00", "20:00"]}
}
```

`range` (`start_hz`, `stop_hz`, `step_hz`) may replace `frequencies`; up to 200 points and 32 campaigns. `blocks` (1 to 20) are measured at each point. `schedule` is `null`, `{"every_minutes": N}` or `{"daily_at_utc": [...]}`; a daily run not started within an hour of its time is not made up.

```bash
python -m synwave_analyzer campaign save plan.json
python -m synwave_analyzer campaign run "city route" --rtl --out run.pdf --lang es
python -m synwave_analyzer campaign runs
python -m synwave_analyzer campaign report RUN --out run.csv
python -m synwave_analyzer campaign compare RUN_A RUN_B --out changes.pdf --lang de
python -m synwave_analyzer campaign enable            # the schedules of a running `serve`; or disable
```

`run` on the command line measures at once, whatever the switch says.

## Settings

| Key of `receiver.json` | Meaning |
|---|---|
| `campaigns` | the switch of the service while the file says nothing; `false` |
| `campaign_file` | empty: `~/.synwave/analyzer_campaigns.json` |
| `campaign_dir` | empty: `~/.synwave/analyzer_campaigns`, one JSON file for each run |
| `campaign_keep_runs` | runs kept of each campaign; 0 keeps all |

## HTTP API

While a run is under way the service measures one point between two live blocks. A recording cannot be tuned, so it has no campaigns (`available: false`).

- `GET /api/v1/analyzer/campaigns`: `campaigns` with `enabled`, `available`, `running` (`campaign`, `run`, `done`, `points`), `error`, `campaigns` and `runs` (`id`, `campaign`, `started_utc`, `status`, `origin`, `simulated`, `points`).
- `POST` to the same path (JSON, token if there is one), one `action`: `enable` (`enabled`), `save` (`campaign`), `delete` (`name`), `run` (`name`), `cancel` (the run is kept as `partial`), `delete_run` (`run`). 400 for a bad value, 409 `not_tunable` when off, busy or nothing to tune.
- `GET .../campaigns/run?id=RUN&format=json|csv|pdf&lang=es`
- `GET .../campaigns/compare?a=RUN&b=RUN&format=json|csv|pdf&lang=es`

## Reading a run and a comparison

Every run says `origin`, `simulated`, `conditions` (receiver, gain, sample rate, channel width) and `calibrated` with its profile: without one, levels are dBFS and relative. A point that could not be measured has `blocks` 0 and its `error`, and the run is `partial`.

A comparison subtracts levels only when both runs have the same origin and conditions (`levels_comparable`, else `differences`), and dBm only when both points have it. A point counts as present with 10 dB of signal to noise ratio: `state` is `appeared`, `gone`, `both`, `only_before` or `only_after`.

The CSV columns have fixed English names. The PDF comes in en, es, de, fr, it, ja, zh and pt; Japanese and Chinese use the standard fonts of the PDF reader, which are not embedded.
