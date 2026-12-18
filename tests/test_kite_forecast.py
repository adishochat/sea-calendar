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
    return sc.deep_merge(sc.DEFAULT_CONFIG, {"kite_forecast": kf} if kf else {})


def make_kf(models, day=DAY):
    """models: {name: {hour: knots}}; sunrise 06:35, sunset 16:36 (as on 2026-12-17)."""
    return {"models": {m: {at(h, day=day): {"kn": v, "gust": v + 5, "dir": 320} for h, v in hours.items()}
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
        self.assertIn("GFS", b["description"])
        self.assertIn("ICON", b["description"])
        self.assertIn("3 ימים מראש", b["description"])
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
