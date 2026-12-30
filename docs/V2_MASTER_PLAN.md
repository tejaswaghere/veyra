# Veyra V2 • Phase 0 audit, architecture and delivery plan

29 December 2026 • code 693d2a2 • state ec7f68f • local branch dev/v2-phase0

**Decision. Recover employer evidence and isolate personal data first.** Keep the existing morning run while a separate evaluator learns to abstain. Optimize for distinct jobs worth applying to each week, with eligibility errors, time spent, submissions and outcomes visible alongside.

[Research, source checks and cost model](V2_RESEARCH.md)

## What changed since October

The public main tip still matched local main. The state branch advanced from e5a7248 to ec7f68f, with 93 saved run rows including baseline. The latest start was 07:35:51 IST, about 19 minutes after the intended trigger. A successful send flag cannot establish receipt or punctuality. The local .state directory is a separate stale copy. These measurements read Git objects without checking out state.

| Window and ordering | Strong + Good pool | Top slots | Apparently full | Partial | Missing | Early-career signal | Both full and signal |
|---|---:|---:|---:|---:|---:|---:|---:|
| Sep 29–Oct 17, saved | 626 | 190 | 11 | 122 | 57 | 29 | 2 |
| Same 19 runs, evidence first | 626 | 190 | 38 | 104 | 48 | 39 | 4 |
| Dec 16–29, saved | 240 | 130 | 0 | 65 | 65 | 17 | 0 |
| Same 14 runs, evidence first | 240 | 130 | 1 | 67 | 62 | 23 | 0 |

The old counts reproduce. Only 81 of the earlier 626 evaluations share the current config hash, versus all 240 in December. Three runs in each period had zero signals in the pool. December 28 and 29 each had only five Strong or Good options. December 29 had one Strong with no description, four Good with incomplete evidence and ten Review.

These are reconstructed orders using saved evaluations, current ordering and up to ten slots per run. A signal is minimum zero, internship status or early-career title wording. Full means neither missing nor partial flag. Neither proxy certifies eligibility. The trial sorts by signal, then full flag, then preserves order. Restricting to the saved pool misses filtered roles. Review, reject, pre-filter losses and actual message visibility need separate evaluation. Never use today's evaluation as yesterday's label. Of 572 notification marks across the last 14 runs, 413 records had a later evaluation by December 29.

### Source reliability is limiting selection

| Measure | Sep 29–Oct 17 | Dec 16–29 |
|---|---:|---:|
| Workday OK / tenant runs | 270 / 304 | 26 / 224 |
| Workday partial | 8 | 179 |
| Workday retrieved, including repeat listings | 31,768 | 1,868 |
| Workday new non-rejects | 335 | 20 |
| Jibe failed / tenant runs | 0 / 38 | 26 / 28 |
| Strong + Good with first source Adzuna or email | 568 / 626 | 239 / 240 |

Different window lengths, source availability and hiring cycles limit comparisons. Greenhouse, Lever and Ashby all reported OK across 266 December tenant runs, but contributed just one new non-reject in total. Inspect actual board turnover, filtering and role mix before attributing this to adapter failure. The 27 watchlist-only companies have no dedicated adapter. The September CSV has 48 rows and should never regenerate the 64 hand-maintained entries unattended.

December 29 had 22 OK, 14 partial and three failed sources. All 14 partial Workday tenants returned zero listings. Salesforce returned 29. Arctera had 14 consecutive failures, Avalara 15 and ZS 12. Stored errors indicate HTTP 401 for Arctera and 403 for Avalara. Respect denials. Workday's listing backoff path is consistent with partial zero results, but the stored counters do not prove the specific cause. Record safe stage and status codes before diagnosing further. Health currently resets failure streaks and advances last success on partial runs. Track last complete success, detail attempts versus successes and consecutive partial-zero separately.

At the tip, 11,771 active-store records include 11,579 marked open. 6,355 open records were last seen before November 29. This measures staleness, not closure. Of 63 records with multiple source references, none span different source kinds. Probable duplicate links are separate records. This is weak evidence for relying on exact cross-source enrichment today.

## Code findings

**Preserve** typed YAML validation, dependency injection, per-host pacing, isolated parallel fetch, fixture-based adapters, explicit gate reasons, salary and preference invariants, stable IDs, archive and atomic state writes, once-per-day guard, escaped Telegram output, offline dashboard and missed-job tracking. Preserve the 31 golden YAML cases, adapter recordings, invariant tests and snapshots. Python 3.12.10, editable .venv, pytest 9.1.1 and Ruff 0.16.8 passed the original 737 tests, validation and format/lint checks. No production dependencies changed.

| Area | Verified behavior and consequence |
|---|---|
| Normalization and fit | Title tier wins before responsibilities. An empty AI Engineer gets 50 + 14 + 12 = 76 Good. Partial text gets a 12-point floor. Unverified experience caps only the unstated bucket. An internship can still be Strong with no text. Skills scan title and entire JD, with watch hits treated as gaps regardless of obligation. |
| Requirements | Experience picks one lowest mandatory minimum. Four years overall plus one Python becomes one. Months and YOE can disappear. Prior internship wording earns fresher credit. The years abbreviation catches a health benefit. There were 87 records with that evidence phrase in October and 64 in the latest store, 63 of those rejected. Other independent blockers may apply. |
| Timing | Batch and immediate markers read only the JD. Immediate availability is a soft full-time penalty and ignored for internships. Candidate start dates and internship opt-in are schema fields without corresponding enforcement. Deadline parsing flags approaching dates but does not exclude yesterday's deadline. |
| Historical examples | Confirmed the AI video internship at rank 1, CloudSEK at 32, Hevo at 39 with 0–1 years and REST evidence, and Accenture at 97 fit with master's/MBA wording. No current opening or personal eligibility implied. |
| Discovery | Workday enriches early-career titles first within a 25-detail cap, but a stored hash can prevent refresh. Adzuna phrase checks cover 3/5/7/10 years only, with budget left after pagination. LinkedIn alerts are email-only. Broad filtering discards unseen examples and always filters known foreign locations even when the downstream preference is disabled. |
| Dedupe and history | Exact source, URL, employer requisition and identity lookups precede fuzzy links. URL can win before conflicting IDs are checked. A missing JD is guarded, but a snippet can replace a complete rejection and reopen selection. Only changed accept/review text is archived. Same-day archives keep the first text per ID, so a later hash may have no matching document. |
| Delivery | CLI passes all selected and suppressed records to deliver before the CSV send. Renderer shows eight detailed, five additional Good and up to five Review summaries. Extra Strong rows cannot enter compact Good. A successful message can mark unseen rows even if CSV fails. Retry after a partially successful message sequence or failed state push can repeat messages. |
| Operations | Daily and manual sync share concurrency. The separate sync workflow is dispatch-only, so a two-hour schedule requires an external trigger not verified here. The daily workflow treats every state fetch failure like initial setup. Fail closed on transport problems to avoid sending from empty history. Workflow dry-run can still contact sources, consume quota, print digest data and trigger a failure alert. |
| Analytics | Stored bands count ingestions, potentially counting a record twice. Health eligible includes review. A weekly funnel, source counts, missed checks and static dashboard already exist. The four tracked application entries and empty missed log cannot measure preference precision, unbiased recall or source conversion. |

## Privacy boundary before deployment

The older Phase 0 report assumed a private repository. A state branch in this public repository is public too. The tracked application log includes a note field. The state tree contains postings, compressed descriptions, archived jobs, health, budget and Telegram polling metadata. No actions.jsonl was found in the fetched state history. The sync path can commit future notes, actions and missed URLs through broad state staging. Avoid writing private feedback to either branch. Keep local site exports private. Public logs and old clones need separate consideration under [GitHub's guidance](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository).

1. Immediately use ignored local storage on D for drafts and labels. Ignore rules reduce accidents but do not encrypt files, protect against force-add or carry across every branch. Keep a private backup outside the checkout with access control before routine use. No résumé or grade belongs in tests, public prompts, reports or public workflow artifacts.
2. Before enabling personalized automation, obtain approval for a separate private operational repository or equivalent restricted store. Keep public source and synthetic fixtures separate. Run reviewed, pinned code in the private context with minimal credentials. Restrict events, logs, caches and artifacts. Use allowlisted paths and stage only expected data. Never expose private secrets to untrusted PR code.
3. Dry-run migration on synthetic data, test restore and retention, reconcile IDs and counts, then seek explicit cutover approval. Audit historical exposure independently. No removal, history rewrite, visibility change or state migration occurred.
4. Validate output links against permitted protocols, neutralize spreadsheet formulas in both CSV exporters, sanitize source errors and enforce credential redaction. Test with sentinel values and hostile descriptions. Reject any plan that requires submitting a résumé to a third party without permission.

## Architecture and milestones

Keep a modular Python process. Store versioned records in JSONL with typed models. Make fetch, normalization, evidence extraction, candidate comparison, selection, rendering and delivery independently replayable. The public fallback can rank public role signals, with private evaluation reserved for the trusted context. No always-on laptop dependency for discovery.

| Order and prerequisites | Deliverable | Exit criteria |
|---|---|---|
| 0 • complete audit | Current and historic replay, isolated draft profile, failure characterizations, source and privacy review | Historical counts reproduced, recent data compared, no live writes or changed production behavior |
| 1 • privacy and evidence, after 0 | Private profile schema, validation, source diagnostics, fail-safe state load and consented storage design | Synthetic privacy tests, no personal outputs in public CI, unknowns preserved, denied sources pause safely, failed state read sends nothing |
| 2 • retrieval and versioning, after diagnostics | Repair permitted feeds, pilot two boards, rotate student queries, preserve original sightings and timestamped documents | Recorded sanitized fixtures, quota tests, distinct requisitions preserved, no silent evidence downgrade, successful re-evaluation and documented failure reasons |
| 3 • eligibility, after profile contract | Versioned requirement clauses and candidate comparisons behind an offline flag | All known blocker fixtures pass, alternatives and preferred clauses work, benefits excluded, expired jobs excluded, every material verdict has traceable evidence |
| 4 • calibration and selection, after 2–3 | Private review set and same-pool shadow ranker | 30–50 real decisions, held-out later mornings, zero known Apply first conflicts, no lost reviewed useful jobs without adjudication |
| 5 • delivery and outcome ledger, after 4 | Up to ten total, at most two Check first initially, stable IDs and per-message receipts | Empty heartbeat, length splitting, CSV-only, suppression, partial-send, idempotent retry and enrichment promotion tests. Retain existing commands and weekly reporting |
| 6 • résumé pilot, after approved evidence and eligible jobs | Reviewed local YAML, tailored selectable PDF, diff, evidence map and version hash | Every factual change traceable, no invented claims, links and extracted text checked, visual review passes, original unchanged, approval required before use |
| 7 • optional learning, after outcome history | Source funnel, skill gaps, chronological model comparisons and optional inference | Show denominators and uncertainty. Deploy only a reproducible quality gain within measured runtime, privacy and spend limits |

### Contracts and experiments

- **Profile.** Record source, review state and effective dates per fact. Separate internships from paid regular employment and compute non-overlapping months only with adequate dates. Keep education, grade scale, backlogs, enrolment, degree completion and availability independent. Distinguish verified, familiar, learning, desired, absent and unknown skills. Project status, contribution, metric scope, repository, permission, coursework and certifications require explicit review. Keep pay, location, work mode, PPO, duration and bond preferences configurable. No automatic promotion from watch lists.
- **Sighting and evidence.** Preserve original source, employer alias, normalized ID, canonical URL, title, location, publication time and first/last seen. Prefer matching employer plus exact requisition or unambiguous canonical posting with no ID conflict. Use title, city and date agreement for candidates only. Record content hash, section spans, source authority, completeness, last verified, deadline, missing fields and failure. Refresh material changes and stale shortlisted records. Retain every version needed to reproduce a decision, subject to permitted retention. A new authoritative closure overrides old text. Permit one promotion per material change.
- **Discovery experiment.** Rotate existing Adzuna slots across ML, AI, GenAI, data science, CV, NLP and research interns, Python/SDE/backend interns, graduate/associate/SWE I, 2027 batch, apprentice and fresher terms. Include Pune, Mumbai, Bengaluru and an India-wide trial if supported. Reserve verification calls. Do not simply append all queries. Only after Workday recovery, test intern/internship on seven search tenants with strict budgets. Compare unique verified student leads per call over two weeks. Keep 07:17 IST. Consider one extra collection-only run on healthy sources when missed opportunities justify it, with shared daily budgets, no notification marks and no accelerated closure inference.
- **Requirements.** Keep text spans, section, units, scope, polarity, strength and alternative path per clause. Evaluate all mandatory clauses in each path and accept any fully satisfied path. Separate skill tenure, total professional months, internships and projects. Compare minimums and maximums, negation, degree/branch/college, batch, grade, enrolment, return-to-study, declaration, start/end, work mode, location, bond, employment type and expiry. Never treat willingness to learn as present proficiency. Route ambiguous wording to review. Use eligible, likely eligible, needs verification, ineligible and insufficient information.
- **Rank.** First exclude confirmed conflicts. Apply first needs sufficient description, relevant technical work, affirmative early-career evidence and no material unresolved condition. Check first names an actionable uncertainty. Retain promising snippets for enrichment. Compare required coverage, verified work and domain ahead of preferred skills, location and pay. Keep evidence confidence and deadline urgency visible separately. No percentages implying a hiring probability.
- **Feedback.** Adapt the eight-example local prototype to 40 distinct real roles. Start with eight technical AI/data internships, eight backend/software/graduate roles, eight ambiguous or incomplete cases, eight misleading stacks or responsibilities and eight filtered candidates. Stratify across sources and label actual shortages. Hide original ranks. Capture would_apply, maybe or skip, reason, optional note and one-off versus durable scope. Separate saved, applied, assessment, interview, rejection and offer events. Maintain undo, explicit approval for preference changes and random review of rejects. Record time spent. Silence has no label.
- **Résumé.** Generate from one approved master for ML, GenAI, data science, Python backend or SWE. Rank approved bullets and projects by requirement coverage. Keep immutable dates, degrees, titles, metrics and ownership. Ask for evidence before adding a claim. Preserve supported-but-omitted versus unknown and confirmed gaps. Store document version against actual application only. Never auto-apply.
- **Rollout.** Replay V1 and V2 on identical timestamped pools, adding review/rejected observations prospectively. Keep the first calibration block separate from at least 14 later paired shadow mornings. Never send a second digest. Gate release on zero known hard conflicts and duplicates in Apply first, supporting evidence for every recommendation, equal or higher useful distinct jobs/week and better reviewed precision with comparable review coverage. If data are sparse, extend the trial. Review every reported miss. Keep V1 selection available by switch with backward-readable state. No cutover without approval.
- **Weekly measures.** Count distinct verified and useful jobs, known conflicts per reviewed recommendation, explicit duplicate reports, unresolved conditions, expired links, time to application and applications per useful job by source. Attribute multi-source jobs once with secondary assists. Track assessments, interviews, offers and rejection reasons by application cohort and résumé version with equal follow-up windows. Show missing mandatory skills among otherwise plausible roles with denominators. Separate a single blocking skill from multiple gaps. Keep voluntary missed-job recall separate from population recall.

## Offline runbook

Run from the project root in PowerShell with the existing editable environment. Include the original audit helper alongside the new script when packaging these local changes.

~~~powershell
.venv/Scripts/veyra.exe validate-config
.venv/Scripts/ruff.exe check .
.venv/Scripts/ruff.exe format --check .
.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider
.venv/Scripts/python.exe -X utf8 tools/audit_shortlist.py --ref e5a7248 --days 19
.venv/Scripts/python.exe -X utf8 tools/v2_replay.py --ref ec7f68f --days 14
~~~

The replay requires local Git history. It restores notification marks in memory and checks the saved selection count. Timestamps in the older helper are UTC. The paired tool reports local dates. Optional --labels .private/labels.jsonl reads one JSON object per line with run_at (exact saved UTC timestamp), job (stable ID) and intent (would_apply, maybe, skip). Do not commit labels. Duplicate keys fail. Missing judgments remain unknown.

Precision@5 and @10 use actual returned slots and require all those slots judged for both orders. Recall@10 and graded NDCG@10 require complete pool judgments and a positive denominator. Grades are 2/1/0 with exponential gain. Compare macro means only on paired runs and report counts. These are pool metrics. No human preference metrics were available at audit time.

The Phase 0 regression file intentionally captures production outputs, including the failures. When introducing shadow logic, run the same inputs against corrected outcomes while preserving V1 coverage. No new adapter, live scoring policy, Telegram send or deployment is part of this milestone.
