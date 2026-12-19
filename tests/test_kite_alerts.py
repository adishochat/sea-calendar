import base64
import datetime as dt
import json
import os
import sys
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, os.path.dirname(__file__))
import sea_calendar as sc  # noqa: E402
from test_sea_calendar import FakeCal, StatusFile, cfg  # noqa: E402,F401

TZ = ZoneInfo("Asia/Jerusalem")


def body(icon, label, spot, day, span, lines=("17.8 קשר בממוצע, שיא 17.8 ב-13:00, משבים עד 22.9, כיוון דרום-מערב (219°)",
                                              "טווח בין המודלים 16.1–21.3 · ביטחון בינוני (73%)")):
    return ("יש רוח בשבילכם.\n\n" f"{icon} {label} · {spot} — {day} {span}\n"
            + "".join(f"  {l}\n" for l in lines)
            + "\nhttps://goupwind.co.il/spots/caesarea\n\nhttps://goupwind.co.il/spots/caesarea")


def mail(subject, text, received, html="", from_name="יש משהו?", id="m1"):
    return {"id": id, "received": received, "from_name": from_name, "subject": subject, "text": text, "html": html}


def t(y, mo, d, h, mi=0):
    return dt.datetime(y, mo, d, h, mi, tzinfo=TZ)


HTML_SUN = '<div style="x">\r\n      יום ראשון 6.12 ·\r\n      12:00–14:00\r\n      (2 שעות)\r\n    </div>'


class ParseAlert(unittest.TestCase):
    def test_yes_with_html_date(self):
        a = sc.parse_alert(mail("יש רוח: קיסריה — יום ראשון",
                                body("✅", "יש רוח", "קיסריה", "יום ראשון", "12:00–14:00"),
                                t(2026, 12, 4, 12, 1), html=HTML_SUN), TZ, "יש משהו?")
        self.assertEqual((a["level"], a["spot"], a["date"]), ("yes", "קיסריה", dt.date(2026, 12, 6)))
        self.assertEqual((a["start"], a["end"]), (t(2026, 12, 6, 12), t(2026, 12, 6, 14)))
        self.assertEqual(a["details"][0], "17.8 קשר בממוצע, שיא 17.8 ב-13:00, משבים עד 22.9, כיוון דרום-מערב (219°)")
        self.assertEqual(len(a["details"]), 2)
        self.assertEqual(a["link"], "https://goupwind.co.il/spots/caesarea")
        self.assertEqual(a["id"], "m1")

    def test_maybe_weekday_without_html(self):          # sent Wed 2.12 for Friday
        a = sc.parse_alert(mail("עוד לא – אולי: קיסריה — יום שישי",
                                body("🟡", "עוד לא – אולי", "קיסריה", "יום שישי", "12:00–14:00"),
                                t(2026, 12, 2, 12, 1)), TZ, "יש משהו?")
        self.assertEqual((a["level"], a["date"]), ("maybe", dt.date(2026, 12, 4)))

    def test_today_and_tomorrow(self):
        a = sc.parse_alert(mail("יש רוח: קיסריה — היום", body("✅", "יש רוח", "קיסריה", "היום", "16:00–17:00"),
                                t(2026, 10, 22, 12, 1)), TZ, "יש משהו?")
        self.assertEqual((a["start"], a["end"]), (t(2026, 10, 22, 16), t(2026, 10, 22, 17)))
        a = sc.parse_alert(mail("עוד לא – אולי: קיסריה — מחר", body("🟡", "עוד לא – אולי", "קיסריה", "מחר", "09:00–10:00"),
                                t(2026, 12, 1, 9, 1)), TZ, "יש משהו?")
        self.assertEqual(a["date"], dt.date(2026, 12, 2))

    def test_other_mail_is_ignored(self):
        good = body("✅", "יש רוח", "קיסריה", "היום", "16:00–17:00")
        for m in (mail("Fwd: יש רוח: קיסריה — היום", good, t(2026, 10, 22, 12)),
                  mail("יש רוח: קיסריה — היום", good, t(2026, 10, 22, 12), from_name="Adi"),
                  mail("יש רוח לך?", "סתם מייל", t(2026, 10, 22, 12)),
                  mail("יש רוח: קיסריה — היום", "אין כאן שעות", t(2026, 10, 22, 12))):
            self.assertIsNone(sc.parse_alert(m, TZ, "יש משהו?"))


class AlertLinks(unittest.TestCase):
    def test_only_app_links_are_kept(self):
        text = body("✅", "יש רוח", "קיסריה", "היום", "16:00–17:00").replace(
            "https://goupwind.co.il/spots/caesarea", "https://evil.example/x", 1)
        a = sc.parse_alert(mail("יש רוח: קיסריה — היום", text, t(2026, 10, 22, 12)), TZ, "יש משהו?")
        self.assertEqual(a["link"], "https://goupwind.co.il/spots/caesarea")
        only_bad = text.replace("https://goupwind.co.il/spots/caesarea", "https://evil.example/y")
        a = sc.parse_alert(mail("יש רוח: קיסריה — היום", only_bad, t(2026, 10, 22, 12)), TZ, "יש משהו?")
        self.assertIsNone(a["link"])


class ResolveDate(unittest.TestCase):
    def test_rules(self):
        r = sc.resolve_alert_date
        self.assertEqual(r("היום", None, dt.date(2026, 12, 4)), dt.date(2026, 12, 4))
        self.assertEqual(r("מחר", None, dt.date(2026, 12, 31)), dt.date(2027, 1, 1))
        self.assertEqual(r("יום חמישי", None, dt.date(2026, 12, 1)), dt.date(2026, 12, 3))
        self.assertEqual(r("יום חמישי", None, dt.date(2026, 12, 3)), dt.date(2026, 12, 10))   # same weekday → next week; Task 2 drops it (beyond +3)
        self.assertEqual(r("יום שישי", (2, 1), dt.date(2026, 12, 30)), dt.date(2027, 1, 2))   # year rollover
        self.assertEqual(r("מחר", (6, 12), dt.date(2026, 12, 4)), dt.date(2026, 12, 6))       # D.M wins
        self.assertIsNone(r("בקרוב", None, dt.date(2026, 12, 4)))


THU = dt.date(2026, 12, 3)


def alert(id, level, sh, eh, recv, day=THU, spot="קיסריה"):
    s = dt.datetime.combine(day, dt.time(sh), TZ)
    return {"id": id, "level": level, "spot": spot, "date": day, "start": s,
            "end": dt.datetime.combine(day, dt.time(eh), TZ), "details": [], "link": None, "received": recv}


NOW = t(2026, 12, 1, 13)


def ids(xs):
    return [a["id"] for a in xs]


class Wanted(unittest.TestCase):
    def test_yes_removes_earlier_maybe_same_day(self):   # the Thursday case from the spec
        w = sc.wanted_kite_alerts([alert("m", "maybe", 9, 10, t(2026, 12, 1, 9, 1)),
                                   alert("y", "yes", 12, 14, t(2026, 12, 1, 12, 1))], NOW, 3)
        self.assertEqual(ids(w), ["y"])

    def test_later_maybe_does_not_remove_yes(self):
        w = sc.wanted_kite_alerts([alert("y", "yes", 12, 14, t(2026, 12, 1, 9)),
                                   alert("m", "maybe", 15, 16, t(2026, 12, 1, 12))], NOW, 3)
        self.assertEqual(ids(w), ["y", "m"])

    def test_overlapping_same_type_newer_wins_separate_ones_stay(self):
        w = sc.wanted_kite_alerts([alert("a", "yes", 12, 14, t(2026, 12, 1, 9)),
                                   alert("b", "yes", 13, 15, t(2026, 12, 1, 10)),
                                   alert("c", "yes", 16, 17, t(2026, 12, 1, 11))], NOW, 3)
        self.assertEqual(ids(w), ["b", "c"])

    def test_other_spot_or_day_unaffected(self):
        w = sc.wanted_kite_alerts([alert("m1", "maybe", 9, 10, t(2026, 12, 1, 9), spot="בת ים"),
                                   alert("m2", "maybe", 9, 10, t(2026, 12, 1, 9), day=dt.date(2026, 12, 4)),
                                   alert("y", "yes", 12, 14, t(2026, 12, 1, 12))], NOW, 3)
        self.assertEqual(ids(w), ["m1", "y", "m2"])

    def test_ended_and_out_of_horizon_dropped(self):
        today = alert("x", "yes", 12, 14, t(2026, 12, 3, 9), day=THU)
        far = alert("f", "yes", 12, 14, t(2026, 12, 3, 9), day=THU + dt.timedelta(days=4))
        edge = alert("e", "yes", 12, 14, t(2026, 12, 3, 9), day=THU + dt.timedelta(days=3))
        self.assertEqual(ids(sc.wanted_kite_alerts([today, far, edge], t(2026, 12, 3, 20), 3)), ["e"])

    def test_date_beyond_72h_of_arrival_dropped(self):   # received Wed 2.12, misread as Mon 7.12
        bad = alert("b", "yes", 12, 14, t(2026, 12, 2, 12), day=dt.date(2026, 12, 7))
        self.assertEqual(ids(sc.wanted_kite_alerts([bad], t(2026, 12, 5, 8), 3)), [])

    def test_same_message_twice_counted_once(self):
        a = alert("y", "yes", 12, 14, t(2026, 12, 1, 9))
        self.assertEqual(ids(sc.wanted_kite_alerts([a, dict(a)], NOW, 3)), ["y"])


def run(cal, st, wanted, now=NOW, dry=False):
    return sc.sync_kite_alerts(cal, "cal", sc.DEFAULT_CONFIG, st, wanted, now, 3, dry)


class KiteSync(unittest.TestCase):
    def test_inserts_marked_free_event(self):
        cal, st = FakeCal(), {"calendar_id": None, "created": {}, "dismissed": []}   # old state shape
        a = alert("y", "yes", 12, 14, t(2026, 12, 1, 12))
        a["details"] = ["17.2 קשר"]
        a["link"] = "https://x"
        self.assertEqual([c["type"] for c in run(cal, st, [a])], ["added"])
        e = next(iter(cal.events.values()))
        self.assertEqual((e["summary"], e["colorId"], e["location"], e["transparency"]),
                         ("🪁 קייט – יש רוח", "10", "קיסריה", "transparent"))
        self.assertEqual(e["extendedProperties"]["private"],
                         {"seaCal": "1", "kind": "kite_alert", "level": "yes", "date": "2026-12-03", "alertId": "y"})
        self.assertIn("17.2 קשר", e["description"])
        self.assertIn("https://x", e["description"])
        self.assertEqual(st["kite_created"], {e["id"]: "y|2026-12-03"})

    def test_idempotent_and_replacement(self):
        cal, st = FakeCal(), {}
        m = alert("m", "maybe", 9, 10, t(2026, 12, 1, 9))
        run(cal, st, [m])
        self.assertEqual(run(cal, st, [m]), [])
        y = alert("y", "yes", 12, 14, t(2026, 12, 1, 12))
        self.assertEqual(sorted(c["type"] for c in run(cal, st, [y])), ["added", "removed"])
        self.assertEqual([e["summary"] for e in cal.events.values()], ["🪁 קייט – יש רוח"])

    def test_user_deletion_respected_newer_alert_allowed(self):
        cal, st = FakeCal(), {}
        run(cal, st, [alert("y", "yes", 12, 14, t(2026, 12, 1, 9))])
        cal.events.clear()
        self.assertEqual(run(cal, st, [alert("y", "yes", 12, 14, t(2026, 12, 1, 9))]), [])
        self.assertIn("y|2026-12-03", st["kite_dismissed"])
        self.assertEqual([c["type"] for c in run(cal, st, [alert("y2", "yes", 15, 16, t(2026, 12, 1, 12))])],
                         ["added"])

    def test_swim_old_kite_and_ended_events_untouched(self):
        cal, st = FakeCal(), {}
        for eid, kind in (("s", "swim"), ("k", "kite")):
            cal.events[eid] = {"id": eid, "summary": kind, "start": {"dateTime": t(2026, 12, 3, 10).isoformat()},
                               "end": {"dateTime": t(2026, 12, 3, 11).isoformat()},
                               "extendedProperties": {"private": {"seaCal": "1", "kind": kind, "date": "2026-12-03"}}}
        run(cal, st, [alert("y", "yes", 12, 14, t(2026, 12, 1, 9))])
        self.assertEqual(run(cal, st, [], now=t(2026, 12, 3, 15)), [])     # kite event ended: kept, not deleted
        self.assertEqual(sorted(cal.events), ["e1", "k", "s"])

    def test_dry_run_changes_nothing(self):
        cal, st = FakeCal(), {}
        self.assertEqual([c["type"] for c in run(cal, st, [alert("y", "yes", 12, 14, t(2026, 12, 1, 9))], dry=True)],
                         ["added"])
        self.assertEqual((cal.events, cal.calls), ({}, []))

    def test_describe_change_says_kite(self):
        c = {"type": "added", "kind": "kite_alert", "date": THU, "window": alert("y", "yes", 12, 14, NOW)}
        self.assertEqual(sc.describe_change(c), "03/12 קייט: נוסף 12:00-14:00")


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


RAW = {"id": "abc", "internalDate": "1796378471000",          # 2026-12-04 12:01:11 Israel time
       "payload": {"mimeType": "multipart/mixed",
                   "headers": [{"name": "From", "value": "=?UTF-8?B?" + base64.b64encode("יש משהו?".encode()).decode()
                                + "?= <yeshmashoo@gmail.com>"},
                               {"name": "Subject", "value": "יש רוח: קיסריה — יום ראשון"}],
                   "parts": [{"mimeType": "multipart/alternative", "parts": [
                       {"mimeType": "text/plain", "body": {"data": b64("✅ יש רוח · קיסריה — יום ראשון 12:00–14:00\n")}},
                       {"mimeType": "text/html", "body": {"data": b64(HTML_SUN)}}]}]}}


class StubAuth:
    def token(self):
        return "t"


class GmailRead(unittest.TestCase):
    def test_message_to_input(self):
        m = sc.gmail_message_to_input(RAW, TZ)
        self.assertEqual((m["id"], m["from_name"], m["subject"]), ("abc", "יש משהו?", "יש רוח: קיסריה — יום ראשון"))
        self.assertEqual(m["received"], t(2026, 12, 4, 12, 1) + dt.timedelta(seconds=11))
        self.assertTrue(m["text"].startswith("✅"))
        self.assertIn("6.12", m["html"])

    def test_scope_includes_gmail_readonly(self):
        self.assertIn("https://www.googleapis.com/auth/gmail.readonly", sc.GOOGLE_SCOPE.split())

    def test_missing_scope_gives_clear_error(self):
        with mock.patch.object(sc, "http_json", side_effect=RuntimeError(
                "HTTP 403 for x: Request had insufficient authentication scopes.")):
            with self.assertRaises(RuntimeError) as cm:
                sc.Gmail(StubAuth()).search("q")
        self.assertEqual(str(cm.exception), sc.GMAIL_ACCESS_HELP)

    def test_search_follows_pages(self):
        pages = [{"messages": [{"id": "1"}], "nextPageToken": "p2"}, {"messages": [{"id": "2"}]}]
        with mock.patch.object(sc, "http_json", side_effect=pages):
            self.assertEqual(sc.Gmail(StubAuth()).search("q"), ["1", "2"])

    def test_fetch_alerts_parses_and_skips(self):
        other = dict(RAW, id="zzz", payload=dict(RAW["payload"], headers=[{"name": "From", "value": "Adi <a@b.c>"},
                                                                         {"name": "Subject", "value": "שלום"}]))
        fake = mock.Mock()
        fake.search.return_value = ["abc", "zzz"]
        fake.get.side_effect = {"abc": RAW, "zzz": other}.get
        with mock.patch.object(sc, "Gmail", return_value=fake):
            alerts = sc.fetch_alerts(sc.DEFAULT_CONFIG, t(2026, 12, 4, 20))
        self.assertEqual([(a["id"], a["date"]) for a in alerts], [("abc", dt.date(2026, 12, 6))])
        fake.search.assert_called_once_with('subject:("יש רוח" OR "עוד לא") newer_than:4d')


class KiteInSync(StatusFile):
    def test_gmail_failure_does_not_fail_sync(self):
        self.alerts.side_effect = RuntimeError(sc.GMAIL_ACCESS_HELP)
        self.sync()
        self.assertTrue(self.status()["ok"])
        self.assertEqual(self.status()["eventsThisWeek"], 1)

    def test_alert_becomes_event_and_swim_count_unchanged(self):
        d = self.day
        self.alerts.return_value = [{"id": "y", "level": "yes", "spot": "קיסריה", "date": d,
                                     "start": dt.datetime.combine(d, dt.time(12), TZ),
                                     "end": dt.datetime.combine(d, dt.time(14), TZ),
                                     "details": [], "link": None, "received": dt.datetime.now(TZ)}]
        self.sync()
        kinds = sorted(e["extendedProperties"]["private"]["kind"] for e in self.cal.events.values())
        self.assertEqual(kinds, ["kite_alert", "swim"])
        self.assertEqual(self.status()["eventsThisWeek"], 1)

    def kite_alert(self, aid, level, start, end, spot="קיסריה", days_later=0):
        d = self.day + dt.timedelta(days=days_later)
        return {"id": aid, "level": level, "spot": spot, "date": d,
                "start": dt.datetime.combine(d, dt.time(start), TZ), "end": dt.datetime.combine(d, dt.time(end), TZ),
                "details": [], "link": None, "received": dt.datetime.now(TZ)}

    def test_status_reports_next_kite_window_and_count(self):
        # the אולי is a day later: on the same day a יש רוח would hide it (one kite source per day)
        self.alerts.return_value = [self.kite_alert("late", "maybe", 15, 17, spot="דור", days_later=1),
                                    self.kite_alert("early", "yes", 12, 14)]
        self.sync()
        s = self.status()
        self.assertEqual(s["nextKiteWindow"], {"start": dt.datetime.combine(self.day, dt.time(12), TZ).isoformat(),
                                               "end": dt.datetime.combine(self.day, dt.time(14), TZ).isoformat(),
                                               "level": "yes"})
        self.assertEqual(s["kiteEventsThisWeek"], 2)
        self.assertEqual(s["eventsThisWeek"], 1)
        self.assertNotIn("קיסריה", json.dumps(s, ensure_ascii=False))   # times and level only, never the spot

    def test_status_skips_deleted_kite_events(self):
        state = sc.load_state()     # kept between the two runs, as on disk
        self.alerts.return_value = [self.kite_alert("y", "yes", 12, 14)]
        with mock.patch.object(sc, "load_state", lambda: state):
            self.sync()
        for eid in [i for i, e in self.cal.events.items()
                    if e["extendedProperties"]["private"]["kind"] == "kite_alert"]:
            self.cal.delete("cal", eid)     # the user deleted it; the same alert is not recreated
        with mock.patch.object(sc, "load_state", lambda: state):
            self.sync()
        self.assertEqual((self.status()["nextKiteWindow"], self.status()["kiteEventsThisWeek"]), (None, 0))

    def test_gmail_failure_keeps_kite_events_already_in_calendar(self):
        self.alerts.return_value = [self.kite_alert("m", "maybe", 12, 14)]
        self.sync()
        self.alerts.side_effect = RuntimeError(sc.GMAIL_ACCESS_HELP)
        self.sync()
        self.assertTrue(self.status()["ok"])
        self.assertEqual(self.status()["nextKiteWindow"]["level"], "maybe")

    def test_disabled_does_not_read_gmail(self):
        with mock.patch.object(sc, "load_config", lambda: cfg(notify=False, kite_alerts={"enabled": False})):
            self.sync()
        self.alerts.assert_not_called()


class KiteCheck(unittest.TestCase):
    def test_prints_alerts_and_wanted_windows(self):
        import io
        from contextlib import redirect_stdout
        a = alert("y", "yes", 12, 14, t(2026, 12, 1, 12, 1))
        buf = io.StringIO()
        with redirect_stdout(buf):
            sc.print_kite_check([a], [a])
        out = buf.getvalue()
        self.assertIn("התראות קייט מ-Gmail", out)
        self.assertIn("ייכנסו ליומן", out)
        self.assertEqual(out.count("קיסריה 03/12 12:00-14:00"), 2)


if __name__ == "__main__":
    unittest.main()
