# Kite Windows from Gmail Alerts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every `sync` run reads the "יש משהו?" kite alerts from Gmail (read-only) and keeps matching 🪁 events in the "תחזית ים" calendar.

**Architecture:** There are three layers, all added to the single script `scripts/sea_calendar.py`:
1. Pure functions turn a mail message into an alert, then turn the alerts into the wanted windows.
2. A reconcile function makes the calendar's `kind: "kite_alert"` events match the wanted windows.
3. A thin Gmail client fetches the messages.

`run_sync` calls the whole kite step after the swim sync, inside a try/except, so a Gmail problem is only a warning.

**Tech Stack:** Python 3.9+, standard library only (`urllib`, `base64`, `email.header`, `email.utils`, `re`, `html`). Gmail API v1 REST. Tests use `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-05-kite-alerts-from-gmail-design.md`

## Global Constraints

- Standard library only. No new imports outside the stdlib.
- Everything stays in the one file `scripts/sea_calendar.py`. `init` copies that single file to `~/.sea-calendar/`.
- Gmail access is read-only: scope `https://www.googleapis.com/auth/gmail.readonly`. No call may modify Gmail.
- Never change or delete events without `seaCal: "1"`. Never change or delete events with `kind: "kite"` (the old
  estimate) or `kind: "swim"` from the kite code.
- A Gmail failure of any kind must not fail `sync`. `status.json` still gets `ok: true` when the swim part succeeds.
- Calendar: "תחזית ים". Event settings as for swim: `transparency: "transparent"`, `status: cfg["event_status"]`,
  `reminders: {"useDefault": False}`.
- Titles: `🪁 קייט – יש רוח` and `🪁 קייט – אולי`.
- User-facing log, notification and docs text that is Hebrew today stays Hebrew. Code identifiers are English.
- Tests: `python3 -m unittest discover -s tests` must stay green after every task (23 tests pass today).
- Commit messages end with the session's attribution trailer.

## Review Focus

1. **A forwarded or replied copy of an alert** (subject `Fwd: יש רוח: …`, or a different sender name) is ignored,
   not turned into a second event. Covered in Task 1.
2. **A `state.json` written before this change** (no `kite_created` / `kite_dismissed` keys) loads and syncs
   without a `KeyError`. Covered in Task 3.
3. **The 20:00 run sees a 12:00–14:00 alert from the same day.** It creates nothing, and it doesn't delete an
   already-ended event whose alert is gone. Covered in Tasks 2 and 3.
4. **RFC 2047-encoded `From` / `Subject` headers** (`=?UTF-8?B?…?=`) still match the sender name and subject
   format. Covered in Task 4.
5. **A date that resolves beyond the app's 72-hour reach** (a misread weekday, a wrong `D.M`) is dropped, not
   put in the calendar a week out. Covered in Tasks 1 and 2.

## Shared data shapes

These shapes are used across tasks.

- **`MailMessage` (dict):**
  - `id: str`
  - `received: datetime` (aware, in config tz)
  - `from_name: str`
  - `subject: str`
  - `text: str` (plain body, may be `""`)
  - `html: str` (may be `""`)
- **`Alert` (dict):**
  - `id: str` (Gmail message id)
  - `level: "yes" | "maybe"`
  - `spot: str`
  - `date: date`
  - `start: datetime`, `end: datetime` (aware, config tz)
  - `details: list[str]` (the stripped indented lines under the header line)
  - `link: str | None`
  - `received: datetime`

---

### Task 1: Parse an alert email

**Files:**
- Modify: `scripts/sea_calendar.py` (new section `# ---- kite alerts` after the `sync` section; add `import html`
  and `import re` at the top)
- Create: `tests/test_kite_alerts.py`

**Interfaces:**
- Produces:
  - `HEBREW_WEEKDAYS: dict[str, int]`, mapping `"ראשון"`…`"שבת"` to Python `weekday()`. ראשון=6, שני=0, …,
    שבת=5.
  - `resolve_alert_date(day_word: str, dm: tuple[int, int] | None, received: date) -> date | None`
  - `parse_alert(msg: MailMessage, tz: ZoneInfo, sender_name: str) -> Alert | None`

- [ ] **Step 1: Write the failing tests** in `tests/test_kite_alerts.py`

Start the file with the same `sys.path` setup as `tests/test_sea_calendar.py`, plus these imports:
`import base64`, `from unittest import mock` and `from test_sea_calendar import FakeCal, StatusFile, cfg`
(`discover -s tests` puts `tests/` on the path). Set `TZ = ZoneInfo("Asia/Jerusalem")`. Add these helpers:

```python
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
```

Tests, in class `ParseAlert`:

```python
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
```

Tests, in class `ResolveDate`:

```python
def test_rules(self):
    r = sc.resolve_alert_date
    self.assertEqual(r("היום", None, dt.date(2026, 12, 4)), dt.date(2026, 12, 4))
    self.assertEqual(r("מחר", None, dt.date(2026, 12, 31)), dt.date(2027, 1, 1))
    self.assertEqual(r("יום חמישי", None, dt.date(2026, 12, 1)), dt.date(2026, 12, 3))
    self.assertEqual(r("יום חמישי", None, dt.date(2026, 12, 3)), dt.date(2026, 12, 10))   # same weekday → next week; Task 2 drops it (beyond +3)
    self.assertEqual(r("יום שישי", (2, 1), dt.date(2026, 12, 30)), dt.date(2027, 1, 2))   # year rollover
    self.assertEqual(r("מחר", (6, 12), dt.date(2026, 12, 4)), dt.date(2026, 12, 6))       # D.M wins
    self.assertIsNone(r("בקרוב", None, dt.date(2026, 12, 4)))
```

- [ ] **Step 2: Run the tests to make sure they fail**

Run: `python3 -m unittest discover -s tests -k ParseAlert -k ResolveDate`
Expected: errors, `module 'sea_calendar' has no attribute 'parse_alert'`.

- [ ] **Step 3: Implement `resolve_alert_date` and `parse_alert`**

- **`resolve_alert_date`:**
  - If `dm` is given, the year is `received.year`. Add 1 to the year if that date is more than 180 days before
    `received`.
  - Otherwise: `היום` is `received`, `מחר` is `received + 1`, and `יום <name>` is the first matching weekday
    strictly after `received`.
  - Anything else gives `None`.
- **`parse_alert`:**
  - Return `None` unless `msg["from_name"].strip() == sender_name`.
  - Return `None` unless the subject fully matches
    `^(יש רוח|עוד לא\s*[–—-]\s*אולי)\s*:\s*(.+?)\s+[–—-]\s+(היום|מחר|יום \S+)\s*$`. Group 1 gives the level
    (`יש רוח` is `yes`, otherwise `maybe`), group 2 the spot, group 3 the day word.
- **Times:** take the first `(\d{1,2}:\d{2})\s*[–-]\s*(\d{1,2}:\d{2})` in `text`.
  - If `text` has none, use the HTML with tags stripped (`re.sub("<[^>]+>", " ", …)`, then `html.unescape`, then
    collapse whitespace).
  - Return `None` if there are still no times, or if end ≤ start.
- **HTML date:** search the stripped, collapsed HTML for `(\d{1,2})\.(\d{1,2})\s*·\s*` followed by
  `re.escape(start_text)`.
- **`details`:** the non-empty lines right after the text line that holds the time range, up to the first blank
  line, stripped.
- **`link`:** the first `https?://\S+` in `text`, else `None`.
- **Datetimes:** build them with `dt.datetime.combine(date, time, tz)`.

- [ ] **Step 4: Run the tests to make sure they pass**

Run: `python3 -m unittest discover -s tests`
Expected: all OK.

- [ ] **Step 5: Commit**

```bash
git add scripts/sea_calendar.py tests/test_kite_alerts.py
git commit -m "feat: parse kite alert emails"
```

---

### Task 2: Choose the wanted windows

**Files:**
- Modify: `scripts/sea_calendar.py` (kite alerts section)
- Test: `tests/test_kite_alerts.py`

**Interfaces:**
- Consumes: `Alert` from Task 1, and `overlap(a_s, a_e, b_s, b_e)` (already in the script).
- Produces: `wanted_kite_alerts(alerts: list[Alert], now: datetime, horizon_days: int) -> list[Alert]`, sorted
  by `start`.

- [ ] **Step 1: Write the failing tests** (class `Wanted`)

Helper:

```python
THU = dt.date(2026, 12, 3)
def alert(id, level, sh, eh, recv, day=THU, spot="קיסריה"):
    s = dt.datetime.combine(day, dt.time(sh), TZ)
    return {"id": id, "level": level, "spot": spot, "date": day, "start": s,
            "end": dt.datetime.combine(day, dt.time(eh), TZ), "details": [], "link": None, "received": recv}
NOW = t(2026, 12, 1, 13)
ids = lambda xs: [a["id"] for a in xs]
```

```python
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
```

- [ ] **Step 2: Run the tests to make sure they fail**

Run: `python3 -m unittest discover -s tests -k Wanted`
Expected: errors, no attribute `wanted_kite_alerts`.

- [ ] **Step 3: Implement `wanted_kite_alerts`**

Rules from the spec. Removed alerts stay removed: an alert removed by a later one does not come back.

```python
kept = []
for a in sorted(dedupe_by_id(alerts), key=lambda a: a["received"]):
    same = lambda k: k["spot"] == a["spot"] and k["date"] == a["date"]
    if a["level"] == "yes":
        kept = [k for k in kept if not (same(k) and k["level"] == "maybe")]
    kept = [k for k in kept if not (same(k) and k["level"] == a["level"]
                                    and overlap(k["start"], k["end"], a["start"], a["end"]))]
    kept.append(a)
```

Then keep only `end > now` and `now.date() <= date <= now.date() + horizon_days`, sorted by `start`.

- [ ] **Step 4: Run the tests to make sure they pass**

Run: `python3 -m unittest discover -s tests`
Expected: all OK.

- [ ] **Step 5: Commit**

```bash
git add scripts/sea_calendar.py tests/test_kite_alerts.py
git commit -m "feat: pick kite windows from alerts (yes replaces maybe)"
```

---

### Task 3: Kite events in the calendar

**Files:**
- Modify: `scripts/sea_calendar.py`
  - `DEFAULT_CONFIG["titles"]`: add `"kite_yes": "🪁 קייט – יש רוח"` and `"kite_maybe": "🪁 קייט – אולי"`.
  - `COLORS`: add `"kite_yes": "10"` (green) and `"kite_maybe": "5"` (yellow).
  - `describe_change`: label by kind.
  - kite alerts section.
- Test: `tests/test_kite_alerts.py`

**Interfaces:**
- Consumes: `Alert`, and `GCal`-shaped `cal` (`list_managed`, `insert`, `patch`, `delete`). Tests use
  `from test_sea_calendar import FakeCal`.
- Produces:
  - `kite_event_body(cfg: dict, a: Alert) -> dict`
  - `sync_kite_alerts(cal, cal_id: str, cfg: dict, state: dict, wanted: list[Alert], now: datetime,
    horizon_days: int, dry_run: bool = False) -> list[dict]`. Each change dict is
    `{"type": "added"|"moved"|"details"|"removed", "kind": "kite_alert", "date": date, "window": Alert}`, or
    `"event": dict` instead of `"window"` for `removed`.
  - State keys `state["kite_created"]: {event_id: "alertId|YYYY-MM-DD"}` and `state["kite_dismissed"]:
    ["alertId|YYYY-MM-DD"]`, created with `setdefault`.
  - `describe_change(c)` prints `קייט` for `kind == "kite_alert"`, and `שחייה` otherwise.

- [ ] **Step 1: Write the failing tests** (class `KiteSync`)

Use `alert()` from Task 2 with `NOW = t(2026, 12, 1, 13)`. `run = lambda cal, st, wanted, now=NOW, dry=False:
sc.sync_kite_alerts(cal, "cal", sc.DEFAULT_CONFIG, st, wanted, now, 3, dry)`.

```python
def test_inserts_marked_free_event(self):
    cal, st = FakeCal(), {"calendar_id": None, "created": {}, "dismissed": []}   # old state shape
    a = alert("y", "yes", 12, 14, t(2026, 12, 1, 12)); a["details"] = ["17.2 קשר"]; a["link"] = "https://x"
    self.assertEqual([c["type"] for c in run(cal, st, [a])], ["added"])
    e = next(iter(cal.events.values()))
    self.assertEqual((e["summary"], e["colorId"], e["location"], e["transparency"]),
                     ("🪁 קייט – יש רוח", "10", "קיסריה", "transparent"))
    self.assertEqual(e["extendedProperties"]["private"],
                     {"seaCal": "1", "kind": "kite_alert", "level": "yes", "date": "2026-12-03", "alertId": "y"})
    self.assertIn("17.2 קשר", e["description"]); self.assertIn("https://x", e["description"])
    self.assertEqual(st["kite_created"], {e["id"]: "y|2026-12-03"})

def test_idempotent_and_replacement(self):
    cal, st = FakeCal(), {}
    m = alert("m", "maybe", 9, 10, t(2026, 12, 1, 9))
    run(cal, st, [m]); self.assertEqual(run(cal, st, [m]), [])
    y = alert("y", "yes", 12, 14, t(2026, 12, 1, 12))
    self.assertEqual(sorted(c["type"] for c in run(cal, st, [y])), ["added", "removed"])
    self.assertEqual([e["summary"] for e in cal.events.values()], ["🪁 קייט – יש רוח"])

def test_user_deletion_respected_newer_alert_allowed(self):
    cal, st = FakeCal(), {}
    run(cal, st, [alert("y", "yes", 12, 14, t(2026, 12, 1, 9))])
    cal.events.clear()
    self.assertEqual(run(cal, st, [alert("y", "yes", 12, 14, t(2026, 12, 1, 9))]), [])
    self.assertIn("y|2026-12-03", st["kite_dismissed"])
    self.assertEqual([c["type"] for c in run(cal, st, [alert("y2", "yes", 15, 16, t(2026, 12, 1, 12))])], ["added"])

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
    self.assertEqual([c["type"] for c in run(cal, st, [alert("y", "yes", 12, 14, t(2026, 12, 1, 9))], dry=True)], ["added"])
    self.assertEqual((cal.events, cal.calls), ({}, []))

def test_describe_change_says_kite(self):
    c = {"type": "added", "kind": "kite_alert", "date": THU, "window": alert("y", "yes", 12, 14, NOW)}
    self.assertEqual(sc.describe_change(c), "03/12 קייט: נוסף 12:00-14:00")
```

- [ ] **Step 2: Run the tests to make sure they fail**

Run: `python3 -m unittest discover -s tests -k KiteSync`
Expected: errors, no attribute `sync_kite_alerts`.

- [ ] **Step 3: Implement `kite_event_body`, `sync_kite_alerts`, and the `describe_change` label**

- **`kite_event_body`:** the same shape as `event_body`, plus `location: a["spot"]`.
  - `summary` and `colorId` come from `kite_yes` / `kite_maybe`.
  - `description`: the details lines, the link, `f"התראה התקבלה {received:%d/%m %H:%M}"`, then the existing
    line `"נוצר ומתעדכן אוטומטית (sea-calendar). אפשר למחוק אירוע – הוא לא יחזור."`.
- **`sync_kite_alerts`:**
  - **Range:** list managed events from `now.date()` 00:00 to `now.date() + horizon_days + 1` 00:00. Keep those
    with private `kind == "kite_alert"`, keyed by `alertId`.
  - **User deletions:** for each `kite_created` entry whose date is in range and whose event id is no longer
    live, move its signature to `kite_dismissed`.
  - **For each wanted alert:**
    - If its event exists, patch when start, end, summary, description or location differ. The change type is
      `moved` if the times differ, otherwise `details`.
    - If its event doesn't exist, insert it, unless its signature is dismissed or `end <= now`.
  - **Delete** existing kite events whose `alertId` is not wanted and that haven't ended.
  - **Prune** `kite_dismissed` entries dated before today.
  - With `dry_run`, make no calendar calls and don't touch state.

- [ ] **Step 4: Run the tests to make sure they pass**

Run: `python3 -m unittest discover -s tests`
Expected: all OK, including the existing `test_existing_kite_events_are_left_alone`.

- [ ] **Step 5: Commit**

```bash
git add scripts/sea_calendar.py tests/test_kite_alerts.py
git commit -m "feat: keep kite alert events in the calendar"
```

---

### Task 4: Read alerts from Gmail

**Files:**
- Modify: `scripts/sea_calendar.py`
  - Scopes and constants.
  - Move `GCal._client` / `GCal._token` into a new `GoogleAuth`. `GCal()` keeps its no-argument constructor and
    holds `self.auth = GoogleAuth()`.
  - New `Gmail` class, `gmail_message_to_input`, and `fetch_alerts`.
  - Add `import base64`, `import email.header`, `import email.utils`.
  - `DEFAULT_CONFIG["kite_alerts"]`.
- Modify: `references/google-setup.md` (Hebrew)
- Test: `tests/test_kite_alerts.py`

**Interfaces:**
- Consumes: `parse_alert` (Task 1).
- Produces:
  - `GOOGLE_SCOPE = "https://www.googleapis.com/auth/calendar https://www.googleapis.com/auth/gmail.readonly"`
  - `GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"`
  - `GMAIL_ACCESS_HELP = "Gmail access missing - enable the Gmail API in your Google Cloud project, then run: python3 sea_calendar.py auth (see references/google-setup.md)"`
  - `class GoogleAuth`, with `token() -> str`. Same behaviour and error messages as today's `GCal._token`.
  - `class Gmail`, with `__init__(self, auth=None)`, `search(q: str) -> list[str]` (message ids, follows
    `nextPageToken`, `maxResults=100`) and `get(msg_id: str) -> dict` (`format=full`).
  - `gmail_message_to_input(raw: dict, tz: ZoneInfo) -> MailMessage`
  - `fetch_alerts(cfg: dict, now: datetime) -> list[Alert]`
  - `DEFAULT_CONFIG["kite_alerts"] = {"enabled": True, "lookback_days": 4, "horizon_days": 3,
    "sender_name": "יש משהו?", "query": 'subject:("יש רוח" OR "עוד לא")'}`

- [ ] **Step 1: Write the failing tests** (class `GmailRead`)

```python
def b64(s): return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")
RAW = {"id": "abc", "internalDate": "1796378471000",          # 2026-12-04 12:01:11 Israel time
       "payload": {"mimeType": "multipart/mixed",
                   "headers": [{"name": "From", "value": "=?UTF-8?B?" + base64.b64encode("יש משהו?".encode()).decode()
                                + "?= <yeshmashoo@gmail.com>"},
                               {"name": "Subject", "value": "יש רוח: קיסריה — יום ראשון"}],
                   "parts": [{"mimeType": "multipart/alternative", "parts": [
                       {"mimeType": "text/plain", "body": {"data": b64("✅ יש רוח · קיסריה — יום ראשון 12:00–14:00\n")}},
                       {"mimeType": "text/html", "body": {"data": b64(HTML_SUN)}}]}]}}

def test_message_to_input(self):
    m = sc.gmail_message_to_input(RAW, TZ)
    self.assertEqual((m["id"], m["from_name"], m["subject"]), ("abc", "יש משהו?", "יש רוח: קיסריה — יום ראשון"))
    self.assertEqual(m["received"], t(2026, 12, 4, 12, 1, ) + dt.timedelta(seconds=11))
    self.assertTrue(m["text"].startswith("✅")); self.assertIn("6.12", m["html"])

def test_scope_includes_gmail_readonly(self):
    self.assertIn("https://www.googleapis.com/auth/gmail.readonly", sc.GOOGLE_SCOPE.split())

def test_missing_scope_gives_clear_error(self):
    class A:  token = lambda self: "t"
    with mock.patch.object(sc, "http_json", side_effect=RuntimeError(
            "HTTP 403 for x: Request had insufficient authentication scopes.")):
        with self.assertRaises(RuntimeError) as cm:
            sc.Gmail(A()).search("q")
    self.assertEqual(str(cm.exception), sc.GMAIL_ACCESS_HELP)

def test_search_follows_pages(self):
    class A:  token = lambda self: "t"
    pages = [{"messages": [{"id": "1"}], "nextPageToken": "p2"}, {"messages": [{"id": "2"}]}]
    with mock.patch.object(sc, "http_json", side_effect=pages):
        self.assertEqual(sc.Gmail(A()).search("q"), ["1", "2"])

def test_fetch_alerts_parses_and_skips(self):
    other = dict(RAW, id="zzz", payload=dict(RAW["payload"], headers=[{"name": "From", "value": "Adi <a@b.c>"},
                                                                     {"name": "Subject", "value": "שלום"}]))
    fake = mock.Mock(); fake.search.return_value = ["abc", "zzz"]
    fake.get.side_effect = {"abc": RAW, "zzz": other}.get
    with mock.patch.object(sc, "Gmail", return_value=fake):
        alerts = sc.fetch_alerts(sc.DEFAULT_CONFIG, t(2026, 12, 4, 20))
    self.assertEqual([(a["id"], a["date"]) for a in alerts], [("abc", dt.date(2026, 12, 6))])
    fake.search.assert_called_once_with('subject:("יש רוח" OR "עוד לא") newer_than:4d')
```

- [ ] **Step 2: Run the tests to make sure they fail**

Run: `python3 -m unittest discover -s tests -k GmailRead`
Expected: errors, no attribute `gmail_message_to_input`.

- [ ] **Step 3: Implement it**

- **`GoogleAuth`:** move the existing token code there unchanged. `GCal._req` uses `self.auth.token()`.
- **`Gmail._req(path, params) -> dict`:** calls `http_json` with the bearer token. It turns a `RuntimeError`
  whose text contains `HTTP 403` together with `insufficient`, `SERVICE_DISABLED` or `has not been used` (case
  insensitive) into `RuntimeError(GMAIL_ACCESS_HELP)`. Other errors propagate.
- **`gmail_message_to_input`:**
  - Headers are decoded with `str(email.header.make_header(email.header.decode_header(v)))`.
  - `from_name` is `email.utils.parseaddr(decoded_from)[0]`.
  - `received` is `dt.datetime.fromtimestamp(int(internalDate) / 1000, tz)`.
  - Walk the part tree recursively. Take the first `text/plain` and the first `text/html` with `body.data`, and
    decode base64url after restoring padding. Use the charset from that part's `Content-Type` header, defaulting
    to UTF-8 with `errors="replace"`.
- **`fetch_alerts`:**
  - Query: `f'{ka["query"]} newer_than:{ka["lookback_days"]}d'`.
  - For each id: `parse_alert(gmail_message_to_input(get(id), tz), tz, ka["sender_name"])`.
  - When the sender name matches but parsing gives `None`, log
    `f"kite alert skipped (could not read): {subject}"`. A different sender is skipped silently.

- [ ] **Step 4: Update `references/google-setup.md`**

Changes:
- In step 1, also enable **Gmail API**.
- In step 4, the sign-in now asks for read-only Gmail access in addition to the calendar.
- New short section "כבר מחובר מלפני השינוי": enable the Gmail API, then run `auth` again. On the Oracle server,
  copy the new `token.json` with `scp`, as in SKILL.md.
- New troubleshooting line for the `Gmail access missing` warning.

- [ ] **Step 5: Run the tests to make sure they pass**

Run: `python3 -m unittest discover -s tests`
Expected: all OK.

- [ ] **Step 6: Commit**

```bash
git add scripts/sea_calendar.py tests/test_kite_alerts.py references/google-setup.md
git commit -m "feat: read kite alerts from Gmail (read-only)"
```

---

### Task 5: Wire it into sync and check, and update the docs

**Files:**
- Modify: `scripts/sea_calendar.py`
  - `kite_step`
  - `run_sync`
  - `print_kite_check`
  - `cmd_check`
  - the module docstring line about what the tool does
- Modify: `tests/test_sea_calendar.py` (`StatusFile.setUp`: also patch `fetch_alerts` with a
  `mock.Mock(return_value=[])` stored as `self.alerts`)
- Modify: `SKILL.md`, `README.md`
- Test: `tests/test_kite_alerts.py`

**Interfaces:**
- Consumes: `fetch_alerts`, `wanted_kite_alerts`, `sync_kite_alerts`, `describe_change`.
- Produces:
  - `kite_step(cfg, cal, cal_id, state, now, dry_run) -> list[dict]`. Returns `[]` when
    `cfg["kite_alerts"]["enabled"]` is false. Catches every `Exception` from fetching or syncing, logs
    `f"warning: kite alerts skipped: {e}"` and returns `[]`.
  - `print_kite_check(alerts: list[Alert], wanted: list[Alert]) -> None`

- [ ] **Step 1: Write the failing tests** (class `KiteInSync`, reusing the `StatusFile` setup)

Subclass `test_sea_calendar.StatusFile`, so its fixtures are reused and `self.alerts` is the patched
`fetch_alerts`. Override nothing.

```python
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

    def test_disabled_does_not_read_gmail(self):
        with mock.patch.object(sc, "load_config", lambda: cfg(notify=False, kite_alerts={"enabled": False})):
            self.sync()
        self.alerts.assert_not_called()
```

`StatusFile`'s own tests also run again under `KiteInSync`. That is fine: they must stay green.

- [ ] **Step 2: Run the tests to make sure they fail**

Run: `python3 -m unittest discover -s tests -k KiteInSync`
Expected: `test_alert_becomes_event…` fails (only a swim event) and `test_disabled…` fails (`fetch_alerts`
called, or the patch target is missing).

- [ ] **Step 3: Implement it**

- **`run_sync`:** after `sync_calendar`, and before `save_state`, add
  `changes += kite_step(cfg, cal, cal_id, state, now, args.dry_run)`. The notification and log code already
  iterate `changes`.
- **`cmd_check`:** after `print_check`, if kite alerts are enabled, call `fetch_alerts`, then
  `print_kite_check(alerts, wanted_kite_alerts(alerts, now, horizon_days))`. On any exception, print
  `f"! kite alerts: {e}"`.
- **`print_kite_check`:** prints a heading `התראות קייט מ-Gmail`. Then one line per alert: received time, level,
  spot, date, start–end. Then a heading `ייכנסו ליומן`, followed by the wanted windows in the same format.

- [ ] **Step 4: Update `SKILL.md` and `README.md`**

- **SKILL.md:**
  - Frontmatter description: mention kite events from the "יש משהו?" email alerts.
  - New section "Kite windows from email alerts": source, the two types, the yes-replaces-maybe rule, read-only
    Gmail, timing (they appear at the next scheduled run), `kite_alerts` settings, the `Gmail access missing`
    warning and its fix.
  - Replace the line saying kite was dropped with: the old kite estimate was dropped, its leftover events
    (`kind: "kite"`) are untouched, and kite windows now come from alerts.
  - Server section: after signing in again, copy the new `token.json`.
- **README.md:** one bullet for the kite alerts, and one line in Quick start: "after upgrading, enable the
  Gmail API and run `auth` again".

- [ ] **Step 5: Run the full suite**

Run: `python3 -m unittest discover -s tests`
Expected: all OK.

- [ ] **Step 6: Smoke-check the CLI wiring without network**

Run: `python3 scripts/sea_calendar.py --help`, then `python3 -c "import sys; sys.path.insert(0, 'scripts'); import sea_calendar as sc; print(sc.DEFAULT_CONFIG['kite_alerts'])"`
Expected: help text prints. The dict prints with `'sender_name': 'יש משהו?'`.

- [ ] **Step 7: Commit**

```bash
git add scripts/sea_calendar.py tests/ SKILL.md README.md
git commit -m "feat: add kite alerts to sync and check; docs"
```
