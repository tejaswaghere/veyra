# Veyra

*Find it early. Apply with intent.* A personal job-alert pipeline: it pulls postings from company ATS feeds
(Workday, Greenhouse, Lever, Jibe), Adzuna and alert emails, filters and scores them against
`config/profile.yaml`, and sends one Telegram digest a day.

Status: **M1** – config schema + validation (M0), pure normalisers for titles, levels, locations, experience,
batch years, skills, salary, dates, company aliases and URLs (M1). See `docs/HANDOFF.md` §14 for the milestone plan.

## Run locally

Requires Python ≥ 3.12.

```sh
python -m venv .venv
.venv/Scripts/activate            # Windows;  source .venv/bin/activate elsewhere
pip install -e ".[dev]"

veyra validate-config             # checks config/*.yaml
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
