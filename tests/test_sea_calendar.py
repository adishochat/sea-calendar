import argparse
import datetime as dt
import itertools
import os
import subprocess
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import sea_calendar as sc  # noqa: E402

TZ = ZoneInfo("Asia/Jerusalem")
DAY = dt.date(2026, 10, 15)


def at(h, m=0, day=DAY):
    return dt.datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def make_data(wind_by_hour, wave_by_hour=None, extra_sources=None, day=DAY):
    """wind_by_hour / wave_by_hour: {hour_int: value}; sunrise 06:20, sunset 17:40."""
    d = {"wind": {"open_meteo": {at(h, day=day): {"kn": v, "dir": 270, "gust": v + 3}
                                for h, v in wind_by_hour.items()}},
         "waves": {at(h, day=day): {"m": v, "period": 6, "dir": 270}
                   for h, v in (wave_by_hour or {}).items()},
         "sun": {day: (at(6, 20, day), at(17, 40, day))}, "warnings": []}
    for name, vals in (extra_sources or {}).items():
        d["wind"][name] = {at(h, day=day): {"kn": v, "dir": 270, "gust": None} for h, v in vals.items()}
    return d


def cfg(**over):
    return sc.deep_merge(sc.DEFAULT_CONFIG, over)


CALM = {h: 0.2 for h in range(0, 24)}   # small waves all day


class Windows(unittest.TestCase):
    def test_swim_window_basic(self):
        data = make_data({h: 15 for h in range(6, 19)} | {h: 8 for h in (10, 11, 12, 13)}, CALM)
        w = sc.evaluate(cfg(), data, [DAY])
        self.assertEqual([(x["kind"], x["start"], x["end"]) for x in w], [("swim", at(10), at(14))])

    def test_windy_calm_sea_gives_no_kite(self):
        data = make_data({h: 25 for h in range(6, 19)} | {h: 5 for h in (7, 8)}, CALM)
        w = sc.evaluate(cfg(kite={"min_wind_kn": 16}), data, [DAY])   # old kite config key is ignored
        self.assertEqual([(x["kind"], x["start"], x["end"]) for x in w], [("swim", at(7), at(9))])

    def test_window_clipped_to_daylight(self):
        s = sc.evaluate(cfg(), make_data({h: 5 for h in range(0, 24)}, CALM), [DAY])[0]
        self.assertEqual(s["start"], at(6, 20))   # sunrise
        self.assertEqual(s["end"], at(18, 10))    # sunset 17:40 + 30 min

    def test_swim_needs_both_calm_wind_and_small_waves(self):
        wind = {h: 8 for h in range(6, 19)}
        ok = make_data(wind, {h: 0.4 for h in range(6, 19)})
        self.assertEqual([x["kind"] for x in sc.evaluate(cfg(), ok, [DAY])], ["swim"])
        bad_wave = make_data(wind, {h: 0.5 for h in range(6, 19)})
        self.assertEqual(sc.evaluate(cfg(), bad_wave, [DAY]), [])
        bad_wind = make_data({h: 11 for h in range(6, 19)}, {h: 0.2 for h in range(6, 19)})
        self.assertEqual(sc.evaluate(cfg(), bad_wind, [DAY]), [])

    def test_swim_without_wave_data_is_not_assumed_ok(self):
        self.assertEqual(sc.evaluate(cfg(), make_data({h: 5 for h in range(6, 19)}), [DAY]), [])

    def test_min_duration_filters_short_windows(self):
        one_hour = make_data({h: 20 for h in range(6, 19)} | {10: 5}, CALM)
        self.assertEqual(len(sc.evaluate(cfg(), one_hour, [DAY])), 1)                        # 60 min meets 60 min
        self.assertEqual(len(sc.evaluate(cfg(min_window_minutes=90), one_hour, [DAY])), 0)   # not 90

    def test_two_separate_windows_in_one_day(self):
        wind = {h: 20 for h in range(6, 19)} | {h: 5 for h in (8, 9, 14, 15, 16)}
        w = sc.evaluate(cfg(), make_data(wind, CALM), [DAY])
        self.assertEqual([(x["start"].hour, x["end"].hour) for x in w], [(8, 10), (14, 17)])


class SourceAgreement(unittest.TestCase):
    def test_agree_partial_single(self):
        wind = {h: 5 for h in range(6, 19)}
        both = make_data(wind, CALM, extra_sources={"windguru": wind})
        self.assertEqual(sc.evaluate(cfg(), both, [DAY])[0]["level"], "agree")
        split = make_data(wind, CALM, extra_sources={"windguru": {h: 20 for h in range(6, 19)}})
        w = sc.evaluate(cfg(), split, [DAY])[0]
        self.assertEqual(w["level"], "partial")
        self.assertTrue(sc.event_title(cfg(), w).endswith("(מקור אחד)"))
        self.assertEqual(sc.evaluate(cfg(include_partial=False), split, [DAY]), [])
        self.assertEqual(sc.evaluate(cfg(), make_data(wind, CALM), [DAY])[0]["level"], "single")

    def test_missing_hours_in_second_source_are_not_a_disagreement(self):
        wind = {h: 5 for h in range(6, 19)}
        data = make_data(wind, CALM, extra_sources={"windguru": {h: 5 for h in range(6, 12)}})
        w = sc.evaluate(cfg(), data, [DAY])[0]
        # hours covered by one source only make the window "single", never "partial":
        # missing data is not a disagreement, so no "(מקור אחד)" suffix in the title
        self.assertEqual(w["level"], "single")
        self.assertNotIn("(מקור אחד)", sc.event_title(cfg(), w))


class FakeCal:
    def __init__(self):
        self.events, self.ids = {}, itertools.count(1)
        self.calls = []

    def ensure_calendar(self, cfg, state):
        return "cal"

    def list_managed(self, cal_id, tmin, tmax):
        return [dict(e) for e in self.events.values()
                if sc.ev_time(e, "start") >= tmin and sc.ev_time(e, "start") < tmax]

    def insert(self, cal_id, body):
        e = dict(body, id=f"e{next(self.ids)}")
        self.events[e["id"]] = e
        self.calls.append("insert")
        return e

    def patch(self, cal_id, eid, body):
        self.events[eid].update(body)
        self.calls.append("patch")

    def delete(self, cal_id, eid):
        del self.events[eid]
        self.calls.append("delete")


NOW = at(5, day=dt.date(2026, 10, 14))


def new_state():
    return {"calendar_id": None, "created": {}, "dismissed": []}


class Sync(unittest.TestCase):
    def run_sync(self, cal, state, data, **kw):
        c = cfg()
        w = sc.evaluate(c, data, [DAY])
        return sc.sync_calendar(cal, "cal", c, state, w, [DAY], kw.get("now", NOW), kw.get("dry", False))

    def test_idempotent(self):
        cal, st = FakeCal(), new_state()
        data = make_data({h: 5 for h in range(6, 19)}, CALM)
        self.assertEqual([c["type"] for c in self.run_sync(cal, st, data)], ["added"])
        self.assertEqual(self.run_sync(cal, st, data), [])
        self.assertEqual(cal.calls, ["insert"])

    def test_forecast_change_moves_then_removes(self):
        cal, st = FakeCal(), new_state()
        self.run_sync(cal, st, make_data({h: 5 for h in range(9, 15)} | {h: 20 for h in (6, 7, 8, 15, 16, 17, 18)}, CALM))
        ch = self.run_sync(cal, st, make_data({h: 5 for h in range(10, 15)} | {h: 20 for h in (6, 7, 8, 9, 15, 16, 17, 18)}, CALM))
        self.assertEqual([c["type"] for c in ch], ["moved"])
        self.assertEqual(sc.ev_time(next(iter(cal.events.values())), "start"), at(10))
        ch = self.run_sync(cal, st, make_data({h: 20 for h in range(6, 19)}, CALM))
        self.assertEqual([c["type"] for c in ch], ["removed"])
        self.assertEqual(cal.events, {})

    def test_user_deleted_event_is_not_recreated(self):
        cal, st = FakeCal(), new_state()
        data = make_data({h: 5 for h in range(6, 19)}, CALM)
        self.run_sync(cal, st, data)
        cal.events.clear()                       # user deletes it in Google Calendar
        self.assertEqual(self.run_sync(cal, st, data), [])
        self.assertEqual(cal.events, {})
        self.assertIn(f"{DAY.isoformat()}|swim", st["dismissed"])

    def test_foreign_events_untouched_and_dry_run_writes_nothing(self):
        cal, st = FakeCal(), new_state()
        cal.events["mine"] = {"id": "mine", "summary": "dentist",
                              "start": {"dateTime": at(10).isoformat()}, "end": {"dateTime": at(11).isoformat()}}
        # list_managed is filtered server-side by the seaCal marker; emulate that
        cal.list_managed = lambda *a, **k: []
        ch = self.run_sync(cal, st, make_data({h: 5 for h in range(6, 19)}, CALM), dry=True)
        self.assertEqual([c["type"] for c in ch], ["added"])
        self.assertEqual(list(cal.events), ["mine"])

    def test_past_windows_are_not_added_or_deleted(self):
        cal, st = FakeCal(), new_state()
        late = at(19)   # after sunset window ended
        self.assertEqual(self.run_sync(cal, st, make_data({h: 5 for h in range(6, 19)}, CALM), now=late), [])
        self.run_sync(cal, st, make_data({h: 5 for h in range(6, 19)}, CALM))
        self.assertEqual(self.run_sync(cal, st, make_data({h: 20 for h in range(6, 19)}, CALM), now=late), [])
        self.assertEqual(len(cal.events), 1)


    def test_existing_kite_events_are_left_alone(self):
        cal, st = FakeCal(), new_state()
        kite = {"id": "k1", "summary": "🪁 קייט – הערכה",
                "start": {"dateTime": at(10).isoformat()}, "end": {"dateTime": at(12).isoformat()},
                "extendedProperties": {"private": {"seaCal": "1", "kind": "kite", "date": DAY.isoformat()}}}
        cal.events["k1"] = dict(kite)
        st["created"]["k1"] = f"{DAY.isoformat()}|kite"
        self.run_sync(cal, st, make_data({h: 5 for h in range(6, 19)}, CALM))
        self.run_sync(cal, st, make_data({h: 20 for h in range(6, 19)}, CALM))
        self.assertEqual(cal.events["k1"], kite)              # not patched or deleted
        self.assertEqual(cal.calls, ["insert", "delete"])     # only the swim event was added, then removed
        self.assertEqual(st["created"]["k1"], f"{DAY.isoformat()}|kite")


class StatusFile(unittest.TestCase):
    """cmd_sync with forecast, calendar, config and state stubbed; status.json goes to a temp dir."""

    def setUp(self):
        import tempfile
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "status.json")
        self.cal = FakeCal()
        self.day = dt.datetime.now(TZ).date() + dt.timedelta(days=1)
        self.fetch = mock.Mock(return_value=make_data({h: 5 for h in range(6, 19)},
                                                      {h: 0.2 for h in range(24)}, day=self.day))
        self.alerts = mock.Mock(return_value=[])
        self.kite = mock.Mock(return_value={"models": {}, "sun": {}})   # no network in tests
        for target, value in [("STATUS_PATH", self.path), ("fetch_all", self.fetch), ("fetch_alerts", self.alerts),
                              ("fetch_kite_forecast", self.kite),
                              ("HISTORY_PATH", os.path.join(self.tmp.name, "forecasts.sqlite")),
                              ("GCal", lambda: self.cal), ("load_config", lambda: cfg(notify=False)),
                              ("load_state", new_state), ("save_state", lambda s: None)]:
            p = mock.patch.object(sc, target, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def sync(self, **kw):
        import argparse
        args = dict(mode="tomorrow", dry_run=False, only_hour=None, only_weekday=None, scheduled=False)
        args.update(kw)
        sc.cmd_sync(argparse.Namespace(**args))

    def status(self):
        import json
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_written_after_a_run(self):
        self.sync()
        s = self.status()
        self.assertEqual(set(s), {"lastRun", "ok", "nextSwimWindow", "eventsThisWeek",
                                  "nextKiteWindow", "kiteEventsThisWeek"})
        self.assertTrue(s["ok"])
        self.assertIsNotNone(dt.datetime.fromisoformat(s["lastRun"]).utcoffset())
        self.assertFalse(s["lastRun"].endswith("Z"))
        self.assertEqual(s["nextSwimWindow"], {"start": at(6, 20, self.day).isoformat(),
                                               "end": at(18, 10, self.day).isoformat()})
        self.assertEqual(s["eventsThisWeek"], 1)
        self.assertEqual((s["nextKiteWindow"], s["kiteEventsThisWeek"]), (None, 0))

    def test_failure_writes_ok_false_and_reraises(self):
        self.fetch.side_effect = RuntimeError("forecast down")
        with self.assertRaises(RuntimeError):
            self.sync()
        s = self.status()
        self.assertEqual((s["ok"], s["nextSwimWindow"], s["eventsThisWeek"]), (False, None, 0))
        self.assertEqual((s["nextKiteWindow"], s["kiteEventsThisWeek"]), (None, 0))
        self.assertIsNotNone(dt.datetime.fromisoformat(s["lastRun"]).utcoffset())

    def test_swim_fetch_failure_still_runs_kite_steps(self):
        self.fetch.side_effect = RuntimeError("forecast down")
        self.kite.return_value = {
            "models": {"gfs_seamless": {at(h, day=self.day): {"kn": 18, "gust": 22, "dir": 320} for h in range(10, 16)}},
            "sun": {self.day: (at(6, 35, self.day), at(16, 36, self.day))}}
        with self.assertRaises(RuntimeError):
            self.sync()
        self.alerts.assert_called_once()
        kinds = [e["extendedProperties"]["private"]["kind"] for e in self.cal.events.values()]
        self.assertEqual(kinds, ["kite_forecast"])
        self.assertFalse(self.status()["ok"])

    def test_forecast_events_do_not_change_status_kite_fields(self):
        self.kite.return_value = {
            "models": {"gfs_seamless": {at(h, day=self.day): {"kn": 18, "gust": 22, "dir": 320} for h in range(10, 16)}},
            "sun": {self.day: (at(6, 35, self.day), at(16, 36, self.day))}}
        self.sync()
        s = self.status()
        self.assertEqual((s["nextKiteWindow"], s["kiteEventsThisWeek"], s["eventsThisWeek"]), (None, 0, 1))
        import sqlite3
        conn = sqlite3.connect(os.path.join(self.tmp.name, "forecasts.sqlite"))
        self.assertEqual(conn.execute("SELECT models FROM fired").fetchall(), [("gfs_seamless",)])
        conn.close()

    def kite_day(self, kn=18):
        return {"models": {"gfs_seamless": {at(h, day=self.day): {"kn": kn, "gust": 22, "dir": 90}
                                            for h in range(10, 16)}},
                "sun": {self.day: (at(6, 35, self.day), at(16, 36, self.day))}}

    def alert(self, level):
        now = dt.datetime.now(TZ)
        return {"id": "m-" + level, "level": level, "spot": "קיסריה", "date": self.day,
                "start": at(12, day=self.day), "end": at(14, day=self.day), "details": [], "link": None,
                "received": now}

    def kinds(self):
        return sorted((e["extendedProperties"]["private"]["kind"], e["extendedProperties"]["private"].get("level"))
                      for e in self.cal.events.values() if e["extendedProperties"]["private"]["kind"] != "swim")

    def test_no_double_kite_events_yes_wins(self):
        self.kite.return_value = self.kite_day()
        self.alerts.return_value = [self.alert("yes")]
        self.sync()
        self.assertEqual(self.kinds(), [("kite_alert", "yes")])

    def test_no_double_kite_events_forecast_beats_maybe(self):
        self.kite.return_value = self.kite_day()
        self.alerts.return_value = [self.alert("maybe")]
        self.sync()
        self.assertEqual(self.kinds(), [("kite_forecast", None)])

    def test_later_yes_replaces_forecast_event(self):
        self.kite.return_value = self.kite_day()
        self.sync()
        self.assertEqual(self.kinds(), [("kite_forecast", None)])
        self.alerts.return_value = [self.alert("yes")]
        self.sync()
        self.assertEqual(self.kinds(), [("kite_alert", "yes")])

    def test_gmail_down_keeps_yes_day_free_of_forecast(self):
        self.alerts.return_value = [self.alert("yes")]
        self.sync()
        self.alerts.side_effect = RuntimeError("gmail down")
        self.kite.return_value = self.kite_day()
        self.sync()
        self.assertEqual(self.kinds(), [("kite_alert", "yes")])

    def test_scheduled_week_run_waits_but_manual_dry_and_gated_do_not(self):
        from unittest import mock
        hour = dt.datetime.now(TZ).hour
        with mock.patch.object(sc.time, "sleep") as sleep, mock.patch.object(sc.random, "randint", return_value=1234):
            self.sync(mode="week", only_hour=(hour + 1) % 24)        # gated out
            self.sync(mode="week", dry_run=True, only_hour=hour)     # dry run
            self.sync(mode="week")                                   # manual
            self.sync(mode="tomorrow", only_hour=hour)               # scheduled, but no delay configured
            sleep.assert_not_called()
            self.sync(mode="week", only_hour=hour)                   # cron, existing crontab line
            sleep.assert_called_once_with(1234)
            self.sync(mode="week", scheduled=True)                   # launchd
            self.assertEqual(sleep.call_count, 2)
        self.assertTrue(self.status()["ok"])

    def test_not_written_when_gated_or_dry_run(self):
        self.sync(only_hour=(dt.datetime.now(TZ).hour + 1) % 24)
        self.sync(dry_run=True)
        self.assertFalse(os.path.exists(self.path))
        self.fetch.assert_called_once()     # the gated run did nothing, the dry run did run


class CronAndGate(unittest.TestCase):
    def test_should_run_gate(self):
        sunday_6 = dt.datetime(2026, 10, 18, 6, 5, tzinfo=TZ)   # Sunday
        self.assertTrue(sc.should_run(sunday_6, 6, 0))
        self.assertFalse(sc.should_run(sunday_6, 7, 0))
        self.assertFalse(sc.should_run(sunday_6, 6, 1))
        self.assertTrue(sc.should_run(dt.datetime(2026, 10, 19, 6, 5, tzinfo=TZ), 6, 1))  # Monday = 1
        self.assertTrue(sc.should_run(sunday_6))                 # no gate = always run

    def test_cron_block_roundtrip(self):
        blk = sc.cron_block(cfg(), "/home/u/.sea-calendar/sea_calendar.py", "/usr/bin/python3", "/home/u/.sea-calendar/logs")
        lines = [l for l in blk.splitlines() if not l.startswith("#")]
        self.assertEqual(len(lines), 4)
        self.assertIn("--mode week --only-hour 8 --only-weekday 0 >>", lines[0])   # unchanged: no reinstall needed
        self.assertTrue(lines[0].startswith("0 * * * * "))
        self.assertIn("--mode today --only-hour 6", lines[1])
        self.assertIn("--mode tomorrow --only-hour 20", lines[2])
        self.assertTrue(lines[3].startswith("10 * * * * "))                        # not at the busy round hour
        self.assertIn("sea_calendar.py tune --only-hour 21 >>", lines[3])
        self.assertIn("/logs/tune.log", lines[3])
        existing = "MAILTO=me\n0 5 * * * backup.sh\n"
        merged = existing + "\n" + blk
        self.assertEqual(sc.strip_cron_block(merged).strip(), existing.strip())   # other jobs survive removal
        again = sc.strip_cron_block(merged) + "\n" + blk                          # re-install replaces, not duplicates
        self.assertEqual(again.count(sc.CRON_BEGIN), 1)

    def test_evening_tuning_can_be_turned_off(self):
        off = sc.deep_merge(cfg(), {"schedule": {"tune": None}})
        self.assertNotIn(" tune ", sc.cron_block(off, "/s.py", "/usr/bin/python3", "/logs"))

    def test_random_delay_range(self):
        self.assertEqual(sc.random_delay(None), 0)
        self.assertEqual(sc.random_delay([]), 0)
        delays = [sc.random_delay([15, 120]) for _ in range(500)]
        self.assertTrue(all(15 * 60 <= d <= 120 * 60 for d in delays))   # never at 08:00 itself
        self.assertGreater(len(set(delays)), 100)          # really random, not a fixed offset

    def test_week_default_delay_only(self):
        s = sc.DEFAULT_CONFIG["schedule"]
        self.assertEqual(s["week"]["random_delay_minutes"], [15, 120])
        self.assertNotIn("random_delay_minutes", s["today"])
        self.assertNotIn("random_delay_minutes", s["tomorrow"])

    def test_strip_on_empty(self):
        self.assertEqual(sc.strip_cron_block(""), "")


class EveningTuningCommand(unittest.TestCase):
    """`tune` runs tune_kite.py --evening from its own clone of main: the installed copy is sea_calendar.py alone."""

    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.origin = os.path.join(self.tmp.name, "origin")
        self.clone = os.path.join(self.tmp.name, "home", "tune-repo")
        self.out = os.path.join(self.tmp.name, "ran.txt")
        os.makedirs(os.path.join(self.origin, "scripts"))
        self.git("init", "-q", "-b", "main")
        self.commit("one")
        for name, value in (("TUNE_REPO", self.clone), ("REPO_URL", self.origin),
                            ("CONFIG_PATH", os.path.join(self.tmp.name, "none.json")),
                            ("STATUS_PATH", os.path.join(self.tmp.name, "status.json"))):
            p = mock.patch.object(sc, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(sc, "log")
        self.log = p.start()
        self.addCleanup(p.stop)

    def git(self, *args):
        subprocess.run(["git", "-C", self.origin, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

    def commit(self, text, code=0):
        with open(os.path.join(self.origin, "scripts", "tune_kite.py"), "w", encoding="utf-8") as f:
            f.write(f"import sys\nopen({self.out!r}, 'a').write('{text} ' + ' '.join(sys.argv[1:]) + '\\n')\n"
                    f"sys.exit({code})\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", text)

    def ran(self):
        if not os.path.exists(self.out):
            return []
        with open(self.out, encoding="utf-8") as f:
            return f.read().splitlines()

    def tune(self, only_hour=None):
        sc.cmd_tune(argparse.Namespace(only_hour=only_hour))

    def test_runs_the_latest_main_each_time(self):
        self.tune()
        self.commit("two")
        self.tune()
        self.assertEqual(self.ran(), ["one --evening", "two --evening"])

    def test_other_hours_do_nothing(self):
        self.tune(only_hour=(dt.datetime.now(TZ).hour + 1) % 24)
        self.assertEqual(self.ran(), [])
        self.assertFalse(os.path.exists(self.clone))

    def test_github_down_uses_the_copy_it_has(self):
        self.tune()
        os.rename(self.origin, self.origin + "-gone")
        self.tune()
        self.assertEqual(self.ran(), ["one --evening"] * 2)
        self.assertIn("warning", self.log.call_args[0][0])

    def test_failure_is_reported_and_status_json_untouched(self):
        self.commit("bad", code=1)
        with self.assertRaises(RuntimeError):
            self.tune()
        self.assertFalse(os.path.exists(sc.STATUS_PATH))      # the dashboard's file belongs to sync alone


class OpenMeteoRetry(unittest.TestCase):
    WIND = {"hourly": {"time": ["2026-10-15T06:00"], "wind_speed_10m": [5], "wind_direction_10m": [270],
                       "wind_gusts_10m": [8]},
            "daily": {"time": ["2026-10-15"], "sunrise": ["2026-10-15T06:20"], "sunset": ["2026-10-15T17:40"]}}
    MARINE = {"hourly": {"time": ["2026-10-15T06:00"], "wave_height": [0.2], "wave_period": [6],
                         "wave_direction": [270]}}

    def setUp(self):
        from unittest import mock
        p = mock.patch.object(sc.time, "sleep")
        self.sleep = p.start()
        self.addCleanup(p.stop)

    def call(self, side_effect, **over):
        from unittest import mock
        fn = mock.Mock(side_effect=side_effect)
        return fn, sc.with_retries(fn, cfg(**over), "Open-Meteo forecast")

    def test_default_delays(self):
        self.assertEqual(sc.DEFAULT_CONFIG["sources"]["open_meteo"]["retry_delays_s"], [30, 120, 300])

    def test_transient_failures_are_retried_then_succeed(self):
        import urllib.error
        fn, out = self.call([sc.HttpError(503, "busy"), urllib.error.URLError("reset"), TimeoutError(), {"ok": 1}])
        self.assertEqual(out, {"ok": 1})
        self.assertEqual(fn.call_count, 4)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [30, 120, 300])

    def test_rate_limit_and_bad_json_are_transient(self):
        import json
        fn, out = self.call([sc.HttpError(429, "slow down"), json.JSONDecodeError("x", "", 0), {"ok": 1}])
        self.assertEqual(out, {"ok": 1})

    def test_gives_up_after_the_last_delay(self):
        from unittest import mock
        fn = mock.Mock(side_effect=sc.HttpError(502, "bad gateway"))
        with self.assertRaises(sc.HttpError):
            sc.with_retries(fn, cfg(), "Open-Meteo forecast")
        self.assertEqual(fn.call_count, 4)
        self.assertEqual(self.sleep.call_count, 3)

    def test_client_errors_fail_at_once(self):
        from unittest import mock
        fn = mock.Mock(side_effect=sc.HttpError(400, "bad latitude"))
        with self.assertRaises(sc.HttpError):
            sc.with_retries(fn, cfg(), "Open-Meteo forecast")
        fn.assert_called_once()
        self.sleep.assert_not_called()

    def test_certificate_failure_is_not_retried(self):
        import ssl
        import urllib.error
        from unittest import mock
        fn = mock.Mock(side_effect=urllib.error.URLError(ssl.SSLCertVerificationError("bad cert")))
        with self.assertRaises(urllib.error.URLError):
            sc.with_retries(fn, cfg(), "Open-Meteo forecast")
        fn.assert_called_once()

    def test_retries_can_be_turned_off(self):
        from unittest import mock
        fn = mock.Mock(side_effect=sc.HttpError(503, "busy"))
        with self.assertRaises(sc.HttpError):
            sc.with_retries(fn, cfg(sources={"open_meteo": {"retry_delays_s": []}}), "Open-Meteo forecast")
        fn.assert_called_once()

    def test_fetch_open_meteo_retries_only_the_failed_request(self):
        from unittest import mock
        calls = []

        def fake(url, **kw):
            calls.append(url.split("?")[0])
            if "marine" in url and calls.count(url.split("?")[0]) == 1:
                raise sc.HttpError(504, "timeout")
            return self.MARINE if "marine" in url else self.WIND
        with mock.patch.object(sc, "http_json", side_effect=fake):
            out = sc.fetch_open_meteo(cfg(), TZ)
        self.assertEqual(calls, ["https://api.open-meteo.com/v1/forecast",
                                 "https://marine-api.open-meteo.com/v1/marine",
                                 "https://marine-api.open-meteo.com/v1/marine"])
        self.assertEqual(out["waves"][at(6)]["m"], 0.2)
        self.sleep.assert_called_once_with(30)


class Helpers(unittest.TestCase):
    def test_compass_and_mean_dir(self):
        self.assertEqual(sc.compass(270), "W")
        self.assertEqual(sc.compass(355), "N")
        self.assertAlmostEqual(sc.mean_dir([350, 10]) % 360, 0, delta=0.5)

    def test_event_body_marks_and_free_time(self):
        w = sc.evaluate(cfg(), make_data({h: 5 for h in range(6, 19)}, CALM), [DAY])[0]
        b = sc.event_body(cfg(), w)
        self.assertEqual(b["extendedProperties"]["private"]["seaCal"], "1")
        self.assertEqual(b["transparency"], "transparent")
        self.assertEqual(b["status"], "tentative")
        self.assertIn("שחייה", b["summary"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
