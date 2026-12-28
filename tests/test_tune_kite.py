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

        def fake(url, cache, headers=None, slim=None):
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
    """IMS docs (API explanation PDF): /stations/{id}/data/daily/YYYY/MM/DD gives one day. One request per station
    per day; past days are cached, today is fetched live."""

    STATIONS = [{"stationId": 46, "name": "HADERA PORT"}, {"stationId": 45, "name": "ZIKHRON YAAQOV"}]

    def test_one_daily_request_per_station_and_day(self):
        from unittest import mock
        urls = []

        def fake_cached(url, cache, headers=None, slim=None):
            urls.append(url)
            return {"data": []}
        with mock.patch.object(tk, "ims_get", return_value=self.STATIONS), \
                mock.patch.object(tk, "cached_json", side_effect=fake_cached):
            tk.fetch_observed(dt.date(2026, 12, 17), dt.date(2026, 12, 19), TZ, "/nonexistent",
                              today=dt.date(2026, 12, 22))
        self.assertEqual(sorted(urls), sorted(f"{tk.IMS_API}/stations/{sid}/data/daily/2026/12/{d}"
                                              for sid in (46, 45) for d in (17, 18, 19)))

    def test_today_fetched_live_not_cached(self):
        from unittest import mock
        live = []

        def fake_get(path):
            if path == "/stations":
                return self.STATIONS
            live.append(path)
            return {"data": []}
        with mock.patch.object(tk, "ims_get", side_effect=fake_get), \
                mock.patch.object(tk, "cached_json", return_value={"data": []}) as cached:
            tk.fetch_observed(dt.date(2026, 12, 19), dt.date(2026, 12, 20), TZ, "/nonexistent",
                              today=dt.date(2026, 12, 20))
        self.assertEqual(cached.call_count, 2)        # 19/12 for both stations
        self.assertEqual(sorted(live), ["/stations/45/data/daily/2026/12/20", "/stations/46/data/daily/2026/12/20"])

    def test_days_merged_per_station(self):
        from unittest import mock
        day = lambda d: {"data": [{"datetime": f"2026-12-{d}T12:00:00+02:00",
                                   "channels": [{"name": "WS", "value": 9.0, "status": 1, "valid": True}]}]}
        with mock.patch.object(tk, "ims_get", return_value=self.STATIONS), \
                mock.patch.object(tk, "cached_json", side_effect=lambda u, c, h=None, slim=None: day(u[-2:])):
            obs = tk.fetch_observed(dt.date(2026, 12, 17), dt.date(2026, 12, 18), TZ, "/x", today=dt.date(2026, 12, 22))
        self.assertEqual(sorted(t.day for t in obs["HADERA PORT"]), [17, 18])


class ImsTimesAndStatus(unittest.TestCase):
    """IMS page: times are always Israel standard time (winter, UTC+2), also in summer."""

    def rec(self, when, status=1, valid=True):
        return {"data": [{"datetime": when, "channels": [
            {"name": "WS", "value": 10.0, "status": status, "valid": valid},
            {"name": "WD", "value": 90, "status": 1, "valid": True}]}]}

    def test_offset_kept(self):
        obs = tk.parse_ims_data(self.rec("2026-07-01T12:00:00+02:00"), TZ)
        self.assertEqual(list(obs), [dt.datetime(2026, 7, 1, 13, 0, tzinfo=TZ)])     # summer local = +1 h

    def test_naive_time_is_israel_standard_time(self):
        winter = tk.parse_ims_data(self.rec("2026-12-17T12:00:00"), TZ)
        summer = tk.parse_ims_data(self.rec("2026-07-01T12:00:00"), TZ)
        self.assertEqual(list(winter), [dt.datetime(2026, 12, 17, 12, 0, tzinfo=TZ)])
        self.assertEqual(list(summer), [dt.datetime(2026, 7, 1, 13, 0, tzinfo=TZ)])

    def test_status_2_dropped(self):
        self.assertEqual(tk.parse_ims_data(self.rec("2026-12-17T12:00:00+02:00", status=2), TZ), {})
        self.assertEqual(tk.parse_ims_data(self.rec("2026-12-17T12:00:00+02:00", valid=False), TZ), {})


class Credit(unittest.TestCase):
    def test_output_credits_ims(self):
        from unittest import mock
        import io
        from contextlib import redirect_stdout
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("date,outcome,start,end,note\n2026-12-17,miss,,,\n")
        self.addCleanup(os.unlink, f.name)
        out = io.StringIO()
        with mock.patch.object(tk, "fetch_forecasts", return_value=({1: {"models": {}, "sun": SUN}}, SUN, {})), \
                mock.patch.object(tk, "fetch_observed", return_value={"HADERA PORT": readings(11, 13, 19)}), \
                redirect_stdout(out):
            tk.main(["--from", "2026-12-17", "--to", "2026-12-17", "--leads", "1", "--reports", f.name])
        self.assertIn(tk.IMS_CREDIT, out.getvalue())
        self.assertIn("השירות המטאורולוגי", tk.IMS_CREDIT)


class DailyLines(unittest.TestCase):
    def test_every_day_printed_with_reading_counts(self):
        from unittest import mock
        import io
        from contextlib import redirect_stdout
        d2, d3 = dt.date(2026, 12, 18), dt.date(2026, 12, 19)
        sun = {DAY: SUN[DAY], d2: (at(6, 36, d2), at(16, 37, d2)), d3: (at(6, 36, d3), at(16, 37, d3))}
        obs = {"HADERA PORT": readings(11, 16, 19) | readings(6, 17, 8, day=d2),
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


class CacheEmpty(unittest.TestCase):
    def test_empty_answer_not_cached(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as cache:
            with mock.patch.object(sc, "http_json", return_value={}) as get:
                tk.cached_json("https://example.invalid/a", cache)
                tk.cached_json("https://example.invalid/a", cache)
            self.assertEqual(get.call_count, 2)          # asked again: an empty day may fill in later
            with mock.patch.object(sc, "http_json", return_value={"data": [1]}) as get:
                tk.cached_json("https://example.invalid/b", cache)
                tk.cached_json("https://example.invalid/b", cache)
            self.assertEqual(get.call_count, 1)


class FullTuningByDefault(unittest.TestCase):
    """The user (2026-12-20): tune only when they report a day, and then fully: every lead 0..3, from the first
    report to yesterday, with no options needed."""

    def test_default_run_checks_leads_0_to_3_from_first_report(self):
        from unittest import mock
        import io
        from contextlib import redirect_stdout
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("date,outcome,start,end,note\n2026-12-17,miss,,,\n")
        self.addCleanup(os.unlink, f.name)
        kf = {"models": {}, "sun": SUN}
        with mock.patch.object(tk, "fetch_forecasts", return_value=({l: kf for l in range(4)}, SUN, {})) as ff, \
                mock.patch.object(tk, "fetch_observed", return_value={}), redirect_stdout(io.StringIO()):
            tk.main(["--reports", f.name, "--no-ims"])
        start, end, leads = ff.call_args[0][1], ff.call_args[0][2], ff.call_args[0][3]
        self.assertEqual(start, DAY)
        self.assertEqual(sorted(leads), [0, 1, 2, 3])
        self.assertLess(end, dt.date.today())


class Coverage(unittest.TestCase):
    """The user: never assume. A day is calm only when Hadera Port, the station that matches Dor, really covered it."""

    def test_calm_needs_hadera_for_most_of_the_daylight(self):
        full = readings(6, 18, 5)
        self.assertIs(tk.measured_kite(cfg(), {"HADERA PORT": full}, SUN, DAY)[0], False)
        self.assertIsNone(tk.measured_kite(cfg(), {"HADERA PORT": readings(6, 12, 5)}, SUN, DAY)[0])
        self.assertIsNone(tk.measured_kite(cfg(), {"HADERA PORT": {}, "ZIKHRON YAAQOV": full}, SUN, DAY)[0])

    def test_measured_kite_wind_counts_even_with_gaps(self):
        self.assertIs(tk.measured_kite(cfg(), {"HADERA PORT": readings(11, 13, 19)}, SUN, DAY)[0], True)


class SlimCache(unittest.TestCase):
    def test_only_wind_channels_are_stored(self):
        from unittest import mock
        raw = {"stationId": 46, "data": [{"datetime": "2026-12-17T12:00:00+02:00", "channels": [
            {"id": 1, "name": "WS", "alias": None, "value": 9.0, "status": 1, "valid": True},
            {"id": 2, "name": "RH", "alias": None, "value": 60, "status": 1, "valid": True},
            {"id": 3, "name": "WD", "value": 300, "status": 2, "valid": False}]}]}
        with tempfile.TemporaryDirectory() as cache:
            with mock.patch.object(sc, "http_json", return_value=raw):
                first = tk.cached_json("https://example.invalid/a", cache, slim=tk.slim_ims)
            again = tk.cached_json("https://example.invalid/a", cache, slim=tk.slim_ims)
            with open(os.path.join(cache, os.listdir(cache)[0]), encoding="utf-8") as f:
                self.assertNotIn("RH", f.read())
        self.assertEqual(tk.parse_ims_data(first, TZ), tk.parse_ims_data(raw, TZ))
        self.assertEqual(tk.parse_ims_data(again, TZ), tk.parse_ims_data(raw, TZ))


class Outcome(unittest.TestCase):
    def test_outcomes(self):
        self.assertEqual([tk.day_outcome(t, f) for t, f in
                          ((True, True), (True, False), (False, True), (False, False), (None, True))],
                         ["hit", "miss", "false", "calm", "unknown"])


def row(caught, missed, false, kn=17):
    return {"settings": {"min_wind_kn": kn, "min_models": 1, "direction": None},
            "score": {1: {"caught": [DAY] * caught, "missed": [DAY] * missed, "false": [DAY] * false, "unknown": []}}}


class Suggestion(unittest.TestCase):
    """Only a rule that is better without costing anything: no fewer kite days caught and no more false alarms."""

    def test_fewer_false_alarms_same_kite_days(self):
        better = row(2, 0, 0, kn=19)
        self.assertIs(tk.suggestion(row(2, 0, 2), [better, row(2, 0, 2)], 1, known=6), better)

    def test_no_suggestion_when_it_would_miss_a_kite_day_or_is_equal(self):
        self.assertIsNone(tk.suggestion(row(2, 0, 2), [row(1, 1, 0), row(2, 0, 2)], 1, known=6))

    def test_no_suggestion_when_it_adds_false_alarms(self):
        self.assertIsNone(tk.suggestion(row(1, 1, 0), [row(2, 0, 1)], 1, known=6))

    def test_no_suggestion_from_fewer_than_5_known_days(self):
        self.assertIsNone(tk.suggestion(row(2, 0, 2), [row(2, 0, 0)], 1, known=4))


class Evening(unittest.TestCase):
    D = dt.date(2026, 12, 28)
    SUN = {D: (at(6, 40, D), at(16, 43, D))}

    def run_evening(self, now, obs, models, incomplete=None, ims_error=None):
        from unittest import mock
        import io
        from contextlib import redirect_stderr, redirect_stdout
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        reports = os.path.join(tmp.name, "r.csv")
        with open(reports, "w", encoding="utf-8") as f:
            f.write("date,outcome,start,end,note\n2026-12-17,miss,,,\n")
        self.report = os.path.join(tmp.name, "kite_tuning.txt")
        kf = kf_for(self.D, models, sun=self.SUN)
        out = io.StringIO()
        with mock.patch.object(tk, "fetch_forecasts",
                               return_value=({l: kf for l in range(4)}, self.SUN, incomplete or {})) as self.ff, \
                mock.patch.object(tk, "fetch_observed", return_value=obs, side_effect=ims_error), \
                mock.patch.object(tk, "REPORT_PATH", self.report), \
                mock.patch.object(sc, "CONFIG_PATH", os.path.join(tmp.name, "none.json")), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.code = tk.main(["--evening", "--reports", reports], now=now)
        return out.getvalue()

    WINDY = {"gfs_seamless": {h: 20 for h in range(10, 16)}}

    def test_false_alarm_noticed_without_a_report(self):
        text = self.run_evening(at(21, 10, self.D), {"HADERA PORT": readings(6, 18, 6, day=self.D)}, self.WINDY)
        self.assertIn("28/12: false", text)
        self.assertIn(tk.IMS_CREDIT, text)
        self.assertEqual(self.code, 0)
        with open(self.report, encoding="utf-8") as f:
            full = f.read()
        self.assertIn("Mon 28/12  report=-      measured=no", full)
        self.assertIn("Current rule", full)
        self.assertNotIn("Option 1", text)                  # the log stays short; the details are in the file

    def test_miss_noticed_without_a_report(self):
        text = self.run_evening(at(21, 10, self.D), {"HADERA PORT": readings(6, 18, 22, day=self.D)}, {})
        self.assertIn("28/12: miss", text)

    def test_no_measured_wind_is_unknown_not_a_false_alarm(self):
        text = self.run_evening(at(21, 10, self.D), None, self.WINDY, ims_error=RuntimeError("IMS key missing"))
        self.assertIn("28/12: unknown", text)

    def test_missing_model_gives_no_verdict(self):
        text = self.run_evening(at(21, 10, self.D), {"HADERA PORT": readings(6, 18, 6, day=self.D)}, {},
                                incomplete={1: ["gfs_seamless"]})
        self.assertIn("28/12: unknown", text)
        self.assertIn("INCOMPLETE", text)
        self.assertEqual(self.code, 1)

    def test_today_counts_only_after_dark(self):
        self.run_evening(at(12, 0, self.D), {}, {})
        self.assertEqual(self.ff.call_args[0][2], self.D - dt.timedelta(days=1))
        self.run_evening(at(21, 10, self.D), {}, {})
        self.assertEqual(self.ff.call_args[0][2], self.D)

    def test_forecasts_are_not_piled_up_in_the_cache(self):
        self.run_evening(at(21, 10, self.D), {}, {})
        cache = self.ff.call_args[0][5]
        self.assertNotEqual(cache, tk.CACHE_DIR)
        self.assertFalse(os.path.exists(cache))

    def test_failed_evening_is_one_log_line(self):
        from unittest import mock
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with mock.patch.object(tk, "fetch_forecasts", side_effect=TimeoutError("timed out")), \
                mock.patch.object(tk, "REPORT_PATH", "/nonexistent/never-written"), \
                mock.patch.object(sc, "CONFIG_PATH", "/nonexistent/none.json"), redirect_stdout(out):
            self.assertEqual(tk.main(["--evening"], now=at(21, 10, self.D)), 1)
        self.assertIn("ERROR: timed out", out.getvalue())
        self.assertEqual(len(out.getvalue().splitlines()), 1)
