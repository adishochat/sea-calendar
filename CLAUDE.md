# CLAUDE.md

Before you change, merge or push anything, read how this repo is deployed: @docs/ARCHITECTURE.md

The short version:
- **Every push to `main` deploys to production** within a few minutes, docs-only commits included. There's no CI,
  review or staging. Work on a branch, open a PR, and merge only with the user's approval.
- Run `python3 -m unittest discover -s tests` before merging. A failing commit isn't deployed.
- This repo is **public**: never commit `config.json`, `token.json`, `client_secret.json`, server details or
  personal calendar data.
- Keep the `status.json` fields (`lastRun`, `ok`, `nextSwimWindow`, `eventsThisWeek`, `nextKiteWindow`,
  `kiteEventsThisWeek`) stable. A dashboard reads them.
