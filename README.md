# sea-calendar

Puts **swimming** windows into Google Calendar from sea forecasts
(wind, waves, daylight), by default for Dor beach (חוף דור), Israel,
and **kite** windows from the "יש משהו?" email alerts in Gmail and from the wind forecast.

- A week-ahead estimate (Sundays, at a random time between 08:15 and 10:00 so it does not hit the forecast servers at the busy round hour), a daily re-check of today, and an evening re-check of tomorrow.
- Swim: waves up to 0.4 m and wind up to 10 kn. Daylight only. All configurable.
- Kite: every sync reads the "יש רוח" / "עוד לא – אולי" alerts from Gmail (read-only, last 4 days) and keeps
  matching events for today through +3 days. A "יש רוח" replaces that day's "אולי". Gmail problems only log a warning.
- Kite forecast: separate "🪁 קייט – תחזית" events (orange) for today through +10 days, when at least one of five
  Open-Meteo models (ECMWF, ICON, GFS, Météo-France, UKMO) forecasts 17 kn or more, from any direction, for an hour
  or more. Every run updates them. A forecast failure only logs a warning.
- Each scheduled sync records what the models said in `~/.sea-calendar/forecasts.sqlite` (built-in SQLite, about
  20–30 MB a year, pruned after 2 years), so the kite rule can be tuned later. No database server and no paid service.
- Tuning: `scripts/tune_kite.py` checks the kite rule against the user's reports (`data/kite_days.csv`), measured
  wind at the IMS stations Hadera Port and Zikhron Ya'akov (needs a free IMS API key in
  `~/.sea-calendar/ims_token.txt`, next to the Google sign-in) and what the models said 1–3 days before, and ranks
  better settings. It runs on the server, where the key is, and only reads. Getting the key:
  `references/ims-setup.md`. Measured wind data: Israel Meteorological Service (IMS); IMS is not responsible for it
  and is not a party to its use here.
- It also runs by itself every evening at 21:10 (`sea_calendar.py tune`): it checks that day's kite forecast against
  the measured wind and looks for a better rule. It only suggests: a few lines in `~/.sea-calendar/logs/tune.log`, all
  the details in `~/.sea-calendar/kite_tuning.txt`. It needs `git`. `schedule.tune: null` turns it off.
- Wind and waves from Open-Meteo (a failed request is retried after 30 s, 2 min and 5 min); optional Windguru WRF-9 as a second wind source (experimental, off by default).
- Events are tentative, show as free, have no reminders, and live in their own calendar ("תחזית ים").
- Each scheduled sync writes `status.json` next to the script (`lastRun`, `ok`, `nextSwimWindow`, `eventsThisWeek`,
  `nextKiteWindow`, `kiteEventsThisWeek`) for a dashboard. Runs skipped by `--only-hour`/`--only-weekday` and `--dry-run` do not write it.
- Python 3.9+, standard library only. Runs on macOS (launchd) or Linux (cron).

## Quick start

```
python3 scripts/sea_calendar.py init        # creates ~/.sea-calendar/
# one-time Google access: see references/google-setup.md
python3 ~/.sea-calendar/sea_calendar.py auth
python3 ~/.sea-calendar/sea_calendar.py check --hourly
python3 ~/.sea-calendar/sea_calendar.py sync --mode week --dry-run
python3 ~/.sea-calendar/sea_calendar.py install-schedule
```

Upgrading from a version without kite alerts: enable the Gmail API in your Cloud project and run `auth` again
(see `references/google-setup.md`).

Settings live in `~/.sea-calendar/config.json`; only keys that differ from the defaults are needed.
Running on a Linux server instead of a laptop: see `SKILL.md`.

`SKILL.md` and `references/` also work as a Claude skill (folder name `sea-conditions-calendar`).

## Security

You create your own Google OAuth client. Never commit `client_secret.json`, `token.json`, `ims_token.txt` or
`config.json` (the `.gitignore` already excludes them).

## Tests

```
python3 -m unittest discover -s tests
```

Forecasts are not safety advice: check real conditions before going on the water.
