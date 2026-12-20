"""What goes into an event: the short summary line, links, water temperature, location."""
import os
import sys
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, os.path.dirname(__file__))
import sea_calendar as sc  # noqa: E402
from test_sea_calendar import FakeCal, at, cfg, DAY  # noqa: E402

TZ = ZoneInfo("Asia/Jerusalem")


def kite_window(stats, hit, avail=5):
    return {"kind": "kite_forecast", "date": DAY, "start": at(11), "end": at(15), "hours": [], "level": "single",
            "lead_days": 1, "models_hit": hit, "models_avail": avail, "stats": stats}


def swim_window(wind, wave, water=None, level="single"):
    return {"kind": "swim", "date": DAY, "start": at(9), "end": at(12), "level": level,
            "stats": {"wind": wind, "wave": wave, "water": water}}


class SummaryLine(unittest.TestCase):
    def test_hebrew_direction(self):
        self.assertEqual(sc.heb_dir(0), "צפונית")
        self.assertEqual(sc.heb_dir(350), "צפונית")
        self.assertEqual(sc.heb_dir(225), "דרום-מערבית")
        self.assertEqual(sc.heb_dir(100), "מזרחית")
        self.assertEqual(sc.heb_dir(300), "צפון-מערבית")
        self.assertIsNone(sc.heb_dir(None))

    def test_line(self):
        self.assertEqual(sc.wind_summary(5, 18.2, 24.6), "צפונית, 18 גאסט 25")
        self.assertEqual(sc.wind_summary(5, 18.2, None), "צפונית, 18")
        self.assertEqual(sc.wind_summary(None, 18.2, 24.6), "18 גאסט 25")


class KiteForecastDetails(unittest.TestCase):
    STATS = {"ecmwf_ifs025": {"avg": 18.0, "max": 20, "gust": 25.0, "dir": 250},
             "gfs_seamless": {"avg": 17.4, "max": 19, "gust": 24.0, "dir": 240},
             "icon_seamless": {"avg": 12.6, "max": 14, "gust": 17.0, "dir": 260}}

    def test_description(self):
        d = sc.kite_forecast_description(cfg(), kite_window(self.STATS, ["ecmwf_ifs025", "gfs_seamless"]))
        self.assertEqual(d.split("\n"), [
            "דרום-מערבית, 18 גאסט 25",                    # hit models only: avg of averages, top gust
            "טווח בין המודלים 13–18 · 2 מתוך 5 מודלים",    # all models with data
            sc.AUTO_NOTE])

    def test_one_model_has_no_range(self):
        d = sc.kite_forecast_description(cfg(), kite_window({"gfs_seamless": self.STATS["gfs_seamless"]},
                                                            ["gfs_seamless"], avail=1))
        self.assertEqual(d.split("\n")[:2], ["דרום-מערבית, 17 גאסט 24", "1 מתוך 1 מודלים"])

    def test_body_location_unchanged(self):
        b = sc.event_body(cfg(), kite_window(self.STATS, ["gfs_seamless"]))
        self.assertEqual(b["location"], "חוף דור")


class SwimDetails(unittest.TestCase):
    def test_description(self):
        w = swim_window({"open_meteo": {"avg": 6.3, "max": 8, "gust": 9.4, "dir": 280}},
                        {"avg": 0.3, "max": 0.4}, water=21.1)
        self.assertEqual(sc.event_description(cfg(), w).split("\n"),
                         ["מערבית, 6 גאסט 9 · גל 0.4 מ׳ · מים 21°", sc.AUTO_NOTE])

    def test_two_sources_take_the_stronger_wind_and_keep_partial_note(self):
        w = swim_window({"open_meteo": {"avg": 6.0, "max": 8, "gust": 9.0, "dir": 270},
                         "windguru": {"avg": 9.0, "max": 10, "gust": None, "dir": 270}},
                        {"avg": 0.3, "max": 0.4}, level="partial")
        lines = sc.event_description(cfg(), w).split("\n")
        self.assertEqual(lines[0], "מערבית, 9 גאסט 9 · גל 0.4 מ׳")   # no water temperature: left out
        self.assertIn("רק חלק ממקורות הרוח", lines[1])

    def test_body_has_location(self):
        w = swim_window({"open_meteo": {"avg": 6, "max": 8, "gust": 9, "dir": 280}}, {"avg": 0.3, "max": 0.4})
        self.assertEqual(sc.event_body(cfg(), w)["location"], "חוף דור")

    def test_no_links_by_default(self):
        w = swim_window({"open_meteo": {"avg": 6, "max": 8, "gust": 9, "dir": 280}}, {"avg": 0.3, "max": 0.4})
        self.assertNotIn("http", sc.event_description(cfg(), w))

    def test_configured_link(self):
        w = swim_window({"open_meteo": {"avg": 6, "max": 8, "gust": 9, "dir": 280}}, {"avg": 0.3, "max": 0.4})
        c = cfg(links=[{"label": "מפה", "url": "https://example.com/{lat},{lon}"}])
        self.assertIn("מפה: https://example.com/32.614,34.91", sc.event_description(c, w))

    def test_auto_note_is_short(self):
        self.assertEqual(sc.AUTO_NOTE, "נוצר ומתעדכן אוטומטית (sea-calendar).")

    def test_stats_from_data(self):
        data = {"wind": {"open_meteo": {at(9): {"kn": 6, "dir": 270, "gust": 9},
                                        at(10): {"kn": 8, "dir": 270, "gust": 11}}},
                "waves": {at(9): {"m": 0.3, "sst": 21.0}, at(10): {"m": 0.4, "sst": 21.4}}}
        s = sc.window_stats(data, [at(9), at(10)])
        self.assertEqual(s["wind"]["open_meteo"]["gust"], 11)
        self.assertAlmostEqual(s["water"], 21.2)

    def test_fetch_asks_for_water_temperature(self):
        wind = {"hourly": {"time": ["2026-10-15T06:00"], "wind_speed_10m": [5], "wind_direction_10m": [270],
                           "wind_gusts_10m": [8]},
                "daily": {"time": ["2026-10-15"], "sunrise": ["2026-10-15T06:20"], "sunset": ["2026-10-15T17:40"]}}
        marine = {"hourly": {"time": ["2026-10-15T06:00"], "wave_height": [0.2], "wave_period": [6],
                             "wave_direction": [270], "sea_surface_temperature": [21.1]}}
        urls = []

        def fake(url, **kw):
            urls.append(url)
            return marine if "marine" in url else wind
        with mock.patch.object(sc, "http_json", side_effect=fake):
            out = sc.fetch_open_meteo(cfg(), TZ)
        self.assertIn("sea_surface_temperature", urls[1])
        self.assertEqual(out["waves"][at(6)]["sst"], 21.1)


class CheckOutput(unittest.TestCase):
    def test_print_check_shows_water(self):
        import contextlib
        import io
        from test_sea_calendar import make_data
        data = make_data({h: 6 for h in range(6, 19)}, {h: 0.2 for h in range(0, 24)})
        for h in data["waves"]:
            data["waves"][h]["sst"] = 21.0
        windows = sc.evaluate(cfg(), data, [DAY])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sc.print_check(cfg(), data, windows, [DAY], hourly=True)
        self.assertIn("מים: 21.0°", out.getvalue())


class AlertDetails(unittest.TestCase):
    def alert(self, details, link="https://goupwind.co.il/spots/caesarea"):
        return {"id": "y", "level": "yes", "spot": "קיסריה", "date": DAY, "start": at(12), "end": at(14),
                "details": details, "link": link, "received": at(8)}

    def test_summary_and_range_kept(self):
        b = sc.kite_event_body(cfg(), self.alert([
            "17.8 קשר בממוצע, שיא 17.8 ב-13:00, משבים עד 22.9, כיוון דרום-מערב (219°)",
            "טווח בין המודלים 16.1–21.3 · ביטחון בינוני (73%)"]))
        self.assertEqual(b["description"].split("\n"), [
            "דרום-מערבית, 18 גאסט 23",
            "טווח בין המודלים 16.1–21.3 · ביטחון בינוני (73%)",
            "https://goupwind.co.il/spots/caesarea",
            sc.AUTO_NOTE])
        self.assertEqual(b["location"], "קיסריה")

    def test_unreadable_line_kept_as_is(self):
        b = sc.kite_event_body(cfg(), self.alert(["רוח חזקה מאוד"], link=None))
        self.assertEqual(b["description"].split("\n"), ["רוח חזקה מאוד", sc.AUTO_NOTE])

    def test_direction_without_degrees(self):
        b = sc.kite_event_body(cfg(), self.alert(["17.2 קשר בממוצע, כיוון צפון"], link=None))
        self.assertEqual(b["description"].split("\n")[0], "צפון, 17")


class SwimTitle(unittest.TestCase):
    def test_title_says_forecast(self):
        w = swim_window({"open_meteo": {"avg": 6, "max": 8, "gust": 9, "dir": 280}}, {"avg": 0.3, "max": 0.4})
        self.assertEqual(sc.event_body(cfg(), w)["summary"], "🏊 שחייה – תחזית")

    def test_old_title_is_renamed_in_place(self):
        c, cal = cfg(), FakeCal()
        w = swim_window({"open_meteo": {"avg": 6, "max": 8, "gust": 9, "dir": 280}}, {"avg": 0.3, "max": 0.4})
        cal.insert("cal", dict(sc.event_body(c, w), summary="🏊 שחייה – הערכה"))
        st = {"calendar_id": None, "created": {}, "dismissed": []}
        sc.sync_calendar(cal, "cal", c, st, [w], [DAY], at(6))
        self.assertEqual([e["summary"] for e in cal.events.values()], ["🏊 שחייה – תחזית"])
        self.assertEqual(cal.calls, ["insert", "patch"])


class LocationChangePatches(unittest.TestCase):
    def test_event_without_location_is_updated(self):
        c, cal = cfg(), FakeCal()
        w = swim_window({"open_meteo": {"avg": 6, "max": 8, "gust": 9, "dir": 280}}, {"avg": 0.3, "max": 0.4})
        body = sc.event_body(c, w)
        old = dict(body)
        del old["location"]
        cal.insert("cal", old)
        st = {"calendar_id": None, "created": {}, "dismissed": []}
        ch = sc.sync_calendar(cal, "cal", c, st, [w], [DAY], at(6))
        self.assertEqual([x["type"] for x in ch], ["details"])
        self.assertEqual(next(iter(cal.events.values()))["location"], "חוף דור")


if __name__ == "__main__":
    unittest.main()
