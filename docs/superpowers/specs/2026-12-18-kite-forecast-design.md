# Kite windows from the wind forecast, next to the email alerts (design)

Status: proposed, 2026-12-18. Size: small feature in `scripts/sea_calendar.py`. The rule's numbers are set by a
backtest before it is switched on (step 1 below).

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
- Windguru WRF-9 (stays an optional, separate step if the backtest shows the Open-Meteo models miss days like 12-17).
- Changing the app alert events or their rules.

## Anti-goals

- Mixing up the two sources: a forecast event must never look like, replace, or remove an app alert event, and the
  reverse. They are separate (user, 2026-12-17).
- Touching the old kite-estimate events (marker `kind: "kite"`), which stay left alone.
- A rule so loose the user stops trusting it (well over 33% false alarms in the backtest).

## The events

| Source | Title | Colour | Marker `kind` |
|---|---|---|---|
| App email "יש רוח" | `🪁 קייט – יש רוח` | green (10) | `kite_alert` (unchanged) |
| App email "אולי" | `🪁 קייט – אולי` | yellow (5) | `kite_alert` (unchanged) |
| **Forecast (new)** | `🪁 קייט – תחזית` | orange (6) | `kite_forecast` |

- Location: the beach name from settings. The description lists, per model, average and max wind, gusts and
  direction for the window, plus the line saying it is an automatic estimate.
- Both kinds may exist for the same day and hours; neither affects the other (my call: the user asked for them to be
  kept separate, and seeing both agree is itself useful).
- Tentative, shows as free, no reminders, same calendar ("תחזית ים"), like every other event.
- A deleted forecast event is not recreated for that day (same as swim events).

## The rule

Open-Meteo is asked for several models in one request (candidates: `ecmwf_ifs025`, `icon_seamless`, `gfs_seamless`,
`meteofrance_seamless`, `ukmo_seamless`; the backtest picks the set). An hour counts when at least
`min_models` models forecast an average wind of at least `min_wind_kn`, in daylight. Hours join into windows of at
least `min_window_minutes`, like swim.

Settings (`kite_forecast` in `config.json`): `enabled`, `models`, `min_wind_kn`, `min_models`, `horizon_days` (10).
Starting values come from the backtest.

**Ten days, where available.** Models reach different distances (roughly: GFS and ECMWF 10+ days, ICON and UKMO about
7, Météo-France about 4; checked against Open-Meteo when built). Each day uses the models that have data for it.
On a day where fewer than `min_models` models have data, the bar is all the models that do (my call: otherwise far
days could never pass). The description says how many days ahead the event is and how many models it rests on, so a
9-day event reads as the long shot it is. If the backtest shows false alarms well over 33% from some lead time on,
`horizon_days` starts at the last lead time that meets it, and the user is told where the cut is and why.

## Forecast history (database)

**Why it's needed.** Open-Meteo keeps old forecasts only a limited number of days back per date (about 7), so lead
times of 8–10 days can't be checked against the past, and any later re-tuning ("maybe we will config it in the
future", user 2026-12-17) needs the exact numbers each run saw. So every scheduled run records what it fetched.

**What it is.** One SQLite file, `~/.sea-calendar/forecasts.sqlite`, next to `state.json`. Python's built-in
`sqlite3`: no server, no package, nothing to install. Written by the server's runs only, never committed
(`.gitignore` gets `*.sqlite`). Tables:

- `forecast(run_at, model, valid_at, lead_days, wind_kn, gust_kn, dir_deg)`: daylight hours only, today through
  +`horizon_days`, one row per model per hour per run.
- `kite_day(date, source, level, note)`: the known kite days. Filled automatically from the app's alert emails each
  run (`source = 'app'`); days the user reports (like 2026-12-17) are added with `source = 'user'` by a small command
  (`sea_calendar.py kite-day 2026-12-17`). Days the user reports are also kept in the repo, in `data/kite_days.csv`
  (`date,source,note`), and loaded into this table on every run, so they survive a lost server. The user's kite days
  don't need to be private (user, 2026-12-18).
- `fired(run_at, date, start, end, models)`: the forecast kite windows each run decided on, so the false-alarm rate
  can be measured later from the record, not reconstructed.

**Size.** About 5 models × 11 days × 12 daylight hours ≈ 660 rows per run, 3 runs a day: roughly 20–30 MB a year.
Rows older than 2 years are deleted at the end of a run (`kite_forecast.history_days`, default 730).

**Failure is never fatal.** A database error logs `warning: forecast history skipped: ...` and the run goes on, like
the Gmail step.

**Backtest uses both.** The backtest reads the Previous Runs API for the past (up to its limit) and this database for
everything it has recorded since it was switched on, including 8–10 day lead times. A `backtest` command prints the
catch rate and false-alarm rate per lead time, for the current settings or for given ones.

## Staying free (Oracle Cloud Always Free)

The tool must keep costing nothing (user, 2026-12-18).

- **No new cloud service.** No Oracle Autonomous Database, Object Storage or extra block volume: the database is a
  file on the existing VM's boot volume. (My call: an Autonomous Database is also Always Free but needs a driver and a
  wallet, and Oracle stops it after 7 idle days; a file is simpler and can't start billing.)
- **Disk.** 20–30 MB a year against the boot volume, with the 2-year prune as a cap. `check` prints the file size.
- **CPU and memory.** A run stays a few seconds of Python, 3 times a day. Nothing runs in the background.
- **Open-Meteo.** Free for non-commercial use up to 10,000 calls a day. Several models in one request count as a few
  calls; 3 runs a day plus an occasional `check` or `backtest` is far below the limit. `backtest` caches what it fetched
  in the database so it doesn't fetch the same past day twice.
- **Google APIs.** Calendar and Gmail read use the free quota; this adds no Google calls.
- **Not covered by this change:** Oracle can reclaim an Always Free VM that stays almost idle for 7 days. That risk
  is unchanged (SKILL.md already says to check the VM exists if updates stop); this tool adds no load to avoid it.

## Approaches considered

1. **Any of several models above a bar (chosen, with `min_models` as a knob).** Catches days only one model sees,
   which is the point after 12-17; `min_models` lets us tighten it if it is too noisy.
2. Bring back the old rule as it was (default model, above 16 kn). Simplest, but the app (which reads several models)
   missed 12-17, so one model alone is unlikely to have caught it.
3. Gust-based rule. Gusts are noisier; kept as a fallback if the backtest shows average wind can't separate good days.

## How it gets built (my calls)

1. **Backtest first, before any code ships.** Open-Meteo's Previous Runs API keeps what each model forecast on earlier
   days for a date (up to about 7 days back; to be confirmed). For every day since October: the forecast at each
   lead time it offers, from about 7 days ahead down to that morning, against the
   known kite days (the app's "יש רוח" emails, plus 12-17 and any day the user adds). Pick the model set and numbers
   that catch 12-17 with ≤33% false alarms, and report the false-alarm rate per lead time. Lead times of 8–10 days
   can't be backtested if the API stops at 7: they are shown as unverified (description says so) unless the user
   prefers to stop at the last verified lead time. A day the app missed counts as "not kiteable" unless the user says
   otherwise, so the false-alarm figure is pessimistic. If no setting catches 12-17 in time, stop and report: no
   forecast rule is worth adding.
2. Add `kite_forecast` as a new event kind that reuses the swim sync machinery (`sync_calendar` add / move /
   remove / remember deletions), with its own dates: today through +`horizon_days` at every run, whatever the mode. The wind request asks for
   enough forecast days to cover it (today it asks for 9).
3. Fix the ordering: the Gmail alert step runs even when the forecast fetch fails (the run still ends with
   `ok: false` as today).
4. `check` prints the per-model hourly wind and the forecast kite windows.
5. Forecast history: record each run's model numbers and decisions in the SQLite file; `kite-day` and `backtest`
   commands; prune old rows.
6. Tests for the rule, the separation from `kite_alert` events, the failed-fetch case and the history (in-memory
   SQLite). They run without network.

## Deploy notes

- New config keys are optional; defaults are the backtest values.
- `status.json` fields don't change. `eventsThisWeek` still counts swim events only.
- The extra models come in the same wind request to Open-Meteo, so a run makes no extra request.
- New file on the server: `~/.sea-calendar/forecasts.sqlite`, created by the first run. Nothing to install.
- New commands: `kite-day` (add a known kite day) and `backtest`.

## Left to the builder

- How the description lays out per-model numbers.
- Where in `print_check` the new lines go.
