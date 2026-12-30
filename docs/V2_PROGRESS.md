# Veyra V2 development log

## Milestone 1 • 29 December 2026

Local development on dev/v2-phase0. No deployment, state migration, public profile edits or ranking changes. Production remains at the earlier behavior. The [master plan](V2_MASTER_PLAN.md) describes the baseline and the next milestones.

### Candidate evidence

The separate [private profile](../CONFIGURATION.md#local-v2-candidate-evidence) now validates sourced facts, academic dates, grade precision, availability, two kinds of experience, skill state, contribution review and preferences. An ignored local V2 profile was prepared from the original draft. The draft and PDF remain untouched. Confirmed skills require explicit confirmation. Resume-only skill mentions stay outside the confirmed set. Unknown durations, grade scales and restrictions remain unknown. No candidate values are included in these notes.

The validator never enables generation. Scheduled matching continues to use public inputs. Before personalized cloud execution, obtain approval for private storage and migration, test access boundaries, redacted logs, backup restore and rollback, and choose how to handle existing public history. The current public tracker and sync path still accept notes. Do not put sensitive details there.

### Operational changes

- Existing run summaries gain optional per-source passed_filter, detail_attempts, detail_texts, http_errors and issue. The latter records one bounded issue category where available. Detail attempts count adapter calls, including a failed attempt. Texts count returned nonblank descriptions that differ from listing text. Neither is a complete-description guarantee. Embedded descriptions on boards without detail calls are outside this metric.
- A failed listing or detail error no longer needs the raw exception text in the run report. Workday exhausted backoff identifies listing versus detail. HTTP 401, 403 or exhausted 429 during detail retrieval stops additional details for that adapter in the current run. No persistent source shutdown or alternate access path was introduced.
- Partial and warning runs no longer advance the health timestamp for a successful fetch. Historical health files can still contain the old timestamp. The diagnostic report reconstructs the last OK date directly from saved runs. An OK result means the adapter completed its configured scope, which may itself be a limited search.
- Daily and sync checkout require populated jobs and runs files. The first daily baseline can initialize only after Git confirms the state branch is absent. This guards transport and empty-file failures. It cannot establish full semantic integrity. The daily schedule and failure alert remain unchanged.

### Reproduce offline

~~~powershell
.venv/Scripts/veyra.exe validate-candidate
.venv/Scripts/veyra.exe validate-config
.venv/Scripts/python.exe tools/source_diagnostics.py --ref ec7f68f --runs 14
.venv/Scripts/python.exe tools/source_diagnostics.py --state-dir .state/state --all
.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider
.venv/Scripts/ruff.exe check .
.venv/Scripts/ruff.exe format --check .
~~~

The diagnostics command defaults to the local origin/veyra-state ref. It performs no fetch. Use a known snapshot when comparing windows. The local .state copy may be older. Status counts use the requested window. ZeroPartial counts consecutive observed partial runs with zero retrievals across the full history, ignoring skipped and absent samples. LastOK uses the same history. Dashes indicate unavailable telemetry. Texts/Calls sums only instrumented runs. Issue describes the most recent attempted run when recorded.

At ec7f68f, Adobe, FIS and Qualys each showed 39 consecutive zero-result partial attempts and Citi showed 38. Historical logs lack the new stage codes, so the cause remains unverified. Investigate authorized endpoints, access status and rate limits before expanding searches. Avoid increasing request volume during an outage.

### Verification and next work

The starting suite had 756 passing tests. After Milestone 1, 791 passed. Ruff lint and format checks passed, as did both validators. Tests cover private value redaction, evidence provenance, planned projects, overlapping dates, availability, denial handling, saved diagnostic fields, historical streaks and the checkout shell with stubbed Git. The existing mocked digest dry run passed. No real GitHub workflow, live employer request or Telegram message was used for this milestone.

Next up is employer retrieval and versioned evidence. Prioritize the affected feeds, preserve the strongest available description and source references, then measure new verified student openings before increasing query volume. Keep the legacy evaluator active while building the shadow evaluator.

## Retrieval and shadow evaluation · 30 December 2026 IST

The opt-in [pilot workflow](../CONFIGURATION.md#local-discovery-and-review-pilot) retrieved 69 postings across Enterpret, CloudSEK, Greenland Investment Management, Wayground and Merkle Science, plus 496 across 19 existing boards. All included description text. Deduplication produced 562 records. The 356 India signals include normalized locations and provider country codes. They do not establish work authorization. The shadow pool retains previous sightings and prioritizes complete descriptions over snippets. Its timestamp records retrieval, not a promise that the listing is still open.

Feed repair remains open. Avalara returned 403, the ZS response lacked usable listing evidence and Adobe returned 429. No access bypass or repeated probing was attempted. Workday changes stop when a requested retry delay exceeds the wait limit and treat missing job lists as failures. Neither this change nor the query rotations demonstrate a live recovery.

The offline evaluator checks source evidence for eligibility, including qualification alternatives, minimum experience in months, education, start windows and expiry. The current India sample has 339 exclusions, 12 discovery cases, five needing checks and zero ready to apply. These are predictions. Clause scope, degree equivalence, skill alternatives and incomplete evidence still require manual validation. No changes to production ranking, delivery or state were made.

## Calibration pending

The first review contains 40 real postings across 17 employers. The planned eight per category were unavailable. There was one AI/data internship by title and six software or graduate candidates under the sampling rules. The remaining slots went to 11 uncertain, 11 adjacent and 11 other filtered postings. Categories are sampling heuristics. The set is deliberately enriched for borderline and student roles. It cannot measure population recall or typical daily precision.

Open the blind review before reading the separate check list if possible. Ratings are reversible until export and can be reloaded. Elapsed time is approximate time to edits and can include idle intervals. Scope records preference intent for later review. Application outcomes remain separate. No preference changes are automatic. Review disagreements before tuning. Keep at least 14 later shadow mornings separate for paired validation. Deployment, private hosting and resume generation remain gated.

## First calibration replay · 30 December 2026 IST

The first 40 decisions were validated against their snapshot. Later clarifications are stored separately. The [offline comparison](../CONFIGURATION.md#private-shadow-ordering) reports both interpretations. No individual decisions, private metrics or employer-specific preferences are stored here.

Corrected undergraduate degree parsing, college wording, team biographies mistaken for required experience, heading transitions after company descriptions, optional skill sections and evidence flags for prior work. AI responsibility detection now looks for candidate actions and distinguishes routine tool usage and company marketing. The first ranker uses ordered criteria, including mandatory skill evidence, reviewed project overlap, location, potential conversion, dates and freshness. Pay and company-specific weighting remain incomplete. Discovery candidates stay available for inspection without filling empty digest slots.

This cohort informed the rules and is unsuitable as independent validation. Keep this policy fixed for prospective comparison, review lost opportunities and distinguish ranking from actual delivery. Next gates are 14 later paired mornings, private execution approval before scheduling or migration, manual review of project attribution before résumé generation and continued checks of failed employer feeds. No automated application, delivery or learning from free text.

## Private delivery and outcome pilot · 30 December 2026 IST

The [local morning workflow](../CONFIGURATION.md#local-morning-brief-and-trial) creates a searchable HTML brief, escaped Telegram text preview, spreadsheet-safe CSV for non-excluded jobs and a full decision audit. It separates first-choice and verification slots, retains a secondary list, names potential résumé evidence and lets the user log outcomes, notes, résumé versions and corrections locally. It checks configured monthly internship preferences and work mode. Related evidence is an invitation to review a claim at application time. A topic overlap does not establish proficiency, and planned work is omitted.

The transport-independent receipt prototype records the visible job IDs per part, rejects changed retry plans and treats ambiguous acknowledgements as pending. It has only run with test transports. The live bot, cloud state and command handlers are unchanged by this pilot. The interactive page uses local exports. Private SQLite files hold transactional event imports or isolated transport receipts. They are not encrypted. No outcomes are inferred from ratings or link clicks.

The prospective replay freezes a pair per India date and provides a blind review of the union. The comparison baseline approximates V1 ordering on the shared pool. It does not reconstruct actual Telegram exposure. The pilot requires health metadata for future frozen days, does not infer closures from absent jobs and leaves missing ratings unknown. The first calibration date is excluded from the independent count. Test simulations exercise repeated jobs and an empty day. Future observations must come from actual collection. The weekly report covers observed sources and action timing. It cannot establish market recall or a causal improvement in conversion.

Before a live rollout, evaluate subsequent days, validate the receipt adapter and recovery with authorized private storage, and approve the release separately. Generated résumés remain disabled pending approved evidence. No paid services or additional runtime dependencies were introduced.

## First prospective day and independent discovery · 31 December 2026 IST

All 24 comparison feeds returned clean health data. The run contained 565 observations, 562 distinct records and 357 India signals. This is the first prospective day after calibration. Duplicate suppression produced an empty new shortlist. An empty day does not establish relevance precision. The independent review export covers the union of the two lists. The comparison still needs additional days and explicit judgments.

A separate collection used eight more employer boards, 292 observations, 290 records and 122 India signals. The [combined private view](../CONFIGURATION.md#one-local-day-and-exploratory-discovery) can show older leads without sending repeat notifications. It provides distinct graduate-program and skills views, tracks local outcomes and keeps source snapshots separate. It surfaces work examples across roles and projects. The experimental parser checks optional headings, field-of-study lists, and experience requirements after company overviews. Comparisons retain their original parser settings. No new production source or schedule is enabled.

The local runner reuses complete cohorts and recognizes interrupted files. A second offline run left the frozen comparison and prior ratings unchanged. The suite reached 889 passing tests, both validators passed, and Ruff checks passed. The client script was exercised using a simulated DOM, including search, activity and undo. No real send or application was attempted.
