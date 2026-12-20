import datetime as dt
import os
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import sea_calendar as sc  # noqa: E402
import tune_kite as tk  # noqa: E402

TZ = ZoneInfo("Asia/Jerusalem")
DAY = dt.date(2026, 12, 17)
SUN = {DAY: (dt.datetime(2026, 12, 17, 6, 35, tzinfo=TZ), dt.datetime(2026, 12, 17, 16, 36, tzinfo=TZ))}


def at(h, m=0, day=DAY):
    return dt.datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def cfg():
    """Scoring tests use a 14 kn forecast bar; the user's defaults have their own test."""
    return sc.deep_merge(sc.DEFAULT_CONFIG, {"kite_forecast": {"min_wind_kn": 14}})


def readings(start_h, end_h, kn, direction=320, day=DAY):
    """10-minute readings from start_h:00 up to (not including) end_h:00."""
    out, t = {}, at(start_h, day=day)
    while t < at(end_h, day=day):
        out[t] = {"kn": kn, "gust": kn + 6, "dir": direction}
        t += dt.timedelta(minutes=10)
    return out


class Reports(unittest.TestCase):
    def test_read_reports(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("date,outcome,start,end,note\n"
                    "2026-12-17,miss,11:30,16:36,\"wind until sunset, no alert\"\n"
                    "2026-12-29,hit,,,\n"
                    "2026-12-30,false,,,no wind at all\n")
        self.addCleanup(os.unlink, f.name)
        r = tk.read_reports(f.name)
        self.assertEqual(r[DAY]["outcome"], "miss")
        self.assertEqual((r[DAY]["start"], r[DAY]["end"]), (dt.time(11, 30), dt.time(16, 36)))
        self.assertEqual(r[dt.date(2026, 12, 29)]["start"], None)
        self.assertEqual(r[dt.date(2026, 12, 30)]["outcome"], "false")

    def test_bad_outcome_rejected(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("date,outcome,start,end,note\n2026-12-17,maybe,,,\n")
        self.addCleanup(os.unlink, f.name)
        with self.assertRaises(ValueError):
            tk.read_reports(f.name)

    def test_repo_file_reads(self):
        path = os.path.join(os.path.dirname(__file__), "..", "data", "kite_days.csv")
        self.assertEqual(tk.read_reports(path)[DAY]["outcome"], "miss")


class Ims(unittest.TestCase):
    STATIONS = [{"stationId": 46, "name": "HADERA PORT", "active": True},
                {"stationId": 45, "name": "Zikhron Yaaqov ", "active": True},
                {"stationId": 2, "name": "AVNE ETAN", "active": True}]
    DATA = {"stationId": 46, "data": [
        {"datetime": "2026-12-17T11:30:00+02:00",
         "channels": [{"name": "WS", "value": 7.2, "valid": True}, {"name": "WD", "value": 318, "valid": True},
                      {"name": "WSmax", "value": 9.8, "valid": True}]},
        {"datetime": "2026-12-17T11:40:00+02:00",
         "channels": [{"name": "WS", "value": -9999, "valid": False}, {"name": "WD", "value": 320, "valid": True}]},
    ]}

    def test_station_ids_by_name(self):
        self.assertEqual(tk.ims_station_ids(self.STATIONS, ["HADERA PORT", "ZIKHRON YAAQOV"]),
                         {"HADERA PORT": 46, "ZIKHRON YAAQOV": 45})

    def test_missing_station_named(self):
        with self.assertRaisesRegex(RuntimeError, "CAESAREA"):
            tk.ims_station_ids(self.STATIONS, ["CAESAREA"])

    def test_parse_data_knots_and_invalid_dropped(self):
        obs = tk.parse_ims_data(self.DATA, TZ)
        self.assertEqual(list(obs), [at(11, 30)])
        self.assertAlmostEqual(obs[at(11, 30)]["kn"], 7.2 * 1.94384, places=3)
        self.assertAlmostEqual(obs[at(11, 30)]["gust"], 9.8 * 1.94384, places=3)
        self.assertEqual(obs[at(11, 30)]["dir"], 318)


class Observed(unittest.TestCase):
    def test_user_measured_bar_is_18kn(self):
        self.assertEqual(tk.OBS_MIN_KN, 18)
        self.assertFalse(tk.observed_kite(cfg(), {"H": readings(11, 14, 17.9)}, SUN, DAY)[0])
        self.assertTrue(tk.observed_kite(cfg(), {"H": readings(11, 14, 18)}, SUN, DAY)[0])

    def test_long_onshore_spell_is_kite(self):
        ok, spell = tk.observed_kite(cfg(), {"HADERA PORT": readings(11, 13, 14)}, SUN, DAY, min_kn=12)
        self.assertTrue(ok)
        self.assertEqual(spell, (at(11), at(13)))

    def test_either_station_counts(self):
        obs = {"HADERA PORT": readings(11, 12, 14), "ZIKHRON YAAQOV": readings(12, 13, 14)}
        self.assertTrue(tk.observed_kite(cfg(), obs, SUN, DAY, min_kn=12)[0])

    def test_short_weak_offshore_or_dark_is_not(self):
        self.assertFalse(tk.observed_kite(cfg(), {"H": readings(11, 12, 14)}, SUN, DAY, min_kn=12, min_minutes=70)[0])
        self.assertFalse(tk.observed_kite(cfg(), {"H": readings(11, 14, 10)}, SUN, DAY, min_kn=12)[0])
        sea = sc.deep_merge(cfg(), {"kite_forecast": {"direction_filter": {"from_deg": 180, "to_deg": 360}}})
        self.assertFalse(tk.observed_kite(sea, {"H": readings(11, 14, 16, direction=90)}, SUN, DAY, min_kn=12)[0])
        self.assertTrue(tk.observed_kite(cfg(), {"H": readings(11, 14, 16, direction=90)}, SUN, DAY, min_kn=12)[0])
        self.assertFalse(tk.observed_kite(cfg(), {"H": readings(17, 20, 16)}, SUN, DAY, min_kn=12)[0])

    def test_no_readings_is_unknown(self):
        self.assertIsNone(tk.observed_kite(cfg(), {}, SUN, DAY, min_kn=12)[0])

    def test_report_overrides_measurement(self):
        self.assertTrue(tk.truth({"outcome": "miss"}, False))
        self.assertTrue(tk.truth({"outcome": "hit"}, None))
        self.assertFalse(tk.truth({"outcome": "false"}, True))
        self.assertIsNone(tk.truth(None, None))
        self.assertFalse(tk.truth(None, False))


def kf_for(day, models, sun=SUN):
    return {"models": {m: {at(h, day=day): {"kn": v, "gust": v + 5, "dir": 320} for h, v in hours.items()}
                       for m, hours in models.items()}, "sun": sun}


class Scoring(unittest.TestCase):
    D2 = dt.date(2026, 12, 18)
    SUN2 = {**SUN, D2: (at(6, 36, D2), at(16, 37, D2))}

    def kfs(self):
        # lead 1: 12-17 GFS 15 kn all day (kite day); 12-18 GFS 15 kn too (measured calm: a false alarm)
        m17 = {"gfs_seamless": {h: 15 for h in range(6, 18)}}
        k = kf_for(DAY, m17, self.SUN2)
        k["models"]["gfs_seamless"].update({at(h, day=self.D2): {"kn": 15, "gust": 20, "dir": 320}
                                            for h in range(6, 18)})
        return {1: k}

    def test_score_counts_caught_false_and_unknown(self):
        truths = {DAY: True, self.D2: False}
        s = tk.score(cfg(), self.kfs(), truths, [DAY, self.D2])
        self.assertEqual(s[1], {"caught": [DAY], "missed": [], "false": [self.D2], "unknown": []})
        s = tk.score(cfg(), self.kfs(), {DAY: True, self.D2: None}, [DAY, self.D2])
        self.assertEqual(s[1]["unknown"], [self.D2])

    def test_variant_and_best(self):
        truths = {DAY: True, self.D2: False}
        kfs = self.kfs()
        kfs[1]["models"]["gfs_seamless"].update({at(h, day=self.D2): {"kn": 13, "gust": 18, "dir": 320}
                                                for h in range(6, 18)})
        variants = [tk.variant(cfg(), min_wind_kn=k, min_models=1, direction=(180, 360)) for k in (12, 14, 16)]
        ranked = tk.rank(variants, kfs, truths, [DAY, self.D2], lead=1, max_false_rate=0.33)
        best = ranked[0]
        self.assertEqual(best["settings"]["min_wind_kn"], 14)   # 12 fires on the calm day; 16 misses the kite day
        self.assertEqual((len(best["score"][1]["caught"]), len(best["score"][1]["false"])), (1, 0))

    def test_false_rate_counts_only_measured_days(self):
        self.assertEqual(tk.false_rate({"caught": [1, 2], "missed": [], "false": [3], "unknown": [4, 5]}),
                         1 / 3)
        self.assertEqual(tk.false_rate({"caught": [], "missed": [], "false": [], "unknown": [4]}), 0.0)


class PreviousRuns(unittest.TestCase):
    def test_parse_lead(self):
        raw = {"hourly": {"time": ["2026-12-17T12:00"],
                          "wind_speed_10m_previous_day1": [17.2],
                          "wind_direction_10m_previous_day1": [318],
                          "wind_gusts_10m_previous_day1": [None]}}
        hours = tk.parse_previous_run(raw, 1, TZ)
        self.assertEqual(hours, {at(12): {"kn": 17.2, "dir": 318, "gust": None}})

    def test_parse_lead_zero_unsuffixed(self):
        raw = {"hourly": {"time": ["2026-12-17T12:00"], "wind_speed_10m": [16.0],
                          "wind_direction_10m": [320], "wind_gusts_10m": [20.0]}}
        self.assertEqual(tk.parse_previous_run(raw, 0, TZ)[at(12)]["kn"], 16.0)


if __name__ == "__main__":
    unittest.main()


class Incomplete(unittest.TestCase):
    def test_failed_model_marks_lead_incomplete(self):
        from unittest import mock
        sun_raw = {"daily": {"time": ["2026-12-17"], "sunrise": ["2026-12-17T06:35"], "sunset": ["2026-12-17T16:36"]}}
        run_raw = {"hourly": {"time": ["2026-12-17T12:00"], "wind_speed_10m_previous_day1": [15.0],
                              "wind_direction_10m_previous_day1": [320], "wind_gusts_10m_previous_day1": [20.0]}}

        def fake(url, cache, headers=None):
            if "historical-forecast" in url:
                return sun_raw
            if "gfs_seamless" in url:
                raise RuntimeError("HTTP 429: Daily API request limit exceeded")
            return run_raw
        with mock.patch.object(tk, "cached_json", side_effect=fake):
            kfs, sun, incomplete = tk.fetch_forecasts(cfg(), DAY, DAY, [1], TZ, "/nonexistent")
        self.assertEqual(incomplete, {1: ["gfs_seamless"]})
        self.assertNotIn("gfs_seamless", kfs[1]["models"])
        self.assertIn("icon_seamless", kfs[1]["models"])

    def test_no_ranking_on_incomplete_lead(self):
        from unittest import mock
        import io
        from contextlib import redirect_stdout
        kf = {"models": {}, "sun": SUN}
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("date,outcome,start,end,note\n2026-12-17,miss,,,\n")
        self.addCleanup(os.unlink, f.name)
        out = io.StringIO()
        with mock.patch.object(tk, "fetch_forecasts", return_value=({1: kf}, SUN, {1: ["gfs_seamless"]})), \
                redirect_stdout(out):
            tk.main(["--from", "2026-12-17", "--to", "2026-12-17", "--leads", "1", "--no-ims", "--reports", f.name])
        text = out.getvalue()
        self.assertIn("INCOMPLETE", text)
        self.assertIn("gfs_seamless", text)
        self.assertNotIn("Option 1", text)


class ImsKey(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "ims_token.txt")
        p = mock.patch.object(tk, "IMS_TOKEN_PATH", self.path)
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {}, clear=False)
        e.start()
        self.addCleanup(e.stop)
        os.environ.pop("IMS_API_TOKEN", None)

    def test_key_from_app_folder(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("  abc123 \n")
        self.assertEqual(tk.ims_headers(), {"Authorization": "ApiToken abc123"})

    def test_env_wins_and_missing_is_empty(self):
        self.assertEqual(tk.ims_headers(), {})
        os.environ["IMS_API_TOKEN"] = "fromenv"
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("fromfile")
        self.assertEqual(tk.ims_headers(), {"Authorization": "ApiToken fromenv"})

    def test_key_file_is_ignored_by_git(self):
        with open(os.path.join(os.path.dirname(__file__), "..", ".gitignore"), encoding="utf-8") as f:
            self.assertIn("ims_token.txt", f.read().split())


class ObservedFetch(unittest.TestCase):
    def test_asks_one_day_past_the_end(self):
        # 2026-12-20 run: 17-19/12 asked with to=19/12 gave "Known days: 2" of 3; IMS's "to" looks exclusive
        from unittest import mock
        urls = []

        def fake_cached(url, cache, headers=None):
            urls.append(url)
            return {"data": []}
        with mock.patch.object(tk, "ims_get", return_value=[{"stationId": 46, "name": "HADERA PORT"},
                                                             {"stationId": 45, "name": "ZIKHRON YAAQOV"}]), \
                mock.patch.object(tk, "cached_json", side_effect=fake_cached):
            tk.fetch_observed(dt.date(2026, 12, 17), dt.date(2026, 12, 19), TZ, "/nonexistent",
                              today=dt.date(2026, 12, 22))
        self.assertEqual(len(urls), 2)
        self.assertTrue(all("from=2026/12/17&to=2026/12/20" in u for u in urls), urls)

    def test_recent_range_not_cached(self):
        from unittest import mock
        with mock.patch.object(tk, "ims_get", side_effect=[[{"stationId": 46, "name": "HADERA PORT"},
                                                            {"stationId": 45, "name": "ZIKHRON YAAQOV"}],
                                                           {"data": []}, {"data": []}]) as live, \
                mock.patch.object(tk, "cached_json") as cached:
            tk.fetch_observed(dt.date(2026, 12, 17), dt.date(2026, 12, 19), TZ, "/nonexistent",
                              today=dt.date(2026, 12, 20))
        cached.assert_not_called()          # to=20/12 is today: partial, must not be cached
        self.assertEqual(live.call_count, 3)


class DailyLines(unittest.TestCase):
    def test_every_day_printed_with_reading_counts(self):
        from unittest import mock
        import io
        from contextlib import redirect_stdout
        d2, d3 = dt.date(2026, 12, 18), dt.date(2026, 12, 19)
        sun = {DAY: SUN[DAY], d2: (at(6, 36, d2), at(16, 37, d2)), d3: (at(6, 36, d3), at(16, 37, d3))}
        obs = {"HADERA PORT": readings(11, 16, 19) | readings(11, 16, 8, day=d2),
               "ZIKHRON YAAQOV": readings(11, 12, 5)}
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("date,outcome,start,end,note\n2026-12-17,miss,,,\n")
        self.addCleanup(os.unlink, f.name)
        out = io.StringIO()
        with mock.patch.object(tk, "fetch_forecasts", return_value=({1: {"models": {}, "sun": sun}}, sun, {})), \
                mock.patch.object(tk, "fetch_observed", return_value=obs), redirect_stdout(out):
            tk.main(["--from", "2026-12-17", "--to", "2026-12-19", "--leads", "1", "--reports", f.name])
        text = out.getvalue()
        self.assertIn("Thu 17/12  report=miss   measured=kite", text)
        self.assertIn("Fri 18/12  report=-      measured=no", text)
        self.assertIn("Sat 19/12  report=-      measured=no readings", text)
        self.assertIn("HADERA PORT 30, ZIKHRON YAAQOV 6", text)     # readings that day, per station
        self.assertIn("Known days: 2 (1 kite)", text)
