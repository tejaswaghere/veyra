# Veyra

*Find it early. Apply with intent.* A personal job-alert pipeline: it pulls postings from company ATS feeds
(Workday, Greenhouse, Lever, Jibe), Adzuna and alert emails, filters and scores them against
`config/profile.yaml`, and sends one Telegram digest a day.

Status: **M4** – config validation (M0), normalisers (M1), evaluation (M2), the JSONL state store with
4-layer dedupe and a daily JD archive (M3), and the source layer: polite `HttpClient`, Greenhouse, Lever and
Jibe adapters, broad filter, isolated runner with per-source health, and `veyra run --dry-run` (M4).
See `docs/HANDOFF.md` §14 for the milestone plan.

## Run locally

Requires Python ≥ 3.12.

```sh
python -m venv .venv
.venv/Scripts/activate            # Windows;  source .venv/bin/activate elsewhere
pip install -e ".[dev]"

veyra validate-config             # checks config/*.yaml
veyra explain tests/fixtures/jobs/01_pune_fresher_aiml.yaml   # full score breakdown of a fixture
veyra explain vy_3f9a2c01d4 --state-dir .state/state         # …or of a stored job (id or posting URL)
veyra run --dry-run --sources greenhouse,lever,jibe           # live fetch → digest on stdout, writes nothing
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
