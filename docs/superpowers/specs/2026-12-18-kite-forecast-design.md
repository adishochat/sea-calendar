# Kite windows from the wind forecast, next to the email alerts (design)

Status: approved, 2026-12-18. Size: small feature in `scripts/sea_calendar.py`. The rule's numbers are set from the
2026-12-17 occurrence alone: the user chose no backtest (2026-12-18).

## Intent

On 2026-12-17 there was kiteable wind at Dor from 11:30 until sunset, and the calendar showed nothing: the
"יש משהו?" app sent no email, and since 2026-12-04 the tool has no kite estimate of its own. The user wants a day
like that to show next time.

What counts as useful notice (user, 2026-12-17): 2–3 days ahead is best, the evening before is good, the morning of
the day is the last useful moment. A "it is blowing now" check at noon is too late, so this has to come from
forecasts.

## Goals

- A forecast-based kite event, kept apart from the app's alert events, for today through +10 days where the
  models reach that far (user, 2026-12-18: "use 10 days forecast, if available"), refreshed at every scheduled run
  (Sunday, 06:00, 20:00) and removed when the forecast drops.
- Up to about 33% false alarms is acceptable for now (user, 2026-12-17). The numbers are settings, so this can be
  tuned later.
- A failed forecast fetch no longer stops the Gmail alert check (bug found in the 12-17 debrief:
  `run_sync` fetches the forecast first and only then runs `kite_step`).

## Non-goals

- A live check of measured wind during the day.
- Phone notifications or event reminders (events stay reminder-free, like the others).
- Windguru WRF-9 (stays an optional, separate step if the recorded history shows the Open-Meteo models miss days like 12-17).
- Changing the app alert events or their rules.

## Anti-goals

- Mixing up the two sources: a forecast event must never look like, replace, or remove an app alert event, and the
  reverse. They are separate (user, 2026-12-17).
- Touching the old kite-estimate events (marker `kind: "kite"`), which stay left alone.
- A rule so loose the user stops trusting it (well over 33% false alarms in the recorded history).

## The events

| Source | Title | Colour | Marker `kind` |
|---|---|---|---|
| App email "יש רוח" | `🪁 קייט – יש רוח` | green (10) | `kite_alert` (unchanged) |
| App email "אולי" | `🪁 קייט – אולי` | yellow (5) | `kite_alert` (unchanged) |
| **Forecast (new)** | `🪁 קייט – תחזית` | orange (6) | `kite_forecast` |

- Location: the beach name from settings. The description lists, per model, average and max wind, gusts and
  direction for the window, plus the line saying it is an automatic estimate.
- ~~Both kinds may exist for the same day and hours.~~ Changed 2026-12-19, see the last addendum: one kite source
  per day.
- Tentative, shows as free, no reminders, same calendar ("תחזית ים"), like every other event.
- A deleted forecast event is not recreated for that day (same as swim events).

## The rule

Open-Meteo is asked for several models in one request of its own (separate from the swim request, so a
failure of one never stops the other) (candidates: `ecmwf_ifs025`, `icon_seamless`, `gfs_seamless`,
`meteofrance_seamless`, `ukmo_seamless`: all five by default). An hour counts when at least
`min_models` models forecast an average wind of at least `min_wind_kn`, in daylight. Hours join into windows of at
least `min_window_minutes`, like swim.

**Wind direction.** A model counts for an hour only if its wind comes from the sea side: Dor faces west, so from
180° through 270° to 360° (south through west to north). East wind is offshore there: not kiteable, and dangerous.
Found while building (2026-12-18): without it, the live forecast for 20–24/12 fired on 5 of 11 days, all on
14–20 kn from 67–93° (east). 12-17 was from about 320° (NW). My call; `direction_filter: null` turns it off.
**Changed the same day:** the user said east wind is also good, so the default is now `direction_filter: null` (any
direction). The filter stays available as a setting, and the tuning tool still compares limited ranges.

Settings (`kite_forecast` in `config.json`): `enabled`, `models`, `min_wind_kn`, `min_models`, `direction_filter`
(`{"from_deg": 180, "to_deg": 360}`), `horizon_days` (10), `history`, `history_days`.
Starting values: `min_wind_kn` 14, `min_models` 1 (from 2026-12-17, above).

**Ten days, where available.** Models reach different distances (roughly: GFS and ECMWF 10+ days, ICON and UKMO about
7, Météo-France about 4; checked against Open-Meteo when built). Each day uses the models that have data for it.
On a day where fewer than `min_models` models have data, the bar is all the models that do (my call: otherwise far
days could never pass). The description says how many days ahead the event is and how many models it rests on, so a
9-day event reads as the long shot it is. There is no backtest (user, 2026-12-18), so `horizon_days` starts at 10.

## Forecast history (database)

**Why it's needed.** Open-Meteo keeps old forecasts only a limited number of days back per date (about 7), so lead
times of 8–10 days can't be checked against the past, and any later re-tuning ("maybe we will config it in the
future", user 2026-12-17) needs the exact numbers each run saw. So every scheduled run records what it fetched.

**What it is.** One SQLite file, `~/.sea-calendar/forecasts.sqlite`, next to `state.json`. Python's built-in
`sqlite3`: no server, no package, nothing to install. Written by the server's runs only, never committed
(`.gitignore` gets `*.sqlite`). Tables:

- `forecast(run_at, model, valid_at, lead_days, wind_kn, gust_kn, dir_deg)`: daylight hours only, today through
  +`horizon_days`, one row per model per hour per run.
- `kite_day(date, source, level, spot)`: the app's alert days, filled automatically from the alerts each run reads
  (`source = 'app'`). Days the user reports (like 2026-12-17) live in the repo, in `data/kite_days.csv`
  (`date,source,note`): the deploy copies only the script, so the server doesn't read that file; a later tuning
  joins the two. The user's kite days don't need to be private (user, 2026-12-18).
- `fired(run_at, date, start, end, models)`: the forecast kite windows each run decided on, so the false-alarm rate
  can be measured later from the record, not reconstructed.

**Size.** About 5 models × 11 days × 12 daylight hours ≈ 660 rows per run, 3 runs a day: roughly 20–30 MB a year.
Rows older than 2 years are deleted at the end of a run (`kite_forecast.history_days`, default 730).

**Failure is never fatal.** A database error logs `warning: forecast history skipped: ...` and the run goes on, like
the Gmail step.

**Later tuning.** When the user wants to tune the rule, the recorded forecasts (including 8–10 day lead times) and
`fired` windows are compared with the app days and `data/kite_days.csv`. No command for that now (user, 2026-12-18).

## Staying free (Oracle Cloud Always Free)

The tool must keep costing nothing (user, 2026-12-18).

- **No new cloud service.** No Oracle Autonomous Database, Object Storage or extra block volume: the database is a
  file on the existing VM's boot volume. (My call: an Autonomous Database is also Always Free but needs a driver and a
  wallet, and Oracle stops it after 7 idle days; a file is simpler and can't start billing.)
- **Disk.** 20–30 MB a year against the boot volume, with the 2-year prune as a cap. `check` prints the file size.
- **CPU and memory.** A run stays a few seconds of Python, 3 times a day. Nothing runs in the background.
- **Open-Meteo.** Free for non-commercial use up to 10,000 calls a day. Several models in one request count as a few
  calls; 3 runs a day plus an occasional `check` is far below the limit.
- **Google APIs.** Calendar and Gmail read use the free quota; this adds no Google calls.
- **Not covered by this change:** Oracle can reclaim an Always Free VM that stays almost idle for 7 days. That risk
  is unchanged (SKILL.md already says to check the VM exists if updates stop); this tool adds no load to avoid it.

## The 2026-12-17 occurrence (what set the rule)

Real wind at Dor from 11:30 until sunset (16:36). What Open-Meteo's models forecast for 11:00–17:00, average wind:

| Made | GFS | Météo-France | ECMWF | ICON (= old default) | UKMO |
|---|---|---|---|---|---|
| same day | 15.8–19.0 | up to 18.4 (15–16h) | ≤ 9 | ≤ 12 | ≤ 12 |
| 1 day before | 14.0–17.5 from 10:00 | 15.5–18.2 (15–17h) | ≤ 10.6 | ≤ 12.6 | ≤ 13.8 |
| 2 days before | ≤ 13.5 | 14.9 (15–16h) | ≤ 13.1 | ≤ 12.9 | ≤ 13.6 |
| 3+ days before | ≤ 13.7 (noise: 7 days before said 32) | – | ≤ 13.1 | noise | ≤ 12.8 |

The old rule (default model above 16 kn) never fired. **Any one model at 14 kn or more** fires the evening before on
GFS for 10:00 until dark, matching what happened, and 2 days before on Météo-France for 15:00–17:00. So the
starting rule is `min_wind_kn: 14`, `min_models: 1`. The user accepts up to about 33% false alarms and may tune it
later from the recorded history.

Model reach on 2026-12-18: ECMWF about 14 days, GFS about 15, ICON about 7, UKMO about 6, Météo-France about 4. Days
8–10 rest on ECMWF and GFS only.

## Approaches considered

1. **Any of several models above a bar (chosen, with `min_models` as a knob).** Catches days only one model sees,
   which is the point after 12-17; `min_models` lets us tighten it if it is too noisy.
2. Bring back the old rule as it was (default model, above 16 kn). Simplest, but the app (which reads several models)
   missed 12-17, so one model alone is unlikely to have caught it.
3. Gust-based rule. Gusts are noisier, and on 12-17 average wind alone was enough.

## How it gets built (my calls)

1. (Dropped: no backtest, user 2026-12-18. The rule comes from the 12-17 occurrence above.)
2. Add `kite_forecast` as a new event kind that reuses the swim sync machinery (`sync_calendar` add / move /
   remove / remember deletions), with its own dates: today through +`horizon_days` at every run, whatever the mode. The models request asks for
   `horizon_days + 1` forecast days. Its failure is a warning only.
3. Fix the ordering: the Gmail alert step runs even when the forecast fetch fails (the run still ends with
   `ok: false` as today).
4. `check` prints the per-model hourly wind and the forecast kite windows.
5. Forecast history: record each run's model numbers, decisions and app alert days in the SQLite file; prune old
   rows.
6. Tests for the rule, the separation from `kite_alert` events, the failed-fetch case and the history (in-memory
   SQLite). They run without network.

## Deploy notes

- New config keys are optional; defaults: `min_wind_kn` 14, `min_models` 1, `horizon_days` 10.
- `status.json` fields don't change. `eventsThisWeek` still counts swim events only, and `nextKiteWindow` /
  `kiteEventsThisWeek` still count app alert events only (the dashboard's `level` stays `yes` / `maybe`).
- One extra Open-Meteo request per run (the models request), far inside the free limit.
- New file on the server: `~/.sea-calendar/forecasts.sqlite`, created by the first run. Nothing to install.
- No new commands. `check` also prints the forecast kite windows.

## Left to the builder

- How the description lays out per-model numbers.
- Where in `print_check` the new lines go.

## Addendum (2026-12-18): tuning from reports and measured wind

The user will report when a forecast came true (`hit`) or when there was kite wind and no forecast (`miss`), and
asked that the rule stay adjustable. They also said: don't assume an unreported day was a false alarm; use the
weather stations at Hadera, Zikhron Ya'akov or Caesarea (about the same wind as Dor) if possible.

- Reports go in `data/kite_days.csv` (`date,outcome,start,end,note`; outcome `hit` / `miss` / `false`).
- Measured wind: the IMS Envista API, stations Hadera Port and Zikhron Ya'akov (Caesarea has no IMS station). The
  public last-hour file has both, but only the last hour. The user chose the free IMS API key (history for any
  date, usable from a cloud session) over saving the public file hourly on the server.
- The key lives in the app's folder on the server, next to the Google sign-in: `~/.sea-calendar/ims_token.txt`
  (user, 2026-12-18: "put the key inside the app, in the same place which is the google api"). So the tuning tool
  runs on the server (read-only, from a clone there) and the user pastes its output, unless a session is linked to
  the server.
- `scripts/tune_kite.py` decides what happened (report > measured wind > unknown, unknown never
  counted), fetches what each model said 0–3 days before from Open-Meteo's Previous Runs API, runs the same
  `kite_forecast_windows`, and ranks settings by kite days caught at a chosen lead within 33% false alarms. Leads with
  a model missing (Open-Meteo refusals) are marked INCOMPLETE and never ranked.
- Adjusting = changing the `kite_forecast` defaults in `DEFAULT_CONFIG` through a PR, with the user's OK.
- Unverified until the key exists: the IMS station data format and units (parsed as m/s, `WS`/`WSmax`/`WD`
  channels, as the open-source wrapper ims-envista uses).

## Addendum (2026-12-19): the user's thresholds

"For all directions, I want at least 17 kt (forecast) and 18 kt (actual wind)." So `kite_forecast.min_wind_kn`
is 17 (any direction) and the tuning tool's measured-wind bar (`OBS_MIN_KN`, `--obs-min-kn`) is 18. These are the
user's numbers: the tuning tool may show how other values would have scored, but changing them is the user's call.
On 2026-12-17 the 17 kn rule still fires the evening before (GFS 12:00 and 15:00–17:00), not 2 days before.

## Addendum (2026-12-19): no double kite events

"Don't put double events. יש רוח > תחזית." Asked further, the user chose: **יש רוח > תחזית > אולי**, and **one kite
source per day** (the higher one wins the whole day, any spot, not only overlapping hours).

- `resolve_kite_priority(wanted, windows)` filters before either source is synced, so the lower events are removed
  (or never added) and come back if the higher one disappears.
- If one source fails in a run, the days it already has in the calendar stand in for it.
- `status.json` keeps its shape; its kite fields count the app alert events actually in the calendar.
- History keeps the rule's own decision: `fired` records forecast windows before this filter.
