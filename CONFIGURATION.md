# Veyra configuration (v1)

## Local V2 candidate evidence

The optional private profile lives at `.private/candidate.yaml` on the development branch. Run
`veyra validate-candidate` locally or use `--file PATH` for a protected file outside the checkout.
The command reports only the result, error count and known section names. Public validation, discovery,
delivery and scoring do not load this profile. The original PDF and initial draft remain separate.
Ignore patterns reduce accidental commits. They do not encrypt files or prevent forced staging.
Keep private files out of both branches, CI logs, fixtures, issue reports and uploaded artifacts.

The schema is [CandidateProfile](src/veyra/candidate.py). Use version 2, ISO date `as_of`, and
`approved_for_generation: false`. YAML keys must be unique. Unknown fields fail validation. Use null
for unknown optional facts, including zero-sensitive fields such as experience months and backlogs.
Quote year-month values as YYYY-MM. Enter grades as numbers on the original scale without rounding.

| Field | Meaning |
|---|---|
| sources | Map short evidence IDs to private descriptions. Every source reference must resolve. |
| education | Institution, degree, branch, start and expected graduation. A grade needs grade_source. The scale, semesters, coursework, backlogs and enrolment are separate. |
| availability | Keep internship start, duration, full-time and onsite availability, college declaration, return to study and regular employment start separate. |
| employment | Map stable IDs to internship or professional entries. Keep individual claims under distinct IDs. Overlapping ranges never imply a duration. Explicit internship_months or professional_months at the top level require months_source. |
| skills | Map unique names to verified, familiar, learning, desired, absent or unknown. Optional proficiency is basic, intermediate or advanced. Only confirmed verified skills enter the confirmed set. |
| projects | Each ID has name, status and evidence. Add description, repository, contributions and questions as available. Planned, ongoing or unconfirmed projects cannot supply completed-project claims. |
| certifications and achievements | Optional maps of evidence-backed claims. |
| preferences | Ordered primary, adjacent and backup domains, responsibilities, technologies, locations, annual salary, monthly stipend, PPO flexibility, unpaid policy, relocation, service bond and dealbreakers. A target is separate from a hard floor. |

Evidence objects use `source` plus `review` (unconfirmed, reported or confirmed). Claims also hold
`text` and optionally `technologies`. Project and claim must both be confirmed for a contribution
to qualify. This verifies the declared evidence structure only. Human review is still necessary.
See the [synthetic examples](tests/unit/test_candidate.py) and [milestone notes](docs/V2_PROGRESS.md).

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

## Local discovery and review pilot

Run from the repository root with the project environment active. The daily runner does not load `config/pilot.yaml`. Preview student queries and employer boards offline with `python tools/collect_pilot.py`. Four Adzuna student slots rotate by India date within the existing query count. One Workday early-career term rotates. The pilot sets `sources.adzuna.verification_reserve` to 20. The ordinary default is zero. With verification enabled and candidates queued, discovery stops when remaining calls reach the smaller of the reserve and verification limit. No extra calls are allocated.

Only `--collect` requests live employer data. Use it alone for the five pilot boards, or with `--existing` for the configured Greenhouse, Lever and Ashby boards. This collector skips Workday and Adzuna. It writes UTC-named JSONL under `.private/pilot/`. Partial retrievals are evidence of sightings only. Never infer closure from absence here.

Run `python tools/calibrate.py --day YYYY-MM-DD` offline using an India date. Without a date it uses the newest snapshot day. It rewrites `.private/review.html` and `.private/checks.html`. Save any in-progress ratings before rebuilding. Keep the date, snapshots, code and configuration fixed while collecting feedback. Open the review file in a browser, choose a rating, optionally add context and export before closing. Use **Load export** to resume. Store the download privately. No cloud sync, application or preference update occurs.

Run `python tools/calibrate.py --day YYYY-MM-DD --labels .private/veyra-ratings.jsonl` for aggregate intent by shadow lane. Unknown keys and duplicates fail. Only explicit ratings count. These are calibration observations, separate from historical digest replay. Do not publish HTML, raw snapshots or exports. Git ignore rules are not encryption.

## Private shadow ordering

Run `python tools/shadow_review.py --day YYYY-MM-DD` for an offline snapshot preview, or use `python tools/shadow_review.py --labels .private/veyra-ratings.jsonl --context .private/review-context.json` to evaluate a rated pool. The optional context is a JSON object containing the original run_at and a decisions array. Each decision references a distinct rated job ID in job and a revised intent in interest. It never edits the export. Omit the context for the raw benchmark.

Outputs under `.private/shadow/<UTC stamp>/` include a private review.json audit and shortlist.html. Replaying the same stamp replaces those two derived files. A dated replay is historical. Check employer availability before use. The scoring step takes posting and profile evidence only. The snapshot timestamp and job IDs recover the original rated cohort even if sampling changes. No future rows enter that replay. Profile facts reflect the current local profile.

The benchmark compares V1 digest ordering above the below band with all non-excluded shadow candidates in the rated subset. Discovery is included for ranking evaluation only. Rejected positives remain in recall and ideal DCG denominators. Precision requires enough positions. Unrated jobs are omitted from the benchmark. The separately reported shortlist is selected over the entire India pool and allows at most ten jobs including at most two verification slots. An empty result is valid.

## Local morning brief and trial

Use the project virtual environment from the repository root. These commands are separate from production. The trial writes only to ignored local storage. No Telegram credentials, private hosted repository or paid model are needed.

- `python tools/collect_pilot.py --all-boards` previews the combined list offline. Adding `--collect` reads the public boards and writes an accompanying health file. Avoid repeating requests after a denial or a rate limit.
- `python tools/shadow_review.py --day YYYY-MM-DD` rebuilds a local preview. Each UTC snapshot folder under `.private/shadow/` includes `morning.html`, `telegram-preview.txt`, `opportunities.csv` and `review.json`. The text shows Telegram HTML markup. The CSV includes secondary roles. Open the HTML locally in a browser for search, evidence and activity. The snapshot may contain closed roles.
- Add `--freeze` on a new, fully collected day to lock a single pair of ordered lists under `.private/trial/`. The comparison checks collection manifests, including zero-result boards, before counting new unlabeled mornings. Calibration runs with `--labels` are flagged separately. Do not supply those labels for a new morning. A frozen day cannot be replaced by a different selection, and historical backfill is disabled. A previous check can return after promotion to Apply first. Frozen preview history is separate from confirmed message delivery.
- When either list contains new jobs, a prospective freeze also writes `paired-review.html` with a shuffled union of both lists. Store its export as `.private/trial/YYYY-MM-DD-ratings.jsonl` using the India date. Replaying without `--freeze` refreshes `weekly.json`. Missing ratings remain unknown. This daily review is optional.
- Record an action only after it occurs. In the local brief choose **Log activity**, select the action and **Record**. Applied entries accept an optional résumé version. **Undo last** reverses the last action for that job. **Export activity** downloads edits since opening the page. Keep this file private. Run `python tools/shadow_review.py --import-events .private/veyra-outcomes.jsonl` after placing the download there. Reopen the rebuilt page to see imported history. Reimporting an identical export is safe. Unknown jobs, conflicting IDs or invalid undo targets fail. A browser download alone does not update the private database.
- Activity is stored in `.private/outcomes.sqlite3`. The brief suppresses handled IDs from data/applications.yaml without writing back to it. It does not sync with Telegram. Activity also shows jobs from earlier private snapshots when their audit files are available. The private weekly file attributes jobs to the first source seen in a frozen India pool and counts explicit actions recorded for that weekly discovery cohort. It measures time to logging, which can differ from submission time. It includes private notes. Compare cohorts at similar ages.

The transport receipt code is isolated from the running sender. It expects one database per recipient and transport, a fixed batch plan and positive remote acknowledgement IDs. After a crash or ambiguous failure, reconcile the affected part before retrying. A successful CSV alone cannot mark jobs notified. A receipt confirms transport acceptance only. Never copy an outcome database, trial record, HTML preview or feedback export into the public state branch.

## One local day and exploratory discovery

From the project root in the virtual environment, `python tools/private_day.py` reuses today's local files. It can freeze the first complete observation for the day. With `--collect` it also fetches missing cohorts from public employer endpoints. The command never installs a schedule. It skips collection for an existing run, preserves partial files and avoids automatic retries after an interruption. Review reported errors and the collection manifests before considering any retry. Calendar boundaries are India time. To replay historical material use the dated tools below.

- The 24-board comparison continues with the existing parser and daily limits. Its exports stay under `.private/shadow/`. Frozen comparisons are stored under `.private/trial/`.
- `config/discovery.yaml` adds eight exploratory boards. Use `python tools/collect_pilot.py --discovery` to inspect the list offline. Add `--collect` only to retrieve the boards. Snapshots and per-board health go under `.private/discovery/`. The file is separate from the comparison and production configuration.
- `python tools/opportunities.py --day YYYY-MM-DD` combines both same-day pools for private browsing. Use `--import-events .private/veyra-outcomes.jsonl` to import explicit activity. The command updates the dated folder under `.private/opportunities/` and the latest `.private/opportunities.html` when appropriate. Historical replays use the current profile. No feedback records are submitted to the employer.
- The combined page includes still-listed leads and a separate programs view. It uses experimental section and skill rules across both pools. Jobs over 90 days old are flagged for a freshness check, without assuming closure. This age threshold is a review heuristic. The brief may differ from the comparative trial and the live digest.
- The skills view counts distinct terms per role from requirement text. It focuses on plausible early-career roles with no known exclusion or substantial timing, scope or experience warning. Terms lacking explicit confirmation are review prompts. A mention may be an alternative. Do not treat counts as proof of a skills deficit or as hiring probabilities.

Keep the activity export, combined page and derived files private. A current browser tab is a static snapshot. Reopen after importing activity. No local job should be submitted automatically.
