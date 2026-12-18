# Kite forecast events Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add "🪁 קייט – תחזית" calendar events from several Open-Meteo models (any one model ≥ 14 kn, today
through +10 days), record forecast history in SQLite, and stop a failed swim forecast from skipping the kite steps.

**Architecture:** All code stays in `scripts/sea_calendar.py` (the deploy copies only that file). A separate
Open-Meteo request fetches the models; windows are built like swim windows and synced by the existing
`sync_calendar`, generalized with a `kinds` argument. History is a stdlib `sqlite3` file next to `state.json`.

**Tech Stack:** Python 3.9+ standard library only; `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-18-kite-forecast-design.md`

## Global Constraints

- Standard library only. Tests run without network: every test that reaches `run_sync` / `cmd_sync` stubs
  `fetch_kite_forecast` and points `HISTORY_PATH` at a temp dir.
- Defaults: `kite_forecast = {"enabled": True, "models": ["ecmwf_ifs025", "icon_seamless", "gfs_seamless",
  "meteofrance_seamless", "ukmo_seamless"], "min_wind_kn": 14, "min_models": 1, "horizon_days": 10,
  "history": True, "history_days": 730}`; `titles.kite_forecast = "🪁 קייט – תחזית"`; `COLORS["kite_forecast"] = "6"`.
- Event marker `kind: "kite_forecast"`. Never touch `kind: "kite"` or `kind: "kite_alert"` events from this code.
- `status.json` fields and their meaning unchanged (kite fields keep counting `kite_alert` only).
- Kite forecast, Gmail and history failures are warnings (`log("warning: ...")`), never a failed run.

## Review Focus

- A model missing from the response (unknown name, or no data that far ahead): other models still decide that day.
- Far days with fewer models than `min_models`: the bar becomes the models that have data, not "never".
- The swim fetch fails: kite alert and kite forecast steps still run, state is saved, run still raises (ok: false).
- An app "יש רוח" event and a forecast event the same day and hours: both stay.
- The user deletes a forecast event: not recreated for that day (dismissed signature `date|kite_forecast`).

---

### Task 1: Fetch and evaluate the models

**Files:**
- Modify: `scripts/sea_calendar.py`
- Test: `tests/test_kite_forecast.py` (new)

**Interfaces:**
- Produces: `fetch_kite_forecast(cfg, tz) -> {"models": {model: {datetime: {"kn", "gust", "dir"}}}, "sun": {date: (sunrise, sunset)}}`
- Produces: `parse_kite_forecast(raw: dict, models: list, tz) -> same dict` (pure, tested)
- Produces: `kite_forecast_windows(cfg, kf, dates, today) -> list[window]`, window keys: `kind="kite_forecast"`,
  `date`, `start`, `end`, `hours`, `level="single"`, `lead_days`, `models_hit` (sorted list), `models_avail` (int),
  `stats` ({model: {"avg", "max", "gust", "dir"}} over the window hours, models with data only)

- [ ] **Step 1: Failing tests** in `tests/test_kite_forecast.py`:
  - `test_parse_suffixed_keys`: raw with `wind_speed_10m_gfs_seamless` etc. → `kf["models"]["gfs_seamless"][at(12)]["kn"] == 16.0`; a model whose values are all `None` is absent; sunrise/sunset read from the first `sunrise_<model>` key present.
  - `test_dec17_gfs_day_before_fires_10_to_dark`: GFS values from the spec table (1 day before: 10h 14.0, 11h 15.6, 12h 17.2, 13h 16.0, 14h 15.9, 15h 17.5, 16h 17.0, 17h 16.6), ICON ≤ 12.6, sunrise 06:35, sunset 16:36 → one window `10:00–17:06`, `models_hit == ["gfs_seamless"]`.
  - `test_below_bar_no_window`: all models 13.9 → `[]`.
  - `test_min_models_two_needs_two`: `min_models=2`, one model at 20 → `[]`; two at 15 → one window.
  - `test_far_day_bar_is_models_with_data`: `min_models=2`, only one model has data that day, at 15 → one window, `models_avail == 1`.
  - `test_short_spell_dropped`: one hour at 15 → `[]` (min 60 min).
- [ ] **Step 2:** `python3 -m unittest tests.test_kite_forecast -v` → FAIL (attributes missing).
- [ ] **Step 3:** Implement defaults (Global Constraints), `parse_kite_forecast`, `fetch_kite_forecast` (URL: `https://api.open-meteo.com/v1/forecast` with `hourly=wind_speed_10m,wind_gusts_10m,wind_direction_10m`, `daily=sunrise,sunset`, `models=<comma list>`, `wind_speed_unit=kn`, `timezone`, `forecast_days=horizon_days+1`, wind point lat/lon; through `with_retries`). Unsuffixed keys are accepted when one model is asked for. `kite_forecast_windows` walks daylight hours exactly like `day_windows` (sunrise + `start_offset_min` .. sunset + `end_offset_min`, `min_window_minutes`).
- [ ] **Step 4:** Tests pass; full suite passes.
- [ ] **Step 5:** Commit `feat: kite windows from several forecast models`.

### Task 2: Calendar events and run wiring (with the failed-fetch fix)

**Files:**
- Modify: `scripts/sea_calendar.py`
- Modify: `tests/test_sea_calendar.py` (StatusFile setUp stubs `fetch_kite_forecast`, `HISTORY_PATH`)
- Test: `tests/test_kite_forecast.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `sync_calendar(..., dry_run=False, kinds=KIND_ORDER)`; `kite_forecast_body(cfg, w) -> event dict`
  (`event_body` delegates for `kind == "kite_forecast"`); `kite_forecast_step(cfg, cal, cal_id, state, now, dry_run) -> (changes, kf, windows)`;
  `kite_step(...)` now returns `(changes, alerts)`.

- [ ] **Step 1: Failing tests:**
  - `test_body_separate_from_alerts`: title `🪁 קייט – תחזית`, colorId `6`, location = `cfg["location"]["name"]`, marker kind `kite_forecast`, transparent, tentative, no reminders; description contains `GFS`, `ימים מראש` (or `היום` for lead 0) and the auto note.
  - `test_sync_keeps_alert_event_same_hours`: FakeCal holds a `kite_alert` event 10–17; syncing a forecast window for the same hours adds one event and leaves the alert event untouched; a second sync makes no changes.
  - `test_deleted_forecast_event_not_recreated`.
  - `test_swim_fetch_failure_still_runs_kite_steps` (in `StatusFile`): `fetch_all` raises, `fetch_kite_forecast` returns a day with a window → a `kite_forecast` event exists, `fetch_alerts` was called, `cmd_sync` raises, status `ok` is false.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement: `kinds` argument; body; `describe_change` label `קייט (תחזית)` for `kite_forecast`; `kite_forecast_step` (dates today..+`horizon_days`, fetch + windows + `sync_calendar(kinds=("kite_forecast",))`, any exception → `log("warning: kite forecast skipped: ...")`, returns `([], None, [])`); `run_sync` catches the swim `fetch_all` error, skips the swim sync, runs both kite steps, saves state, then raises `RuntimeError(f"forecast failed: {e}")`.
- [ ] **Step 4:** Full suite passes.
- [ ] **Step 5:** Commit `feat: kite forecast events in the calendar; kite steps survive a failed swim forecast`.

### Task 3: Forecast history and `check`

**Files:**
- Modify: `scripts/sea_calendar.py`
- Test: `tests/test_kite_forecast.py`

**Interfaces:**
- Consumes: Task 2's `kf`, `windows`, `alerts`.
- Produces: `HISTORY_PATH = os.path.join(HOME, "forecasts.sqlite")`; `history_open(path) -> sqlite3.Connection`;
  `record_history(conn, cfg, now, kf, windows, alerts) -> None` (one transaction; prunes `forecast` and `fired`
  rows with `run_at` older than `history_days`); `history_step(cfg, now, kf, windows, alerts)` (opens `HISTORY_PATH`,
  calls `record_history`, closes; any exception → `log("warning: forecast history skipped: ...")`; skipped when
  `history` is false or on dry runs).
- Tables: `forecast(run_at, model, valid_at, lead_days, wind_kn, gust_kn, dir_deg, PRIMARY KEY(run_at, model, valid_at))`,
  daylight hours only; `fired(run_at, date, start, end, models)`; `kite_day(date, source, level, spot, PRIMARY KEY(date, source, level, spot))`, `INSERT OR IGNORE`.

- [ ] **Step 1: Failing tests** (`:memory:` connection):
  - `test_records_daylight_rows_and_fired`: 2 models × 1 day with 24 hours → only hours from sunrise to sunset + 30 min stored, `lead_days` right; one `fired` row with `models == "gfs_seamless"`.
  - `test_alert_days_recorded_once`: the same alert recorded twice → one `kite_day` row (`source='app'`, `level='yes'`).
  - `test_prunes_old_runs`: a row with `run_at` 731 days before now is deleted, one 10 days old is kept.
  - `test_history_failure_is_warning`: `HISTORY_PATH` in a missing directory → no exception.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; call `history_step` from `run_sync` after the kite steps when not `dry_run`. `check` prints the forecast kite windows per day (`קייט (תחזית)  HH:MM-HH:MM  <models>`) and, with `--hourly`, per-model wind per hour.
- [ ] **Step 4:** Full suite passes; `python3 scripts/sea_calendar.py --help` still works.
- [ ] **Step 5:** Commit `feat: record forecast history in a local SQLite file`.

### Task 4: Docs

- [ ] Update `README.md`, `SKILL.md` (what the tool decides, kite section, settings, files): the forecast event, its
  rule and settings, `forecasts.sqlite`, and that it's free (no new service). Commit `docs: kite forecast events`.
