# Kite windows from "יש משהו?" email alerts (design)

Status: proposed, 2026-12-05. Size: small feature in `scripts/sea_calendar.py`.

## Intent

The user gets kite alerts by email from the "יש משהו?" app (goupwind.co.il) in Gmail. They want those windows
in the calendar next to the swim windows. sea-calendar dropped its own kite estimate on 2026-12-04, so these
alerts take that over. sea-calendar reads the alerts from Gmail through its existing Google sign-in. There is no
forwarding and no @shochat.app address (the user dropped that idea).

## Goals

- Every alert of the two types, "יש רוח" and "עוד לא – אולי", becomes a calendar event in the "תחזית ים" calendar.
- When a later alert changes the picture for a day, the calendar follows it (rules below).
- No new schedule: the step runs inside the existing `sync` runs.

## Non-goals

- Forwarding mail, or receiving it anywhere other than the user's Gmail.
- Computing kite conditions ourselves, or checking the app's numbers against the forecast.
- Showing kite windows in `status.json` or the dashboard.
- Getting alerts into the calendar faster. This was a deliberate choice: an alert that arrives around midday for the
  same day appears only at the 20:00 run (see Approaches).

## Anti-goals (a failure even if it "works")

- Changing or deleting events without the sea-calendar marker, or the old kite-estimate events (marker
  `kind: "kite"`).
- Changing anything in Gmail: no labels, no read/unread state. Access is read-only.
- A Gmail problem breaking the swim sync. Missing permission, an API error or an email it can't read gives a
  warning in the log, and the swim part runs as before.

## What the alerts look like (observed, 13 emails since Oct 2026)

- Sender display name "יש משהו?". The address changed from `office@zoomact.co.il` (Oct) to `yeshmashoo@gmail.com`
  (Nov–Dec).
- Subject: `<type>: <spot> — <day>`, where type is `יש רוח` or `עוד לא – אולי`, spot is e.g. `קיסריה`, and day is
  `היום`, `מחר` or `יום ראשון` … `יום שבת`.
- Plain-text body, one window per email so far:

  ```
  ✅ יש רוח · קיסריה — יום ראשון 12:00–14:00
    17.8 קשר בממוצע, שיא 17.8 ב-13:00, משבים עד 22.9, כיוון דרום-מערב (219°)
    טווח בין המודלים 16.1–21.3 · ביטחון בינוני (73%)

  https://goupwind.co.il/spots/caesarea
  ```

  ("אולי" alerts start with `🟡 עוד לא – אולי · …`.)
- The plain-text body gives only the day name. The HTML part also has the date (`יום ראשון 6.12 · 12:00–14:00`).
- The app alerts only up to 72 hours ahead (user, 2026-12-05). So a window is at most today+3, and an alert
  older than about 3 days can't describe an upcoming window.
- The app never sends a cancellation. An upgrade can change the hours: on 1.12 an "אולי" for Thursday 09:00–10:00
  arrived at 09:01, then a "יש רוח" for Thursday 12:00–14:00 at 12:01.

## Approaches considered

1. **Separate hourly mail check:** a new `mail` command on its own hourly schedule. Same-day alerts would land
   within an hour. It costs a new cron line or launchd job.
2. **Mail check inside the existing runs (chosen by the user):** no new schedule and the smallest change. The cost:
   new alerts appear only at the next run (06:00, 20:00, Sunday 08:00).
3. **Gmail push (watch + Pub/Sub):** near-instant, but needs Pub/Sub and a public endpoint. Too much setup for the
   gain.

## Design

**Access.** Add `https://www.googleapis.com/auth/gmail.readonly` to the requested scopes (space-separated with the
calendar scope). The user enables the Gmail API in their Cloud project, runs `auth` again, and accepts the
"unverified app" warning. The OAuth app is already published, so the token does not expire weekly. Until the user
signs in again, the token lacks the scope. The Gmail step then logs one clear warning ("run auth again to allow
Gmail") and skips.

**Finding alerts.** Every `sync` run (all modes) searches Gmail with
`subject:("יש רוח" OR "עוד לא") newer_than:4d`. It keeps messages whose sender display name is "יש משהו?" and whose
subject matches the format above. It reads each match in full (plain text, plus the HTML part for the date). No
"already processed" list is kept: each run rebuilds the wanted kite events from all alerts of the last 4 days and
reconciles the calendar, the same way the swim sync does.

**Parsing each alert** into: type (`yes` / `maybe`), spot, date, start, end, the two detail lines, and the link.
- Date (builder's call, proposed): use the `D.M` from the HTML when present, with the year taken from the received
  date (Dec→Jan rollover handled). Otherwise use the received date in Asia/Jerusalem: `היום` = that day, `מחר` = +1,
  a weekday name = the first such day after the received date (the app says `היום` for the same day, so a weekday name
  means +2 or +3 days). A date that comes out beyond today+3 is dropped by the horizon rule below. If both are
  present and disagree, `D.M` wins.
- An email that doesn't parse is skipped with a log line that gives its subject. It never raises.

**Turning alerts into the wanted events**, processing alerts oldest first by received time:
- A "יש רוח" alert removes every earlier "אולי" for the same spot and date (the user's choice, 2026-12-05).
- A newer alert whose hours overlap an earlier alert of the same type, spot and date replaces it.
- Everything else is kept, so a day can have several windows.
- Only windows that haven't ended and fall within today … today+3 are kept.

**Events.** Same calendar, and the same tentative / free / no-reminders settings as the swim events.
- Titles: `🪁 קייט – יש רוח` and `🪁 קייט – אולי` (in `titles`, editable). Each type gets its own color.
- Location: the spot from the subject.
- Description: the two detail lines from the email, the link, the time the alert arrived, and the existing
  "created automatically" line.
- Marker: `seaCal: "1"`, `kind: "kite_alert"`, `level: yes|maybe`, `date`. The new kind keeps old `kind: "kite"`
  events out of reach.

**Reconciling** works as in `sync_calendar`, for kind `kite_alert` over today … today+3: add, move, retitle or delete
to match the wanted set. Events that already ended are left alone.

**User deletions.** A deleted kite event is not recreated from the same alert. A newer alert for that day can
create a new event (proposed; the per-`date|kind` dismissal used for swim is too coarse here, so key kite
dismissals by the alert's message id).

**Notifications.** Added, moved and removed kite events join the existing macOS notification, labelled "קייט".

**Config:** a new `kite_alerts` block.
- `enabled` (default true)
- `lookback_days` (4)
- `horizon_days` (3)
- `sender_name` ("יש משהו?")
- `query` (the Gmail search above)

**`check` command:** prints the parsed alerts and the events that would result, without touching the calendar.

## Left to the builder

- Exact regexes and HTML-to-date extraction. Test against the four sample bodies above; keep copies of them, with
  no personal addresses, as test fixtures.
- Gmail API calls with `urllib` only (`users.messages.list` with `q`, then `users.messages.get` with `format=full`,
  base64url-decoding the parts). Keep the standard-library-only rule.
- Colors (Google `colorId`), log wording.
- Docs:
  - `SKILL.md` and `README.md`: what the kite events are and where they come from.
  - `references/google-setup.md` (Hebrew): enable the Gmail API and sign in again.
  - The server note: copy the new `token.json` to the Oracle VM after signing in again.

## Tests

- Parser on the four sample alerts (yes / maybe, היום / מחר / weekday, with and without the HTML date).
- Date resolution across a week boundary and across a year boundary.
- The replacement rules: the Thursday case; two overlapping alerts of the same type; two separate "יש רוח" on one
  day.
- Reconcile: idempotent, foreign events and old `kind: "kite"` events untouched, a user deletion respected.
- Missing Gmail scope or a Gmail error: the swim sync still completes and writes `status.json` with `ok: true`.
