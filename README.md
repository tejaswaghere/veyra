# Veyra

*Find it early. Apply with intent.* A personal job-alert pipeline: it pulls postings from company ATS feeds
(Workday, Greenhouse, Lever, Jibe), Adzuna and alert emails, filters and scores them against
`config/profile.yaml`, and sends one Telegram digest a day.

Status: **M6** – config validation (M0), normalisers (M1), evaluation (M2), the JSONL state store with
4-layer dedupe and a daily JD archive (M3), Greenhouse, Lever and Jibe (M4), Workday for 16 companies (M5),
and the Telegram digest: HTML messages, CSV attachment, daily heartbeat, Sunday weekly stub, and a real
`veyra run` that sends and saves state (M6). See `docs/HANDOFF.md` §14 for the milestone plan.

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
