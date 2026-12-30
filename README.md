# Veyra

**V2 development** · [Plan](docs/V2_MASTER_PLAN.md) · [Progress and offline checks](docs/V2_PROGRESS.md)

This repository and its state branch are public. Avoid personal notes, private URLs and résumé data
in either branch or Telegram tracking commands. The private profile is local and opt-in.

*Find it early. Apply with intent.* A personal job-alert pipeline: it pulls postings from company ATS feeds
(Workday, Greenhouse, Lever, Ashby, Jibe), Adzuna and alert emails, filters and scores them against
`config/profile.yaml`, and sends one Telegram digest a day.

Status: **M8** – config validation (M0), normalisers (M1), evaluation (M2), the JSONL state store with
4-layer dedupe and a daily JD archive (M3), Greenhouse, Lever and Jibe (M4), Workday for 16 companies (M5),
the Telegram digest (M6), the daily GitHub Actions run with state on branch `veyra-state` (M7), Adzuna
search with a call budget (M8), and the Sunday weekly report with missed-job recall and the applications
funnel (M10), and LinkedIn job-alert emails read over read-only IMAP from the alerts Gmail account (M9;
alerts are parsed from the email alone, LinkedIn pages are never fetched).

## Your two logs (on `main`, edit and push)

- `data/applications.yaml` – one line per step with a job from the digest (the `vy_…` id is in each entry):
  `- {job: vy_3f9a2c01d4, status: applied, date: 2026-09-29}`. Statuses: saved, applied, oa, interview,
  rejected, offer, ignored (+ `ignored_reason: not_relevant|location|seniority|company|other`). A job's latest
  line is its current status. The V1 goal is 10 applications to Veyra-found jobs.
- `data/missed.yaml` – good jobs you found somewhere else:
  `- {url: "https://…", company: Acme, title: ML Engineer, found_on: LinkedIn, date: 2026-09-29}`.
  `veyra check-missed` says whether Veyra saw each one, and if so why it wasn't shown (the reason codes).

Every Sunday the digest is followed by a weekly report: runs and digests sent, new jobs by band, per-source
volume (retrieved · distinct jobs · only-this-source · failed runs), overlap and duplicate/stale rates,
missed-job recall and your application funnel. `veyra report weekly --state-dir .state/state` prints it now.
See `docs/HANDOFF.md` §14 for the milestone plan.

## Daily run (GitHub Actions)

`.github/workflows/veyra.yml` runs every day at 07:17 IST. An external timer (cron-job.org) starts it on
time through the `workflow_dispatch` API; GitHub's own cron, which starts hours late, is the fallback, and
`--once-per-day` makes sure only the first of the two sends a digest (setup: `docs/SCHEDULING.md`). It
checks out branch `veyra-state` into `.state/` (creating it on the very first run), runs
`veyra run --state-dir .state/state --once-per-day`, commits the updated state back to `veyra-state`, and sends
"⚠️ Veyra run failed" to Telegram if anything breaks. State is committed even when the Telegram send
failed; those jobs are sent the next day.

One-time setup:
1. Repo **Settings → Secrets and variables → Actions → New repository secret**: add `TELEGRAM_BOT_TOKEN`
   and `TELEGRAM_CHAT_ID` (the same values as in your `.env`).
2. **Actions → veyra → Run workflow**, tick **baseline**, Run. You get one "Backlog" message; every job on
   the boards today is recorded as seen.
3. From the next morning, the scheduled run sends only new jobs.

Run workflow with **dry run** ticked to see a digest in the log without sending or saving anything, or
with **force** ticked to send again on a day the digest already went out.
GitHub can disable scheduled workflows after 60 days without repository activity. If the daily run ever
stops, re-enable it under **Actions → veyra**.

## Local page and applications tracker (`veyra ui`)

```
veyra ui            # refresh .state/ from branch veyra-state, build site/index.html + site/tracker.csv, open it
veyra ui --no-pull  # use the local copy as it is (offline)
```

One self-contained page on your laptop. No server, no hosting, and it never fetches job sources: the only
network call is `git fetch` of `veyra-state`.

- **Jobs:** every job in the state with search and filters (location, band, age, your status, closed,
  rejected). It opens on the radar preset: Strong + Good, last 7 days, not acted on yet. Click a job for the
  full "why", the posting link and a button that copies its `applied` line for `data/applications.yaml`.
- **Applications:** your log as a tracker: applied date, days since, status, fit, the employer's posting and,
  where one exists, a **Check status** link (Workday candidate home; LinkedIn's "Applied" list). Greenhouse,
  Lever and Jibe have no candidate portal, so their updates come by email. **Download tracker.csv** (also
  written to `site/tracker.csv`) opens in Excel or Google Sheets.

The page is rebuilt each time you run `veyra ui`; `site/` and `.state/` are git-ignored.

## Run locally

Requires Python ≥ 3.12.

```sh
python -m venv .venv
.venv/Scripts/activate            # Windows;  source .venv/bin/activate elsewhere
pip install -e ".[dev]"

veyra validate-config             # checks config/*.yaml
veyra explain tests/fixtures/jobs/01_pune_fresher_aiml.yaml   # full score breakdown of a fixture
veyra explain vy_3f9a2c01d4 --state-dir .state/state         # …or of a stored job (id or posting URL)
veyra run --dry-run                                           # live fetch → digest + health table, writes nothing
veyra run --state-dir .state/state                           # fetch, send the digest to Telegram, save state
veyra run --baseline                                         # first run only: one Backlog message, all jobs marked seen
veyra probe greenhouse:pubmatic                               # one source live; --record saves fixtures
pytest                            # tests (no network)
ruff check . && ruff format --check .
```

Regenerate the company list from the Phase 0 CSV (overwrites hand edits to `companies:`):

```sh
python tools/csv_to_companies.py --write config/sources.yaml
```

## Configuration

See [CONFIGURATION.md](CONFIGURATION.md) – “if I want to change X, edit Y”.

## Secrets

Never committed. Set them as GitHub Secrets for the scheduled workflow, or in a local `.env` (git-ignored):
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `GMAIL_USER`, `GMAIL_APP_PASSWORD`.

### Telegram setup (once)

1. In Telegram, message **@BotFather**, send `/newbot`, pick a name. It replies with a token.
2. `copy .env.example .env` (or `cp`), and put the token after `TELEGRAM_BOT_TOKEN=`.
3. Send any message (e.g. "hi") to your new bot, so it may message you back.
4. `veyra telegram-test --find-chat` prints `TELEGRAM_CHAT_ID=…`; put that line in `.env`.
5. `veyra telegram-test` sends a test message. Then `veyra run --dry-run` shows what the digest would say.

Secrets are read from the environment first, then `.env`. Nothing prints them: errors show `/bot***` instead
of the token.

### Adzuna (optional, M8)

Sign up at <https://developer.adzuna.com/signup> for a free App ID and App Key. Put them in `.env` as
`ADZUNA_APP_ID=` / `ADZUNA_APP_KEY=`, and add the same two names as GitHub repository secrets. Without them
Adzuna is simply shown as "skipped". Calls are counted in `state/adzuna_budget.json` before they are made
(default 40/day, 900/week, 2,300/month – below Adzuna's free limits); dry runs read the count but never add
to it. Adzuna's links carry the App ID in `utm_source`; Veyra strips it before storing or showing a link.
