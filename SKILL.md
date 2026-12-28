---
name: sea-conditions-calendar
description: Puts swimming windows into the user's Google Calendar based on sea forecasts (wind, waves, daylight) for Dor beach (חוף דור), plus kite windows from the "יש משהו?" email alerts (יש רוח / עוד לא – אולי) read from Gmail and from a multi-model wind forecast, and keeps them up to date - a week ahead, re-checked every morning for today and every evening for tomorrow. Use this skill whenever the user mentions the sea-conditions calendar, swim forecast events, kite alert events, "יש משהו?" alerts, "מצב ים", "יומן ים", "תחזית ים ליומן", sea-calendar, changing the swim or kite-forecast thresholds (wind knots, wave height, hours, wind direction), adding another beach, fixing or re-authorizing the Google Calendar sync, the launchd schedule, or the Windguru WRF-9 comparison, even if they do not say "skill".
---

# Sea conditions calendar

A small Python tool (`scripts/sea_calendar.py`, standard library only) that runs **on the user's Mac** (or their Linux server), reads the forecast, decides when the sea suits swimming, and writes tentative events to a dedicated Google Calendar. It also reads the user's kite alert emails from Gmail and puts those windows in the same calendar.

The user writes Hebrew. Reply in Hebrew and keep jargon light (say "הגדרות" rather than "config JSON" unless they use the term first).

## Why it runs on the user's computer, not here

This workspace cannot reach Open-Meteo: the shell is blocked by the network allowlist and WebFetch is refused by the site's robots rules. So nothing here can fetch a real forecast. The script therefore runs on the Mac, and Claude's job is to set it up, explain it, change its settings and debug it. Do not claim you saw live forecast numbers unless the user pasted output from `check`.

## What the tool decides

Defaults (all editable in `~/.sea-calendar/config.json`):

| | Rule |
|---|---|
| Swim | waves **at most** 0.4 m **and** wind **at most** 10 kn |
| Hours | sunrise to 30 minutes after sunset |
| Minimum window | 60 minutes |
| Place | Dor beach, wind point 32.614, 34.910; wave point 32.62, 34.88 (slightly offshore so the grid cell is sea) |

The tool's first kite estimate was dropped on 2026-12-04: a `kite` key left in an old `config.json` is ignored, and leftover estimate events (marker `kind: "kite"`) are neither updated nor deleted. Kite windows now come from two separate sources: email alerts and a multi-model forecast (next two sections).

**Sources.** Open-Meteo gives waves and wind. Windguru WRF-9 can be added as a second wind source (see `references/windguru.md`); it is off by default because Windguru has no documented public API and the endpoint is unverified. With two wind sources, a window where both pass is plain; a window where only one passes is kept but the title gets " (מקור אחד)" and the description says so. A source that has no data for an hour is not counted as disagreeing.

**What an event says** (user, 2026-12-19: location stays a plain name; the description is short). Every event's
location is a plain name: `חוף דור` for swim and forecast kite, the alert's spot (e.g. `קיסריה`) for alerts. The
description opens with one short line, direction in Hebrew (8 points), average wind, top gust:
`צפונית, 18 גאסט 25`. Swim adds the highest wave and the water temperature (Open-Meteo marine
`sea_surface_temperature`): `מערבית, 6 גאסט 9 · גל 0.4 מ׳ · מים 21°`. Then any links set in `links` (swim and forecast
kite; none by default, the user asked for no Windy link) and `נוצר ומתעדכן אוטומטית (sea-calendar).` A deleted event
still does not come back; the description no longer says so (user, 2026-12-20). Per-source and per-model numbers are only in `check`.

## Kite windows from email alerts

The user gets alerts from the "יש משהו?" app (goupwind.co.il) in Gmail. Every `sync` run (all three modes) reads the last 4 days of them, read-only, and keeps matching events in the same calendar.

- Two types: "יש רוח" (title `🪁 קייט – יש רוח`, green) and "עוד לא – אולי" (title `🪁 קייט – אולי`, yellow). Location is the spot (e.g. קיסריה); the description turns the email's wind line into the short summary, keeps the model range and confidence line as the app wrote it (e.g. `טווח בין המודלים 16.1–21.3 · ביטחון בינוני (73%)`), then the app's link. A wind line that does not read as expected is kept as is.
- The app alerts up to 72 hours ahead, so kite events cover today through +3 days.
- A "יש רוח" for a day removes that day's earlier "אולי" events for the same spot, even if the hours differ. A newer alert of the same type with overlapping hours replaces the older one. Other windows stay.
- **One kite source per day** (user, 2026-12-19: "don't put double events"): יש רוח > תחזית > אולי, for the whole day and any spot. A "יש רוח" hides that day's forecast event and any "אולי"; a forecast event hides that day's "אולי". When the higher one goes away, the lower one comes back at the next run. If Gmail or the forecast fails in a run, the kite events already in the calendar stand in for that source, so a failure doesn't bring back a double.
- New alerts show up at the next scheduled run (06:00, 20:00, Sunday 08:15–10:00). An alert at noon for the same afternoon appears only at 20:00: the user chose this over a separate hourly run.
- Emails are matched by the sender name "יש משהו?" and the subject format, not by address (it changed once). Forwarded copies are ignored. Gmail is never modified.
- A deleted kite event is not recreated from the same alert; a newer alert for that day can create a new one.
- Gmail problems never fail the run: the log says `warning: kite alerts skipped: ...` and the swim part runs as usual. `Gmail access missing` means the Gmail API is not enabled in the Cloud project or the sign-in predates Gmail access: enable it and run `auth` again (google-setup.md), then copy `token.json` to the server if it runs there.
- `check` also prints the alerts it read and the kite events that would result.

## Kite windows from the forecast

Added 2026-12-18 after 2026-12-17: kiteable wind at Dor from 11:30 until sunset, no app alert, nothing in the calendar. The old single-model check would have missed it too; GFS showed 14–17.5 kn from 10:00 the evening before.

- Separate from the alerts: title `🪁 קייט – תחזית`, orange, location = the beach, marker `kind: "kite_forecast"`. Only one kite source shows per day: יש רוח > תחזית > אולי (see the alerts section). `check` marks a forecast window a "יש רוח" hides. The history (`fired`) still records every window the rule chose, hidden or not.
- Rule: an hour counts when at least `min_models` (1) of the models forecast `min_wind_kn` (17) or more, from any direction. Both are the user's choice (2026-12-19: "for all directions, at least 17 kt forecast"; east wind is good too). `direction_filter` can limit the direction if that ever changes. Hours join into daylight windows of at least 60 minutes, like swim. At 17 kn, 12-17 still fires the evening before (GFS, 12:00 and 15:00–17:00), not 2 days before. The user accepts up to about 33% false alarms.
- Every run (all three modes) covers today through +10 days, in one Open-Meteo request of its own. Models reach different distances (about: ECMWF 14 days, GFS 15, ICON 7, UKMO 6, Météo-France 4), so days 8–10 rest on ECMWF and GFS. On a day with fewer models than `min_models`, all models that have data must agree.
- The description: the short summary from the models that fired (average of their averages, top gust, mean direction), then `טווח בין המודלים 13–18 · 2 מתוך 5 מודלים` (the averages of all models with data).
- A failure only logs `warning: kite forecast skipped: ...`. A failed swim forecast no longer skips the kite steps: they run, then the run fails as before.
- `status.json` is unchanged: its kite fields count only the app's alert events.
- History: every scheduled sync (not `--dry-run`) writes `~/.sea-calendar/forecasts.sqlite`: `forecast` (each model's daylight hours, with lead days), `fired` (the windows each run chose) and `kite_day` (the app's alert days). Rows older than `history_days` (730) are deleted. Days the user reports as kiteable are in the repo, `data/kite_days.csv`; to tune the rule later, compare the two. Python's built-in `sqlite3`: nothing to install, no cloud service, so it stays within Oracle Always Free. A database error only logs `warning: forecast history skipped: ...`.
- `check` prints the forecast kite windows; `check --hourly` also prints each model's wind per hour.

## When the user reports a kite day (tuning the forecast rule)

The user reports only two kinds of day (2026-12-20): a good kite day with **no** forecast event (`miss`), and a bad day that **had** a forecast event (`false`). Everything else (forecasts that came true, calm days) you judge yourself from the measured wind. A full tuning (every day from the first report, all lead times 0–3, the whole settings grid) runs by itself every evening (user, 2026-12-28, replacing "only when I report a day"), and by hand when the user reports a day.

**The evening run** (`sea_calendar.py tune`, 21:10, after dark all year; `schedule.tune`, `null` turns it off):
- It compares the rule the calendar uses (config.json included) with the measured wind, today included, so a false alarm or a miss is noticed without a report. The day's result is `hit` / `miss` / `false` / `calm` / `unknown`, judged against the forecast of the evening before. A report in `data/kite_days.csv` on `main` still wins.
- It writes a few lines to `~/.sea-calendar/logs/tune.log` and the full output to `~/.sea-calendar/kite_tuning.txt` (last run only). To see it, ask the user for `cat ~/.sea-calendar/kite_tuning.txt`.
- It **only suggests**: a rule that catches at least as many kite days with no more false alarms and is better in one of them, from 5 known days on. Changing the rule is still step 6 below. It doesn't touch the calendar, Gmail, the settings, `status.json` or `data/kite_days.csv`.
- Only `sea_calendar.py` is installed, so it keeps its own clone of `main` in `~/.sea-calendar/tune-repo`, updated before each run.

When the user reports a day:

1. Add a line to `data/kite_days.csv`: `date,outcome,start,end,note`. `outcome` is `hit` (a forecast event, and there was kite wind), `miss` (kite wind, no forecast event) or `false` (a forecast event, no kite wind). `start`/`end` (HH:MM) are optional. The user's activity is not private: this file is public on purpose.
2. The tool runs **on the server**, because the IMS key lives there, in the app's folder next to the Google sign-in: `~/.sea-calendar/ims_token.txt` (one line, mode 600, never committed; only the user puts it there). Push the report line on a branch, then give the user this command with that branch name, and ask them to paste the output (if the session is linked to the server, run it yourself):

   ```
   cd ~ && { [ -d sea-calendar-tune ] || git clone -q https://github.com/adishochat/sea-calendar.git sea-calendar-tune; } && git -C sea-calendar-tune fetch -q origin <branch> && git -C sea-calendar-tune checkout -q FETCH_HEAD && python3 sea-calendar-tune/scripts/tune_kite.py
   ``` It only reads: no calendar, no Gmail, no settings.
   - Without the key it says so and uses only the reports. Never ask for the key in chat.
   - Open-Meteo's Previous Runs API can refuse requests ("Daily API request limit exceeded"), mostly from shared cloud addresses. The tool caches what it got; run it again later. A lead marked INCOMPLETE is not counted and not ranked: never present it as a result.
3. How it decides what really happened: the user's report wins. Otherwise the measured wind at the IMS stations Hadera Port and Zikhron Ya'akov (the user says they have about the same wind as Dor): a kite day when either measured at least `--obs-min-kn` (18, the user's choice: "18 kt actual wind"), any direction, for an unbroken daylight hour. A calm day counts only when Hadera Port has readings for at least 80% of the daylight (Zikhron Ya'akov alone reads too low to tell). A day with neither is **unknown and not counted**: never assume an unreported day was a false alarm (user, 2026-12-18). Caesarea has no IMS station. First real run (2026-12-20), 12-17 11:30–16:36: Hadera Port averaged 18.3 kn (gusts to 32.7) and matched the user's report; Zikhron Ya'akov averaged only 7.2 kn (inland and higher), so in practice Hadera decides. At the 18 kn bar Hadera's unbroken spell was 15:00–17:10, shorter than the user's 11:30–sunset: measured wind can confirm less than the user had. The tool prints every day with each station's reading count, so a day with no readings stands out. (Measured wind: Israel Meteorological Service (IMS); IMS is not responsible for the data or its use and is not a party to this publication.)
   - IMS rules the tool follows (references/ims-setup.md): one request per station per day (`/data/daily/YYYY/MM/DD`); readings count only if `valid` and `status: 1`; IMS times are always Israel standard time, also in summer; and IMS terms §3 require crediting IMS wherever its numbers are shown: the tool prints the credit line, keep it when you quote readings in a PR, a doc or a reply.
4. The measured-wind bar (18 kn) and the forecast bar (17 kn) are the user's. For each `hit`/`miss` the tool prints what the stations read during the reported hours: if the stations read clearly less than 18 on days the user called kiteable (they are on land, not at the beach), tell the user and let them decide; don't change either bar on your own.
5. It scores the current rule and the top 5 settings (12–22 kn, 1–3 models; any direction, or limited to 180–360° or 200–340° for comparison), for 0 (same day) to 3 days ahead, ranked for `--lead` (1 = the evening before). The limit is 33% false alarms among measured days.
6. If an option is clearly better, propose it to the user with the numbers. With their OK, change the defaults under `kite_forecast` in `DEFAULT_CONFIG` (`scripts/sea_calendar.py`) on a branch, open a PR, and merge only when they say so. The server picks it up on deploy; nothing to edit there. With fewer than about 5 known days, say the fit is thin.

## Runs and what they do to the calendar

| Mode | When (default) | Dates |
|---|---|---|
| `week` | Sundays, random time 08:15–10:00 | today through +6 days |
| `today` | every day 06:00 | today only |
| `tomorrow` | every day 20:00 | tomorrow only |

(A fourth run, `tune`, every day 21:10, only checks the kite forecast against the measured wind; it never touches the calendar.)

Each run makes the managed events for its dates match the forecast: adds new windows, moves or retitles changed ones, deletes windows that disappeared.

Design choices worth knowing, because users will ask about them:

- The weekly run starts at a **random time** each Sunday: the schedule still fires at 08:00, and the script then waits a random 15–120 minutes (`schedule.week.random_delay_minutes`), so it starts between 08:15 and 10:00. The user asked for this because Open-Meteo kept failing at exactly 08:00. The wait is read from the settings at run time, so the existing cron line keeps working and the VM's automatic update from `main` is enough: no `install-schedule` needed. Only scheduled runs wait (cron's `--only-hour`, launchd's `--scheduled`); manual runs and `--dry-run` start at once.

- Events are **tentative and show as free**, so a forecast never blocks real plans. Titles say where an event comes from (user, 2026-12-20): "תחזית" is our own reading of the forecast (`🏊 שחייה – תחזית`, `🪁 קייט – תחזית`); "יש רוח" and "אולי" are the app's alerts. Swim was called "הערכה" until 2026-12-20; existing events are renamed in place at the next run.
- They live in their own calendar ("תחזית ים", created on first run) and carry a hidden marker. The tool never touches events without the marker.
- If the user **deletes** an event, it is remembered and not recreated for that day.
- Windows that already ended are left alone. Forecast changes that only alter the description update silently; added, moved or removed windows trigger a macOS notification.
- Every sync that actually runs (not `--dry-run`, not an hourly cron call skipped by `--only-hour`/`--only-weekday`) writes `status.json` next to the script: `lastRun` (local time with offset), `ok`, `nextSwimWindow` (`{start, end}` or null) `eventsThisWeek` (swim events in the calendar from today through +6 days), `nextKiteWindow` (`{start, end, level}` of the next kite event in the calendar that has not ended, `level` `yes` or `maybe`; null if none) and `kiteEventsThisWeek` (kite events in the calendar from today through +6 days). The kite fields are read from the calendar, so a kite event the user deleted is not counted, and they never include the spot or the alert text. A failed run writes `ok: false` and still exits with an error. A dashboard reads it to spot failed or missed runs.

## First-time setup (walk the user through it, one step at a time)

1. Get `scripts/sea_calendar.py` onto the Mac, then `python3 sea_calendar.py init`. This creates `~/.sea-calendar/` with the settings file and a stable copy of the script, which is what the schedule uses.
2. Google access, once: follow `references/google-setup.md` (about 10 minutes). The one step people miss is publishing the OAuth app; otherwise sign-in expires every 7 days.
3. `python3 ~/.sea-calendar/sea_calendar.py auth`
4. `python3 ~/.sea-calendar/sea_calendar.py check --hourly` and read the output with the user. This is the first time real data is seen, so confirm the numbers look plausible for Dor (wave height especially, since the marine grid is coarse).
5. `sync --mode week --dry-run`, then without `--dry-run`.
6. `install-schedule` for the three automatic runs. launchd runs a job missed while the Mac slept as soon as it wakes. The Mac must be on (or wake) around those times.

If the session is linked to the user's computer and file tools for it are available, use them to read or edit `~/.sea-calendar/config.json` directly. Otherwise give the exact lines to change.

## Running on a Linux server instead of the Mac

The same script runs on any Linux box with Python 3.9+ and cron (tested logic only; the user's server is an Oracle Cloud Always Free VM, Ubuntu 24.04 arm64, user `ubuntu`). Why a server: the Mac must be awake at run time, a server does not.

1. Copy the current `sea_calendar.py`, `config.json`, `client_secret.json` and `token.json` from the Mac's `~/.sea-calendar/` to the same folder on the server with `scp`. Do the Google sign-in (`auth`) on the Mac, because it needs a browser; the refresh token works from any machine. Do not copy `state.json`.
   After any later `auth` on the Mac (for example to add Gmail access), copy the new `token.json` again.
2. On the server: `python3 ~/.sea-calendar/sea_calendar.py check` to confirm it can reach Open-Meteo, then `install-schedule`. On Linux this writes a managed block into the user's crontab.
3. The cron lines fire **hourly** and the script itself only acts at the configured local hour (`--only-hour`, `--only-weekday`). That is deliberate: it makes the server's timezone, cron's `CRON_TZ` support and Israel's clock change irrelevant.
4. If `crontab` is missing: `sudo apt install cron` (Ubuntu; on RHEL-family systems: `sudo dnf install -y cronie && sudo systemctl enable --now crond`).
5. Remove the Mac schedule (`uninstall-schedule` there) so two machines do not both write to the calendar.
6. `token.json` and `client_secret.json` give calendar access: keep them mode 600 and never put them in a repository.

Oracle may reclaim Always Free VMs that stay almost idle, so if updates stop, check that the instance still exists before debugging the script.

## Changing settings

Edit `~/.sea-calendar/config.json`; only keys that differ from the defaults need to be there. Common requests:

- thresholds: `swim.max_wave_m`, `swim.max_wind_kn`
- hours: `daylight.start_offset_min`, `daylight.end_offset_min`; shortest window: `min_window_minutes`
- another beach: `location` (lat/lon for wind, `wave_lat`/`wave_lon` slightly offshore). Several beaches need a second config and a second calendar name; the tool handles one location per config
- run times: `schedule`, then `install-schedule` again
- links in the events: `links`, a list of `{"label": ..., "url": ...}`; `{lat}` and `{lon}` in the URL are filled from `location`. `[]` (the default) shows none
- hide partial-agreement windows: `include_partial: false`
- kite alerts: `kite_alerts.enabled` (false turns them off), `lookback_days` (4), `horizon_days` (3), `sender_name`, `query` (Gmail search, without `newer_than`)
- kite forecast: `kite_forecast.enabled`, `min_wind_kn` (17), `min_models` (1), `direction_filter` (`null` = any direction, the default; e.g. `{"from_deg": 180, "to_deg": 360}` for south through west to north), `models`, `horizon_days` (10), `history` (true), `history_days` (730)

After a change, `check` shows the effect without touching the calendar.

## Troubleshooting

- `Google sign-in expired`: run `auth` again. If it repeats weekly, the OAuth app is still in "Testing"; publish it (google-setup.md).
- Open-Meteo failures: a network error, timeout, HTTP 429 or 5xx is retried after 30 s, 2 min and 5 min (`sources.open_meteo.retry_delays_s`; `[]` turns it off), each request on its own. Each retry logs a line `Open-Meteo ... failed (...); retry n/3`. Only if all four tries fail does the run fail. Other `HTTP 4xx` errors are not retried: usually a typo in coordinates.
- `Windguru skipped: ...` appears as a warning and the run continues with Open-Meteo only. That is by design.
- Events duplicated or missing after manual edits: the log is `~/.sea-calendar/logs/<mode>.log`, and `sync --mode week --dry-run` prints what it would change.
- `CERTIFICATE_VERIFY_FAILED`: a python.org Python on macOS has no CA certificates. The script already adds the macOS bundle (`/etc/ssl/cert.pem`) itself, so this means an old copy of the script is installed in `~/.sea-calendar/`: rerun `init` from the current file to refresh it. If it still fails, run the "Install Certificates.command" in the Python folder under Applications. Never turn verification off.

## Files

- `scripts/sea_calendar.py`: the whole tool (`init`, `auth`, `check`, `sync`, `install-schedule`, `uninstall-schedule`)
- `references/google-setup.md`: one-time Google Calendar and Gmail access (Hebrew)
- `references/windguru.md`: enabling the optional WRF-9 source
- `data/kite_days.csv`: the user's reports (hit / miss / false) for tuning the kite forecast
- `scripts/tune_kite.py`: checks the kite rule against reports, IMS measured wind and past forecasts (run on the server; read-only)
- `~/.sea-calendar/ims_token.txt` (server only, never committed): the IMS API key, next to `token.json`
- `references/ims-setup.md`: requesting and saving the IMS key, what the IMS docs say, the credit line
- `~/.sea-calendar/forecasts.sqlite` (server only, never committed): forecast history
