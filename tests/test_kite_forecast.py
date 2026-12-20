import datetime as dt
import os
import sys
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import sea_calendar as sc  # noqa: E402

TZ = ZoneInfo("Asia/Jerusalem")
DAY = dt.date(2026, 12, 17)
TODAY = dt.date(2026, 12, 16)          # "1 day before"


def at(h, m=0, day=DAY):
    return dt.datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def cfg(**kf):
    """The mechanism tests below use a 14 kn bar; the user's default (17 kn) has its own tests."""
    kf.setdefault("min_wind_kn", 14)
    return sc.deep_merge(sc.DEFAULT_CONFIG, {"kite_forecast": kf})


def make_kf(models, day=DAY, direction=320):
    """models: {name: {hour: knots}}; sunrise 06:35, sunset 16:36 (as on 2026-12-17); wind NW (320) unless given."""
    return {"models": {m: {at(h, day=day): {"kn": v, "gust": v + 5, "dir": direction} for h, v in hours.items()}
                       for m, hours in models.items()},
            "sun": {day: (at(6, 35, day), at(16, 36, day))}}


# What the models forecast for 2026-12-17, one day before (Open-Meteo Previous Runs API, fetched 2026-12-18)
GFS_D1 = {10: 14.0, 11: 15.6, 12: 17.2, 13: 16.0, 14: 15.9, 15: 17.5, 16: 17.0, 17: 16.6}
ICON_D1 = {10: 7.2, 11: 8.0, 12: 8.7, 13: 9.1, 14: 12.1, 15: 12.6, 16: 12.5, 17: 6.6}


def calm(hours=range(0, 24), v=5.0):
    return {h: v for h in hours}


class ParseKiteForecast(unittest.TestCase):
    RAW = {
        "hourly": {"time": ["2026-12-17T12:00", "2026-12-17T13:00"],
                   "wind_speed_10m_gfs_seamless": [16.0, 17.0],
                   "wind_gusts_10m_gfs_seamless": [20.0, None],
                   "wind_direction_10m_gfs_seamless": [320, 318],
                   "wind_speed_10m_meteofrance_seamless": [None, None],
                   "wind_gusts_10m_meteofrance_seamless": [None, None],
                   "wind_direction_10m_meteofrance_seamless": [None, None]},
        "daily": {"time": ["2026-12-17"],
                  "sunrise_gfs_seamless": ["2026-12-17T06:35"], "sunset_gfs_seamless": ["2026-12-17T16:36"]},
    }

    def test_parse_suffixed_keys(self):
        kf = sc.parse_kite_forecast(self.RAW, ["gfs_seamless", "meteofrance_seamless", "ukmo_seamless"], TZ)
        self.assertEqual(kf["models"]["gfs_seamless"][at(12)], {"kn": 16.0, "gust": 20.0, "dir": 320})
        self.assertEqual(kf["models"]["gfs_seamless"][at(13)]["gust"], None)
        self.assertNotIn("meteofrance_seamless", kf["models"])   # all None: no data
        self.assertNotIn("ukmo_seamless", kf["models"])          # not in the response
        self.assertEqual(kf["sun"][DAY], (at(6, 35), at(16, 36)))

    def test_parse_unsuffixed_keys_for_one_model(self):
        raw = {"hourly": {"time": ["2026-12-17T12:00"], "wind_speed_10m": [15.0], "wind_gusts_10m": [19.0],
                          "wind_direction_10m": [300]},
               "daily": {"time": ["2026-12-17"], "sunrise": ["2026-12-17T06:35"], "sunset": ["2026-12-17T16:36"]}}
        kf = sc.parse_kite_forecast(raw, ["gfs_seamless"], TZ)
        self.assertEqual(kf["models"]["gfs_seamless"][at(12)]["kn"], 15.0)
        self.assertEqual(kf["sun"][DAY], (at(6, 35), at(16, 36)))


class KiteForecastWindows(unittest.TestCase):
    def windows(self, models, c=None, today=TODAY):
        return sc.kite_forecast_windows(c or cfg(), make_kf(models), [DAY], today)

    def test_dec17_gfs_day_before_fires_10_to_dark(self):
        w = self.windows({"gfs_seamless": GFS_D1, "icon_seamless": ICON_D1})
        self.assertEqual([(x["kind"], x["start"], x["end"]) for x in w], [("kite_forecast", at(10), at(17, 6))])
        self.assertEqual(w[0]["models_hit"], ["gfs_seamless"])
        self.assertEqual(w[0]["models_avail"], 2)
        self.assertEqual(w[0]["lead_days"], 1)
        self.assertEqual(set(w[0]["stats"]), {"gfs_seamless", "icon_seamless"})
        self.assertAlmostEqual(w[0]["stats"]["gfs_seamless"]["max"], 17.5)

    def test_user_defaults_17kn_any_direction(self):
        k = sc.DEFAULT_CONFIG["kite_forecast"]
        self.assertEqual((k["min_wind_kn"], k["min_models"], k["direction_filter"]), (17, 1, None))

    def test_dec17_day_before_with_17kn_default(self):
        c = sc.deep_merge(sc.DEFAULT_CONFIG, {})
        w = sc.kite_forecast_windows(c, make_kf({"gfs_seamless": GFS_D1, "icon_seamless": ICON_D1}), [DAY], TODAY)
        self.assertEqual([(x["start"], x["end"]) for x in w], [(at(12), at(13)), (at(15), at(17))])
        self.assertTrue(all(x["models_hit"] == ["gfs_seamless"] for x in w))

    def test_16_9_kn_is_not_enough_by_default(self):
        c = sc.deep_merge(sc.DEFAULT_CONFIG, {})
        self.assertEqual(sc.kite_forecast_windows(c, make_kf({"gfs_seamless": calm(v=16.9)}), [DAY], TODAY), [])
        self.assertEqual(len(sc.kite_forecast_windows(c, make_kf({"gfs_seamless": calm(v=17)}), [DAY], TODAY)), 1)

    def test_old_rule_would_have_missed_it(self):
        self.assertEqual(self.windows({"icon_seamless": ICON_D1}), [])

    def test_below_bar_no_window(self):
        self.assertEqual(self.windows({"gfs_seamless": calm(v=13.9), "ukmo_seamless": calm(v=13.9)}), [])

    def test_min_models_two_needs_two(self):
        c = cfg(min_models=2)
        self.assertEqual(self.windows({"gfs_seamless": calm(v=20), "icon_seamless": calm(v=5)}, c), [])
        w = self.windows({"gfs_seamless": calm(v=15), "icon_seamless": calm(v=15)}, c)
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["models_hit"], ["gfs_seamless", "icon_seamless"])

    def test_far_day_bar_is_models_with_data(self):
        w = self.windows({"gfs_seamless": calm(v=15)}, cfg(min_models=2))
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["models_avail"], 1)

    def test_east_wind_counts_by_default(self):
        # the user, 2026-12-18: east wind is also good (the 2026-12-18 forecast for 20-24/12: 14-20 kn from 67-93 deg)
        self.assertIsNone(sc.DEFAULT_CONFIG["kite_forecast"]["direction_filter"])
        kf = make_kf({"gfs_seamless": calm(v=16), "meteofrance_seamless": calm(v=20)}, direction=85)
        self.assertEqual(len(sc.kite_forecast_windows(cfg(), kf, [DAY], TODAY)), 1)

    def test_direction_filter_still_works_when_set(self):
        kf = make_kf({"gfs_seamless": calm(v=16)}, direction=85)
        self.assertEqual(sc.kite_forecast_windows(cfg(direction_filter={"from_deg": 180, "to_deg": 360}), kf, [DAY], TODAY), [])

    def test_direction_range_edges_and_off(self):
        for d, n in [(180, 1), (270, 1), (360, 1), (0, 1), (179, 0), (10, 0)]:
            kf = make_kf({"gfs_seamless": calm(v=16)}, direction=d)
            self.assertEqual(len(sc.kite_forecast_windows(cfg(direction_filter={"from_deg": 180, "to_deg": 360}), kf, [DAY], TODAY)), n, d)
        kf = make_kf({"gfs_seamless": calm(v=16)}, direction=85)
        self.assertEqual(len(sc.kite_forecast_windows(cfg(direction_filter=None), kf, [DAY], TODAY)), 1)

    def test_missing_direction_does_not_count(self):
        kf = make_kf({"gfs_seamless": calm(v=16)}, direction=None)
        self.assertEqual(sc.kite_forecast_windows(cfg(direction_filter={"from_deg": 180, "to_deg": 360}), kf, [DAY], TODAY), [])
        self.assertEqual(len(sc.kite_forecast_windows(cfg(), kf, [DAY], TODAY)), 1)   # no filter: direction unused

    def test_short_spell_dropped(self):
        self.assertEqual(self.windows({"gfs_seamless": calm() | {17: 15}}), [])   # 17:00-17:06, dark after
        self.assertEqual(len(self.windows({"gfs_seamless": calm() | {12: 15}})), 1)   # one full hour is enough

    def test_split_when_hit_model_changes_is_one_window(self):
        a = calm() | {10: 15, 11: 15}
        b = calm() | {12: 15, 13: 15}
        w = self.windows({"gfs_seamless": a, "meteofrance_seamless": b})
        self.assertEqual([(x["start"], x["end"]) for x in w], [(at(10), at(14))])
        self.assertEqual(w[0]["models_hit"], ["gfs_seamless", "meteofrance_seamless"])


if __name__ == "__main__":
    unittest.main()


class FakeCal:
    def __init__(self):
        self.events, self.n = {}, 0

    def ensure_calendar(self, cfg, state):
        return "cal"

    def list_managed(self, cal_id, tmin, tmax):
        return [dict(e) for e in self.events.values() if tmin <= sc.ev_time(e, "start") < tmax]

    def insert(self, cal_id, body):
        self.n += 1
        e = dict(body, id=f"e{self.n}")
        self.events[e["id"]] = e
        return e

    def patch(self, cal_id, eid, body):
        self.events[eid].update(body)

    def delete(self, cal_id, eid):
        del self.events[eid]


def new_state():
    return {"calendar_id": None, "created": {}, "dismissed": []}


NOW = at(20, day=TODAY)


class KiteForecastEvents(unittest.TestCase):
    def window(self, today=TODAY):
        return sc.kite_forecast_windows(cfg(), make_kf({"gfs_seamless": GFS_D1, "icon_seamless": ICON_D1}),
                                        [DAY], today)

    def sync(self, cal, st, windows):
        return sc.sync_calendar(cal, "cal", cfg(), st, windows, [DAY], NOW, kinds=("kite_forecast",))

    def test_body_separate_from_alerts(self):
        c = cfg()
        w = self.window(today=DAY - dt.timedelta(days=3))[0]
        b = sc.event_body(c, w)
        self.assertEqual(b["summary"], "🪁 קייט – תחזית")
        self.assertEqual(b["colorId"], "6")
        self.assertEqual(b["location"], c["location"]["name"])
        self.assertEqual(b["extendedProperties"]["private"]["kind"], "kite_forecast")
        self.assertEqual((b["transparency"], b["status"], b["reminders"]), ("transparent", "tentative",
                                                                            {"useDefault": False}))
        self.assertEqual(b["description"].split("\n")[:2],
                         ["צפון-מערבית, 16 גאסט 22", "טווח בין המודלים 10–16 · 1 מתוך 2 מודלים"])
        self.assertIn(sc.AUTO_NOTE, b["description"])
        self.assertNotEqual(b["summary"], c["titles"]["kite_yes"])
        self.assertNotEqual(b["summary"], c["titles"]["kite_maybe"])

    def test_sync_keeps_alert_event_same_hours(self):
        cal, st = FakeCal(), new_state()
        alert = cal.insert("cal", {"summary": "🪁 קייט – יש רוח",
                                   "start": {"dateTime": at(10).isoformat()}, "end": {"dateTime": at(17).isoformat()},
                                   "extendedProperties": {"private": {"seaCal": "1", "kind": "kite_alert",
                                                                      "date": DAY.isoformat()}}})
        ch = self.sync(cal, st, self.window())
        self.assertEqual([(c["type"], c["kind"]) for c in ch], [("added", "kite_forecast")])
        self.assertEqual(cal.events[alert["id"]]["summary"], "🪁 קייט – יש רוח")
        self.assertEqual(len(cal.events), 2)
        self.assertEqual(self.sync(cal, st, self.window()), [])


    def test_forecast_drop_removes_only_forecast_event(self):
        cal, st = FakeCal(), new_state()
        self.sync(cal, st, self.window())
        alert = cal.insert("cal", {"start": {"dateTime": at(10).isoformat()}, "end": {"dateTime": at(17).isoformat()},
                                   "extendedProperties": {"private": {"seaCal": "1", "kind": "kite_alert",
                                                                      "date": DAY.isoformat()}}})
        ch = self.sync(cal, st, [])
        self.assertEqual([(c["type"], c["kind"]) for c in ch], [("removed", "kite_forecast")])
        self.assertEqual(list(cal.events), [alert["id"]])

    def test_deleted_forecast_event_not_recreated(self):
        cal, st = FakeCal(), new_state()
        self.sync(cal, st, self.window())
        cal.events.clear()
        self.assertEqual(self.sync(cal, st, self.window()), [])
        self.assertEqual(cal.events, {})

    def test_change_line_says_forecast(self):
        w = self.window()[0]
        line = sc.describe_change({"type": "added", "kind": "kite_forecast", "date": DAY, "window": w})
        self.assertIn("קייט (תחזית)", line)


class History(unittest.TestCase):
    def setUp(self):
        self.conn = sc.history_open(":memory:")
        self.addCleanup(self.conn.close)
        self.kf = make_kf({"gfs_seamless": calm() | GFS_D1, "icon_seamless": calm() | ICON_D1})
        self.windows = sc.kite_forecast_windows(cfg(), self.kf, [DAY], TODAY)

    def rows(self, sql):
        return self.conn.execute(sql).fetchall()

    def test_records_daylight_rows_and_fired(self):
        sc.record_history(self.conn, cfg(), NOW, self.kf, self.windows, [])
        hours = self.rows("SELECT DISTINCT valid_at FROM forecast ORDER BY valid_at")
        self.assertEqual(hours[0][0], at(6).isoformat())       # the hour that holds sunrise 06:35
        self.assertEqual(hours[-1][0], at(17).isoformat())     # dark at 17:06
        self.assertEqual(self.rows("SELECT COUNT(*) FROM forecast")[0][0], 2 * 12)
        self.assertEqual(self.rows("SELECT DISTINCT lead_days FROM forecast"), [(1,)])
        self.assertEqual(self.rows("SELECT wind_kn FROM forecast WHERE model='gfs_seamless' AND valid_at=?"
                                   .replace("?", repr(at(15).isoformat()))), [(17.5,)])
        self.assertEqual(self.rows("SELECT date, start, end_, models FROM fired"),
                         [(DAY.isoformat(), at(10).isoformat(), at(17, 6).isoformat(), "gfs_seamless")])

    def test_alert_days_recorded_once(self):
        alert = {"id": "m1", "level": "yes", "spot": "קיסריה", "date": DAY, "start": at(12), "end": at(14),
                 "received": at(9, day=TODAY)}
        sc.record_history(self.conn, cfg(), NOW, None, [], [alert])
        sc.record_history(self.conn, cfg(), NOW + dt.timedelta(hours=10), None, [], [alert])
        self.assertEqual(self.rows("SELECT date, source, level, spot FROM kite_day"),
                         [(DAY.isoformat(), "app", "yes", "קיסריה")])

    def test_prunes_old_runs(self):
        old, recent = NOW - dt.timedelta(days=731), NOW - dt.timedelta(days=10)
        sc.record_history(self.conn, cfg(), old, self.kf, self.windows, [])
        sc.record_history(self.conn, cfg(), recent, self.kf, self.windows, [])
        sc.record_history(self.conn, cfg(), NOW, None, [], [])
        runs = {r[0] for r in self.rows("SELECT run_at FROM forecast")}
        self.assertEqual(runs, {recent.isoformat()})
        self.assertEqual({r[0] for r in self.rows("SELECT run_at FROM fired")}, {recent.isoformat()})

    def test_history_failure_is_warning(self):
        from unittest import mock
        with mock.patch.object(sc, "HISTORY_PATH", "/nonexistent-dir/x/forecasts.sqlite"), \
                mock.patch.object(sc, "log") as log:
            sc.history_step(cfg(), NOW, self.kf, self.windows, [])
        self.assertIn("warning: forecast history skipped", log.call_args[0][0])

    def test_history_off(self):
        from unittest import mock
        with mock.patch.object(sc, "history_open") as op:
            sc.history_step(cfg(history=False), NOW, self.kf, self.windows, [])
        op.assert_not_called()


class CheckOutput(unittest.TestCase):
    def test_prints_forecast_windows_and_hourly_models(self):
        import io
        from contextlib import redirect_stdout
        kf = make_kf({"gfs_seamless": calm() | GFS_D1, "icon_seamless": calm() | ICON_D1})
        out = io.StringIO()
        with redirect_stdout(out):
            sc.print_kite_forecast_check(cfg(), kf, [DAY], TODAY, hourly=True)
        text = out.getvalue()
        self.assertIn("קייט (תחזית)", text)
        self.assertIn("10:00-17:06", text)
        self.assertIn("GFS", text)
        self.assertIn("15:00", text)
        self.assertIn("17.5", text)


def alert(level, day=DAY, h0=12, h1=14, spot="קיסריה", mid=None):
    return {"id": mid or f"{level}-{day}-{h0}-{spot}", "level": level, "spot": spot, "date": day,
            "start": at(h0, day=day), "end": at(h1, day=day), "details": [], "link": None,
            "received": at(9, day=TODAY)}


def fwin(day=DAY, h0=10, h1=17):
    return {"kind": "kite_forecast", "date": day, "start": at(h0, day=day), "end": at(h1, day=day),
            "hours": [], "level": "single", "lead_days": 1, "models_hit": ["gfs_seamless"], "models_avail": 1,
            "stats": {}}


class KitePriority(unittest.TestCase):
    """One kite source per day (user, 2026-12-19): יש רוח > תחזית > אולי."""

    def test_yes_beats_forecast_whole_day(self):
        a, w = sc.resolve_kite_priority([alert("yes", h0=12, h1=13)], [fwin(h0=15, h1=17)])
        self.assertEqual([x["level"] for x in a], ["yes"])
        self.assertEqual(w, [])

    def test_forecast_beats_maybe_whole_day(self):
        a, w = sc.resolve_kite_priority([alert("maybe", h0=7, h1=8)], [fwin(h0=15, h1=17)])
        self.assertEqual(a, [])
        self.assertEqual(len(w), 1)

    def test_yes_beats_maybe_of_another_spot(self):
        a, w = sc.resolve_kite_priority([alert("yes"), alert("maybe", spot="חוף דור")], [])
        self.assertEqual([(x["level"], x["spot"]) for x in a], [("yes", "קיסריה")])

    def test_other_days_untouched(self):
        d1, d2 = DAY + dt.timedelta(days=1), DAY + dt.timedelta(days=2)
        a, w = sc.resolve_kite_priority([alert("yes"), alert("maybe", day=d2)], [fwin(day=d1)])
        self.assertEqual(sorted(x["level"] for x in a), ["maybe", "yes"])
        self.assertEqual([x["date"] for x in w], [d1])

    def test_unknown_source_uses_calendar_days(self):
        # Gmail failed: a יש רוח already in the calendar still wins the day
        a, w = sc.resolve_kite_priority(None, [fwin()], yes_days={DAY})
        self.assertIsNone(a)
        self.assertEqual(w, [])
        # forecast failed: a forecast event already in the calendar still hides אולי
        a, w = sc.resolve_kite_priority([alert("maybe")], None, forecast_days={DAY})
        self.assertEqual(a, [])
        self.assertIsNone(w)


class CheckPriority(unittest.TestCase):
    def test_forecast_window_on_yes_day_marked_hidden(self):
        import io
        from contextlib import redirect_stdout
        kf = make_kf({"gfs_seamless": calm() | GFS_D1})
        out = io.StringIO()
        with redirect_stdout(out):
            sc.print_kite_forecast_check(cfg(), kf, [DAY], TODAY, hidden_days={DAY})
        self.assertIn("לא ייכנס ליומן: יש רוח באותו יום", out.getvalue())
