# Veyra configuration (v1)

All behaviour is driven by three YAML files in `config/`. Run `veyra validate-config` after every edit.
Unknown keys are errors. Secrets never go in these files (see [Secrets](#secrets)).

Schema source of truth: `src/veyra/config/models.py`. **Any schema change updates this file in the same commit.**

## If I want to change X, edit Y

| I want to… | File | Key |
|---|---|---|
| Change my graduation year / batch | `profile.yaml` | `candidate.batch_year`, `candidate.graduation` |
| Say when I can join full-time / start an internship | `profile.yaml` | `candidate.available_fulltime_from`, `candidate.internship_available_from` |
| Stop seeing internships | `profile.yaml` | `candidate.open_to_internships` |
| Add a title keyword to a role tier | `profile.yaml` | `roles.primary` / `adjacent` / `backup` / `ambiguous` (regex allowed) |
| Hide analyst/BI roles | `profile.yaml` | `roles.include_backup_roles: false` |
| Add a skill I have | `profile.yaml` | `skills.core` (weight 2) or `skills.other` (weight 1) |
| Track a skill I'm missing ("△ gap") | `profile.yaml` | `skills.watch` |
| Teach Veyra another spelling of a skill | `profile.yaml` | `skills.aliases.<skill>` (regex; skill must be in core/other/watch) |
| Keep graduate/apprentice/campus programme titles that name no role | `profile.yaml` | `roles.programme` (matched on the raw title → ambiguous tier) |
| Change the experience I'm targeting | `profile.yaml` | `experience.target_max_years` |
| Change when "N years required" becomes a hard reject | `profile.yaml` | `experience.hard_reject_required_min_years` |
| Change when "N years preferred" sends a job to Review | `profile.yaml` | `experience.review_preferred_min_years` |
| Add a city/area to a location tier | `profile.yaml` | `locations.tiers.<n>.match` |
| Change how much a city is preferred | `profile.yaml` | `locations.tiers.<n>.bonus` (must not increase with tier number) |
| Keep jobs outside India | `profile.yaml` | `locations.reject_outside_india: false` |
| Change salary thresholds / bonuses | `profile.yaml` | `salary.minimum_preference`, `strong_preference`, `bonus_at_*` |
| Turn salary scoring off | `profile.yaml` | `salary.enabled: false` |
| Add a seniority word that should reject | `rules.yaml` | `gates.seniority_reject` |
| Add an entry-level title marker | `rules.yaml` | `gates.entry_level_title_tokens` |
| Reject another non-technical title | `rules.yaml` | `gates.non_technical_reject` |
| Reject another off-target engineering field | `rules.yaml` | `gates.off_target_technical_reject` |
| Change level ladders (I/II/III, MTS, bank titles) | `rules.yaml` | `gates.level_ladders.*` |
| Treat another bank's titles with the bank ladder | `rules.yaml` | `gates.level_ladders.bank.companies` (must be company ids from `sources.yaml`) |
| Change "preferred" / "required" / fresher wording | `rules.yaml` | `gates.experience.*_markers` |
| Change fit points (role / experience / skills) | `rules.yaml` | `fit.role_points`, `fit.experience_points`, `fit.skills` |
| Change preference caps, PPO bonus, immediate-joiner penalty | `rules.yaml` | `preference.*` |
| Change freshness windows or their rank adjustments | `rules.yaml` | `urgency.hours`, `urgency.adjust` |
| Change the Strong / Good / Review cut-offs | `rules.yaml` | `bands.strong` / `good` / `review` |
| Let snippet-only jobs with no experience wording be Strong | `rules.yaml` | `bands.unverified_experience_max: strong` (default `good`) |
| Rank purely by score instead of band first | `rules.yaml` | `ordering: rank` |
| Show more or fewer jobs in the digest | `rules.yaml` | `digest.top_n`, `compact_good_max`, `review_max` |
| Stop the CSV attachment / empty-day heartbeat | `rules.yaml` | `digest.attach_csv`, `digest.send_when_empty` |
| Change the digest timezone | `rules.yaml` | `digest.timezone` (IANA name) |
| Turn a whole source kind on/off | `sources.yaml` | `sources.<kind>.enabled` |
| Slow down / speed up HTTP | `sources.yaml` | `http.per_host_min_interval_seconds` (≥ 1.0), `timeout_seconds`, `max_retries` |
| Change Workday paging / detail-fetch budget | `sources.yaml` | `sources.workday.*` (`page_size` ≤ 20) |
| Search Workday `mode: search` companies for programmes | `sources.yaml` | `sources.workday.early_career_search_texts`, `early_career_max_pages` |
| Change Adzuna queries, cities or call budget | `sources.yaml` | `sources.adzuna.what`, `where`, `budget` |
| Check Adzuna's full ads for "N years" (→ review) | `sources.yaml` | `sources.adzuna.experience_check` (`enabled`, `years`, `max_pages_per_phrase`, `max_calls`) |
| Change which LinkedIn alert senders are parsed | `sources.yaml` | `sources.email_alerts.parsers.linkedin.senders` |
| Add a company | `sources.yaml` | append to `companies` (see below) |
| Find startups with public job boards | – | `python tools/discover_startups.py` (prints entries to paste) |
| Stop a company without deleting it | `sources.yaml` | `companies[].enabled: false` |
| Prefer a company more | `sources.yaml` | `companies[].boost` (0–3; category is never scored) |
| Match another spelling of a company name | `sources.yaml` | `companies[].aliases` |
| Search a big Workday tenant by keyword instead of listing everything | `sources.yaml` | `companies[].source.mode: search` + `search_texts` |
| Change my schedule | `.github/workflows/veyra.yml` | `on.schedule.cron` (arrives in M7) |

## Company entries

```yaml
- id: redhat                 # unique lowercase slug (a-z, 0-9, hyphens); used in state and bank ladder
  name: Red Hat
  aliases: [red hat, redhat, red hat india]
  category: product          # label for reports only – never scored
  boost: 1                   # 0..3, your explicit preference
  enabled: true
  source: {type: workday, host: redhat.wd5.myworkdayjobs.com, tenant: redhat, site: jobs, mode: full}
```

`source.type` is one of:

| type | required fields |
|---|---|
| `workday` | `host`, `tenant`, `site`, `mode: full\|search`; `search` also needs non-empty `search_texts` |
| `greenhouse` | `board` |
| `lever` | `site` |
| `ashby` | `org` (the slug in `jobs.ashbyhq.com/<org>`) |
| `jibe` | `base` (e.g. `https://jobs.zs.com`) |
| `none` | – (watchlist only: recognised in Adzuna / alert-email results) |

The initial block was generated with `python tools/csv_to_companies.py --write config/sources.yaml` from
`docs/companies_validated.csv`. It is now hand-maintained: re-running `--write` overwrites hand edits.
Generator defaults: boost = 1 for P1 companies, 0 otherwise, +1 for large-India-GCC employers with internal
mobility (Mastercard, Barclays, Deutsche Bank, Citi, NVIDIA, CrowdStrike, VOIS); Cohesity is disabled until its
Workday site is confirmed (M5).

## Validation rules (`veyra validate-config`)

- Unknown keys are errors; YAML syntax errors show file and line; errors from all files are reported together.
- `fit.role_points`: `primary > adjacent > backup` and `ambiguous ≤ ambiguous_with_skill_evidence ≤ adjacent`.
- `fit.role_points.primary + max(fit.experience_points) + fit.skills.max_points == 100`.
- `bands.strong > bands.good > bands.review`, all in 0..100.
- `-20 ≤ preference.cap_min < 0 < preference.cap_max ≤ 20`.
- `salary.mode == preference`, `salary.use_estimated == false`, `strong_preference ≥ minimum_preference`.
- Location tier bonuses are non-increasing by tier; `remote_india_tier` / `remote_unscoped_tier` exist.
- Company `boost` in 0..3; company `id`s are unique slugs.
- Workday entries have `host`/`tenant`/`site`; `mode: search` requires non-empty `search_texts`.
- Every regex compiles (roles, skill aliases, location matches, all gate/marker lists, ladder keys).
- No secret-like keys anywhere: any key with a `_`/`-`-separated segment `token`, `password`, `passwd`, `key`,
  `secret` (or `api…` forms) is rejected. Plural `…_tokens` lists of title words are allowed.
- Extra sanity checks: `hard_reject_required_min_years` and `review_preferred_min_years` > `target_max_years`; `urgency.hours` high < medium < low;
  Adzuna budget per_day ≤ per_week ≤ per_month; Workday `page_size` ≤ 20; `per_host_min_interval_seconds` ≥ 1;
  `digest.timezone` is a real IANA zone; `skills.aliases` only name known skills; bank-ladder companies exist
  in `sources.yaml`.

## Secrets

Set as GitHub Secrets (or a local, uncommitted `.env`): `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`,
`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `GMAIL_USER`, `GMAIL_APP_PASSWORD`.
