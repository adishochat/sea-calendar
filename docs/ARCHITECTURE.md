# How sea-calendar is deployed: instructions for agents

Read this before you change, merge or push anything in this repo.

This repo is **public**, so this is a shortened version. The full system document (server, other apps, secrets) is
kept in the private repos. Never copy server details, addresses, secret locations or personal data into this repo.

The user's other public repo is [`alert`](https://github.com/adishochat/alert), a news alert service with a public
sign-up page at https://alert.shochat.app. It has nothing to do with the kite alerts here, and neither app depends on
the other. Its own docs cover it, and the rule above applies there too.

---

## 1. The one rule that matters most

**Every push to `main` goes to production within a few minutes.** That includes merged PRs, commits made in the
GitHub web UI, and pushes from a cloud session, the Mac or the server. No one reviews it, no CI runs (there are no
GitHub Actions), and there is no staging or branch protection.

- Work on a branch. Open a PR. Merge to `main` only when the user says so.
- Pushes to other branches never deploy.
- Run the tests before you merge: `python3 -m unittest discover -s tests`. They must pass without network access.

## 2. What happens on a new commit to `main`

The production machine is a Linux server (Ubuntu, user `ubuntu`). The server **pulls** from GitHub every minute.
GitHub never connects to it.

For every new commit on `main`, **docs-only commits included**:

1. `git fetch`, then `git reset --hard` in the server's own deploy clone (never edited by hand).
2. `python3 -m unittest discover -s tests -q`. If a test fails, the commit is marked failed and isn't retried. The
   previous version keeps running. Push a fix: a new commit is tried again.
3. Copies `scripts/sea_calendar.py` to `~/.sea-calendar/sea_calendar.py`.
4. Runs `install-schedule`, which rewrites the managed sea-calendar block in the user's crontab.

There's no health check and no automatic rollback. A script that passes the tests but fails at run time stays
installed until the next fix is pushed.

## 3. Copies of the code

| Where | What it is | Can you edit it? |
|---|---|---|
| GitHub `main` | **Source of truth.** | Through a branch and a PR. |
| The server's deploy clone | Reset to `main` on every deploy. | **No.** |
| `~/.sea-calendar/sea_calendar.py` on the server | The installed script that cron runs. | **No.** The next deploy overwrites it. |
| `~/.sea-calendar/config.json`, `token.json`, `client_secret.json`, `ims_token.txt`, `state.json`, `status.json`, `forecasts.sqlite`, `kite_tuning.txt`, `logs/` | Settings, Google sign-in, the IMS weather-station key, run state, forecast history and the last evening tuning. Not in git. | Only the user edits config and tokens. Never commit any of them. |
| `~/.sea-calendar/tune-repo` on the server | The evening tuning's own clone, reset to `main` before each run. It follows `main` directly, not the tested deploy, and only reads. | **No.** |
| A working clone on the server | Optional, can be behind `main`. | Only when the work needs the server (below), and pull first. |

Use the server only when the work needs it, for example `sea_calendar.py check` (Open-Meteo can't be reached from the
Claude cloud workspace), reading `~/.sea-calendar/logs/`, or `scripts/tune_kite.py` (it needs the IMS key in
`~/.sea-calendar/ims_token.txt`; it only reads, so running it from the deploy clone is fine). Even then, the change
goes back through a branch and a PR.

## 4. Runtime facts

- cron fires hourly, and the script acts only at the configured local hour (Asia/Jerusalem): `today` at 06:00,
  `tomorrow` at 20:00, and `week` on Sunday from 08:00 plus a random 15–120 minute delay. `--only-weekday 0` means
  **Sunday** (the script counts 0 = Sunday, not Python's 0 = Monday).
- `sea_calendar.py tune` runs at 21:10 local time. It compares the kite forecast with the measured wind and only
  writes its log and `kite_tuning.txt`: no calendar, no `status.json`, no settings.
- A change to schedule times in `~/.sea-calendar/config.json` needs `install-schedule` by hand, unless a deploy
  happens soon. `random_delay_minutes` is read at run time and needs nothing.
- Gmail access is read-only. Never write to Gmail.

## 5. Contract with the dashboard

A status page in another repo reads `~/.sea-calendar/status.json` and expects `lastRun` (with a UTC offset), `ok`,
`nextSwimWindow`, `eventsThisWeek`, `nextKiteWindow` (`{start, end, level}` or null) and `kiteEventsThisWeek`. It
shows the next swim and kite windows on its public page, so these fields carry times and the level only, never the
spot or anything from the kite alert email. It flags the app if no run happened in the expected window. Don't rename or
remove these fields, or change when the file is written, without a matching change on the dashboard side. Ask the
user to coordinate it.

## 6. How to work

1. Start from the latest `main` (a cloud session or a fresh clone).
2. Create a branch, make the change, run the tests.
3. Open a PR. Say what will change at deploy time (script behaviour, schedule, config keys the user must add).
4. Merge only with the user's approval. Only the server can confirm the new commit was deployed. If you can't reach
   it, ask the user to check.

**Ask the user first** before you merge to `main`, delete branches, change the schedule, or run anything that writes
to the real calendar.
