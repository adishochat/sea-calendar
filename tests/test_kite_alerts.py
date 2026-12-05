import base64
import datetime as dt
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

    def test_same_message_twice_counted_once(self):
        a = alert("y", "yes", 12, 14, t(2026, 12, 1, 9))
        self.assertEqual(ids(sc.wanted_kite_alerts([a, dict(a)], NOW, 3)), ["y"])


if __name__ == "__main__":
    unittest.main()
