# Veyra — UI & Product Evolution Review
*Find it early. Apply with intent.* · Review of the "Lightweight UI, Search & Product Evolution" proposal · 24 Sep 2026
**Status: awaiting your approval. No code has been or should be changed for any of this yet.**

---

## 0. The short version

1. **Defer the web UI until the V1-done gate** (14 consecutive digests + 10 logged applications). The handoff already lists "dashboard/frontend" under *Not building* and blocks all V1.5 work behind that gate. Phase 0 closed today, so Veyra has stored zero jobs and has nothing to explore yet. Right now the biggest risk to Veyra is not a missing UI. It's the first real digest arriving late.
2. **Three pieces of this proposal should go in now, because they're cheap now and expensive to add later.** All three are data changes, not UI:
   - **A1:** persist the "why" (fit parts, matched skills, gaps, experience evidence) on each job record.
   - **A2:** keep the JD text for accepted and review jobs.
   - **A3:** one pure `explain` renderer shared by the CLI, Telegram and any future UI.

   Together that's about half a Claude Code session, spread across M2, M3 and M6.
3. **Verdicts on your four features:**
   - *Why this job?* **KEEP.** Most of it already exists in the spec. It just isn't persisted.
   - *Save/Applied/Skip:* **KEEP, with a different model.** Store an event log, not a status field. The real bottleneck is *logging friction*, which Telegram commands fix better than a web page does.
   - *Apply now:* **SIMPLIFY.** Replace the three urgency tiers with a "not acted on yet" queue.
   - *Search:* **KEEP, but shrink it** to six filters on one static page.
4. **The most valuable feature is one you didn't list.** The digest shows each job exactly once, so if you skip one morning, a strong match is gone for good. A small "⏳ Not acted on yet" section in Telegram fixes that.
5. **UI architecture when it comes:** `veyra ui` renders one self-contained HTML file on your laptop from the state branch. There's no server, framework, database, hosting or auth. It costs ₹0 and has nothing to upgrade.
6. **Cost stays ₹0/month.** The only new consumption is roughly 150–200 extra GitHub Actions minutes a month (of 2,000 included) for a Telegram sync job.

---

## 1. What I inspected, and where Veyra is

- **Couldn't see the code.** The repo isn't reachable from this session, and it's private as Phase 0 recommended. I reviewed `HANDOFF.md`, `PHASE0_REPORT.md` and `companies_validated.csv`. The handoff defines the architecture down to field names, so the evaluation below holds, but **check the A1 details against the actual `models.py` before approving.**
- **Milestone status (inferred):** the handoff and Phase 0 report are both dated 24 Sep 2026, the same day as this review. So implementation is at **M0**, early M1 at most, and no jobs have been collected yet. *Please confirm.* If M3 (store) is already built, A1 becomes a small migration rather than a design change.
- **Fit with the current architecture:**

| Handoff constraint | Proposal as written | Recommended version |
|---|---|---|
| "Not building: dashboard/frontend" | Conflicts | Amended to "V1.1, gated" |
| Working rule 2: no web framework, no database | Flask/FastAPI/Streamlit/SQLite would conflict | Static HTML + stdlib only: no conflict |
| V1.5 gate (14 digests + 10 applications) | Would start UI work before the gate | Respects the gate, except A1–A3 (data only) |
| Batch pipeline on Actions, JSONL on `veyra-state` | A live UI implies a server | Reads the same JSONL; no server |
| One source of truth | Risk of a second ranking in the frontend | Frontend only filters and sorts precomputed fields |

---

## 2. Verdicts at a glance

| Proposal item | Verdict | When |
|---|---|---|
| Why this job? | **KEEP** (persist + one renderer; no LLM) | Data in V1 (A1, A3); shown in Telegram at M6 |
| Save / Applied / Skip | **KEEP, SIMPLIFY** (event log, non-linear, Telegram as the write path) | V1: YAML as specced. V1.1: M11 |
| OA / Interview / Offer / Rejected | **KEEP in the data model**, no extra UI | V1.1 (same commands) |
| 🔥 Apply now / 🟡 Apply soon / ⚪ Low urgency | **SIMPLIFY → replace** with freshness facts + an action queue | V1.1: M11 |
| "Closing soon" | **KEEP** only when a deadline is actually parsed (already specced) | V1 |
| Search everything | **KEEP, shrink** to 6 filters + 2 sorts | V1.1: M13 |
| Description full-text search | **DEFER** (needs A2; build only if title+skills search misses things) | Future |
| Radar + Explore as two modes | **SIMPLIFY:** one page, Radar is a preset | V1.1: M13 |
| Separate job detail page | **SIMPLIFY:** inline expand, no routing | V1.1: M13 |
| Salary min/max filter | **REMOVE** (90%+ of rows undisclosed) | n/a |
| Experience filter | **REMOVE** (the gate already bounds experience) | n/a |
| 10 sub-locality filters, 10-role dropdown | **REMOVE** (use location tiers + free text) | n/a |
| Source filter | **REMOVE** from the UI (the weekly report covers source quality) | n/a |
| Telegram → UI deep links / "View today's jobs" | **DEFER** (needs hosting) | Future |
| Authentication | **REMOVE** for local; Cloudflare Access only if you ever host it | Future |
| LLM-written explanations | **REMOVE** | n/a |
| Web UI overall | **DEFER** to after the V1-done gate | V1.1 |

---

## 3. Feature 1: "Why this job?" → KEEP

**What already exists in the spec:**
- `Evaluation` has `fit_role / fit_experience / fit_skills`, every preference component, `reasons` and `flags`.
- `NormalizedJob` has `skills_matched`, `skills_gap` and the experience evidence sentence.
- `veyra explain` prints all of it, and the Telegram digest already has a `✓ … △ …` line.

**The gap:** `JobRecord.last_eval` persists only `decision/band/fit/rank/reasons/flags`, and the JD is never stored (only `description_hash`). So for any job older than today, neither Telegram, the UI nor `veyra explain <veyra_id>` can say *why*. This also weakens the V1 tuning loop itself: the handoff says to tune after 14 days "using `veyra explain` on false positives", but last week's jobs can't be re-evaluated under the new config without their JD. **A1 + A2 close this gap.**

**Critique of the example in the proposal:**
- *"PyTorch preferred"*: Veyra only knows PyTorch *appears* in the JD, not whether it's preferred or required. Write "Also asks for: PyTorch". Never claim more than the parser knows.
- *"Fresh posting"* isn't a reason the job fits you. Keep freshness on its own line, separate from fit, as you asked.
- *"Strong AI/ML role match"* is vague. Say what matched: "Title → primary role (machine learning)".
- **Quote the experience sentence.** This is the single most trust-building line, because experience parsing is where Veyra is most likely to be wrong. `"0–2 years of experience in Python"` lets you verify in two seconds.
- **Warnings help decisions more than ticks do.** Surface the flags you already compute: ⚠ immediate joiner, ⚠ multi-level title, ⚠ remote scope unclear, ⚠ no JD.
- **Unknown ≠ match.** With no JD, show "Skills: not checked (no JD)", not a silent omission.

**Format.** Telegram stays compact; the full version goes in `explain` and the UI.
```
Telegram (one line):
✓ ML role · ✓ 0–2 yrs · ✓ Pune · ✓ Python, ML, SQL   △ PyTorch   ⚠ immediate joiner

Full (explain / UI):
Fit 88  = role 50 (title → primary: "machine learning") + exp 22 ("0-2 years of experience…") + skills 16
Pref +8 = Pune +8 · salary 0 (not disclosed) · company 0
Matched: Python, Machine learning, SQL        Also asks for: PyTorch, Kubernetes
Warnings: immediate joiner (−5)
Freshness: posted 7h ago (Workday startDate) · first seen 7h ago
```

**Implementation:** `evaluate/explain.py → explain(record) -> Explanation(pros, gaps, warnings, evidence, fit_parts, pref_parts)` is a pure function over the persisted record. The CLI, Telegram and UI all call it. **No LLM, now or later, for this.**

---

## 4. Feature 2: Save / Applied / Skip → KEEP, SIMPLIFY

**Already specced:** `data/applications.yaml` with `saved|applied|oa|interview|rejected|offer|ignored` + `ignored_reason`, feeding the M10 funnel.

**Critique of the proposed lifecycle:**
- **Don't store `NEW`.** "New" is the *absence* of any action. Storing it means writing a row for every job Veyra ever sees.
- **It isn't linear.** Rejection can arrive after applied, OA or interview. OA is optional. Interviews repeat. You can skip something you saved. A ladder diagram invites code that enforces transitions, so enforce nothing.
- **Store events, not a mutable status.** `{at, job, status, reason?, note?, via}`, where the current status is the latest event for that job. This gets you the timeline for free (days to first response, which stage you drop out at), and appends never conflict.
- **"No response" is derived** (applied ≥ 21 days ago with no later event). You never have to enter it.
- **Use one word.** Rename the spec's `ignored` to `skipped` (M10 isn't built yet).
- **Skip must be optional.** If Veyra expects you to skip every job you don't want, that becomes a chore you'll stop doing. Jobs you don't act on simply age out of the queue. Use Skip only for "this should not have been shown to me", with a one-word reason (`role | location | level | company | other`). That's the best tuning signal Veyra will ever get.

**The actual bottleneck is capture friction, not the lack of a UI.** You read the digest on your phone, but logging means editing YAML on your laptop with `vy_…` ids. If logging is annoying you'll stop, and then the funnel, the carry-over queue, personalization and the V1-done gate itself all starve. **So the first "interface" to build is Telegram commands, not a web page.**

**Telegram as the single write path (V1.1, M11). It needs no server:**
```
/a 3f9a2c        applied          /s 3f9a2c   saved
/x 3f9a2c loc    skipped + reason (role|loc|level|co|other)
/oa 3f9a2c  /i 3f9a2c  /r 3f9a2c  /o 3f9a2c     OA / interview / rejected / offer
```
- The digest shows a short id (`#3f9a2c`) on every entry. A prefix of 4+ characters resolves; an ambiguous or unknown prefix gets an error reply.
- `veyra sync` reads commands with `getUpdates`. **The Bot API keeps pending updates for only 24 hours**, and the daily run is about 24 h apart *plus* GitHub's cron delay, so a daily-only reader would sometimes lose commands. The fix is a small sync-only workflow every 4 hours that shares the existing `concurrency: veyra-state` group.
- **Idempotent and safe ordering:** fetch → append events (keyed by `update_id`, so replays are no-ops) → commit and push the state → *then* acknowledge the offset. A failed push reprocesses the commands next time; it doesn't lose them.
- **Security:** ignore every message whose `chat.id` isn't `TELEGRAM_CHAT_ID`. Anyone can find and message a bot.
- **Feedback:** each sync replies with one batched confirmation ("✓ Applied: ML Engineer, NVIDIA"). Changes show up within ≤ 4 h.
- **Where it lives:** `state/actions.jsonl` on `veyra-state` (single writer: the workflows). Import `data/applications.yaml` into it once, then retire the YAML.

**V1 stays as specced.** Hand-editing YAML is fine for 14 days and 10 applications.

---

## 5. Feature 3: Apply Now / Urgency → SIMPLIFY (replace with a queue)

**Critique:**
- Phase 0 (E1.3) already found that in a new-jobs-only digest, almost everything is < 24 h old from Veyra's point of view. A 🔥 *Apply now* label would sit on nearly every strong job, which is noise. The spec also already uses 🔥 as the "Strong matches" header.
- *Apply soon / Low urgency* are labels you can't verify and that don't change what you do. Freshness is already shown as a checkable fact (🟢 posted today, 🟡 2d).
- Deadlines are rare in these sources. Keep the existing `deadline_soon` flag, shown only when a deadline is actually parsed. You were right not to fake one.
- **The real urgency signal:** *a strong job you haven't acted on is getting older.* That depends on fit × age × your own action state, so it's a **queue**, not a per-job label.
- **A real "deadline" Veyra does have:** for FULL sources (Workday/Greenhouse/Lever), `closed_suspected` means the posting disappeared. Show "may be closed" so you don't waste an evening on it.

**Replacement model, which keeps FIT and time separate as you wanted:**

| Signal | What it is | Where it's computed |
|---|---|---|
| **Fit band** | Strong / Good / Review, by fit only (unchanged) | core `evaluate/` |
| **Freshness** | Facts: "posted 6h ago", "first seen 2d ago", deadline only if stated | core, rendered by `explain` |
| **Radar queue** | band ∈ {strong, good} · no action event · status open · first notified ≤ 7 days ago · sorted by band, then rank. 🔥 marks strong items ≤ 72 h old | core `radar.py`: `radar_queue(records, actions, now)` |

`rank = fit + preference + urgency_adj`, used *only within a band*, stays exactly as specced. It isn't one arbitrary score, because band ordering guarantees salary or freshness can never lift a weaker fit above a stronger one.

**Telegram (M11):** add a section after the new jobs:
```
⏳ Not acted on yet (3)
• 🔥 ML Engineer — NVIDIA — Pune · Fit 91 · 2d · #3f9a2c · Apply
• Software Engineer I — Mastercard — Pune · Fit 78 · 4d · #a81c0e · Apply
• AI/ML Intern (PPO) — PubMatic — Pune · Fit 87 · 6d · may be closed · #77d2b4
```
It shows at most 3 items, and each drops out after 7 days or on any action.

---

## 6. Feature 4: Search everything → KEEP, shrink, and put it in V1.1

**The scale is small.** Records are hundreds to low thousands of open jobs, and anything over 60 days goes to the archive. At this size, filtering in memory (Python or browser JS) takes milliseconds. SQLite, FTS or indexes would add nothing but a second storage format.

**V1 already has a search tool:** the daily CSV attachment (every eligible job, with its score breakdown). Opened in Google Sheets, it gives you search, filter and sort for the day's jobs at zero cost.

**Filter set for the V1.1 page.** This is the smallest high-value set:

| Filter | Verdict | Reason |
|---|---|---|
| Text search over title, company, location, matched/gap skills, role match | **Keep** | Covers "computer vision" and "Pune ML Engineer" |
| Location: Pune · Mumbai · Bangalore · Other India · Remote | **Keep** | Uses existing tiers; Hinjewadi/Kharadi/PCMC already map to Pune |
| Band: Strong · Good · Review | **Keep** | This is the "Fit" filter |
| Posted within: 3d · 7d · 30d · All | **Keep** | Custom ranges cut |
| Status: Not acted · Saved · Applied · Skipped · All | **Keep** | Requires M11 |
| Include closed · **Show rejected (with reason)** | **Keep** (toggles) | "Show rejected" is the fastest way to catch false negatives, which directly improves recall |
| Sort: Best match (core rank) · Newest | **Keep** | Nothing else |
| Role dropdown (10 roles) | Remove | Free text + role tier do the same |
| Experience | Remove | The gate already restricts to roughly 0–2 years; the filter would hide almost nothing |
| Salary min/max | Remove | 90%+ undisclosed; "≥ ₹8 LPA" would hide almost everything. Show salary on the card when stated |
| Source | Remove | A debugging concern; the weekly report covers it |
| Company | Remove | Free text covers it |

**Description full-text search: DEFER.** It needs A2, and it's only worth building if you catch title+skills search missing jobs you care about.

---

## 7. Radar + Explore → one page

Two modes means two layouts and two code paths for what is really one list with different filters. So: **one page, where "Radar" is the default preset** (Not acted · Strong+Good · 7d · Best match), and "Explore" means clearing the preset. Job details **expand inline** (why, evidence, gaps, dates, sources, Apply button → original employer URL). There are no separate pages and no routing. **Never auto-apply.**

---

## 8. UI architecture (V1.1, M13)

| Option | Verdict |
|---|---|
| Flask / FastAPI + frontend | ✗ Violates working rule 2; a server process to run; buys nothing for a read-only view |
| Streamlit | ✗ Heavy dependency tree; a server; the hosted tier is effectively public or limited; a second app to maintain |
| Hosted static site (GitHub Pages / Vercel / Cloudflare Pages) | Later, maybe. GitHub Pages is public on the Free plan; Pages from a private repo needs GitHub Pro (free via the Student Pack, **which lapses when you graduate**) and the site is still public. Cloudflare Pages + Access (free email-OTP gate) is the only ₹0 private option I'd consider, but it adds a vendor and a secret. **Not needed** |
| **Local static page via `veyra ui`** | ✔ **Recommended** |

**How `veyra ui` works:**
1. `git -C .state pull` (a local worktree of `veyra-state`, set up once).
2. It renders `site/index.html` from state using **the same Python code** (`explain`, `radar_queue`). The page is one file with inline CSS, vanilla JS and the job data embedded as JSON. There's no npm and no build step.
3. It opens the page in the browser. The page works from `file://`, offline.

**Rules:**
- It **never triggers scrapers**. The only network call is `git pull`.
- It **isn't committed.** The page is derived, and committing a ~1–2 MB page every day would bloat the state branch's history.
- **No logic in the frontend:** JS only filters and sorts fields that core already computed (band, rank, dates, radar membership, the explanation strings). No scoring happens in JS.
- **Actions from the page:** buttons *copy* the Telegram command (`/a 3f9a2c`), so Telegram remains the single write path. Optional spike: a `t.me/<bot>?start=a_3f9a2c01d4` deep link (≤ 64 chars) that opens Telegram directly. Check how it behaves on your clients before relying on it.
- **Why laptop-only is fine:** you triage on your phone (Telegram), but deep exploration *and actually applying* (uploading a resume, filling in Workday forms) happen on the laptop anyway.
- **Auth:** none, because nothing is hosted.

---

## 9. Persistence & search architecture

| Change | Where | Size / cost |
|---|---|---|
| **A1:** `last_eval` also stores `fit_parts`, `pref_parts`, `role_tier`, `role_match`, `exp {min, max, requirement, evidence ≤160 chars}`, `skills_matched`, `skills_gap`, `salary_display` (stated only), `urgency_basis`, `is_internship`, `remote`, `evaluated_at`, **`config_hash`** | `state/jobs.jsonl` (M2/M3) | ≈ +0.5 KB per record |
| **A2:** JD text for **accept + review** jobs only | `state/jd/YYYY-MM-DD.jsonl.gz`, **written once per day, never modified** | Estimated at a few MB/month at most. A per-day file means git stores each blob once; a monthly file appended daily would be re-stored as a new binary every day |
| **M11:** action events | `state/actions.jsonl` (append-only) + `state/telegram_offset.json` | KB-scale |

- JSONL stays the only source of truth. **No SQLite.** Revisit only if JD full-text search over tens of thousands of documents ever feels slow. Even then, build an SQLite FTS5 index in memory at render time and never commit it.
- `config_hash` tells you which jobs were scored under old rules once you start tuning. A2 lets `veyra explain <old id>` and a `veyra rescore` re-run under the new config.

---

## 10. How Telegram and the UI interact

| | Telegram | Web UI (V1.1) |
|---|---|---|
| Job | Daily radar + **action capture** (phone) | Exploration + search (laptop) |
| Reads | State via the daily run | State via `git pull` |
| Writes | **Yes**: commands → `veyra sync` → `actions.jsonl` | No (copies commands) |
| Shares | `explain()`, `radar_queue()`, bands, ranks | The same functions, the same data |

**Telegram → UI links and "View today's jobs": DEFER.** They need a hosted UI. Telegram keeps linking to the **original apply URL**, which is the link that matters.

---

## 11. One source of truth: what is computed where

| Thing | Computed by | Stored in | Consumed by |
|---|---|---|---|
| Job data, dedupe, closure | core (runner/store) | `jobs.jsonl` | Telegram, UI |
| Eligibility, fit, preference, band, rank | core `evaluate/` | `jobs.jsonl` `last_eval` | Telegram, UI |
| Explanation text | core `explain()` | derived from `last_eval` | CLI, Telegram, UI |
| Freshness | core `urgency.py` + `explain()` | `last_eval` + dates | Telegram, UI |
| Radar queue / 🔥 | core `radar_queue()` | derived (records + actions + now) | Telegram, UI |
| Application state | core `veyra sync` | `actions.jsonl` | Telegram, UI, weekly report |
| Filtering and sorting | UI JS | n/a | UI only (no scoring) |

---

## 12. High-value features that were missing

1. **The "Not acted on yet" queue** (§5). Without it, a strong match you miss on one busy morning is gone forever. *(M11)*
2. **A skill-gap roll-up in the weekly report:** "Across 23 strong/good matches in the last 30 days, the JDs also asked for PyTorch 11×, Docker 7×, AWS 6×." It's deterministic, about 30 lines of code, and turns Veyra into a guide for **what to learn next**, which matters with about 11 months until you graduate. *(M12)*
3. **A skip-reason roll-up with a concrete config suggestion:** "5 skips as `location` were Hyderabad roles → set tier 4 bonus to 0 or add a reject?" Veyra **suggests**; you edit the config. Don't auto-apply it. *(M12)*
4. **`config_hash` on every evaluation** (A1), so you know which scores came from old rules. *(V1)*
5. **"Show rejected with reason"** in Explore (§6), the quickest way to catch false negatives, alongside `missed.yaml`. *(M13)*

**Deliberately not recommended:** learning weights automatically from your behaviour. You'll produce tens of actions, not thousands. That's too few to learn from, and learned weights would break explainability and the invariant tests. Personalization = your config + suggestions drawn from your actions.

---

## 13. Removed or deferred

- **Remove:** the three-tier urgency labels, salary/experience/source/company/role-dropdown filters, custom date ranges, sub-locality lists, separate detail pages, two-mode navigation, auth (local), LLM explanations, a stored `NEW` state, and any server, framework or database for the UI.
- **Defer:** the web UI as a whole (until the gate); description full-text search; hosting + Telegram→UI links; per-job Telegram inline buttons (only if typing commands proves annoying, since buttons turn one digest message into eight or more); follow-up reminders; notes on applications.

---

## 14. Comparable products: the 20% worth taking

| Product | Pattern | Take for Veyra | Leave |
|---|---|---|---|
| Jobright | Match score split into experience / seniority / skills, with explicit "potential gaps" ([source](https://jobright.ai/ai-job-match)) | The **component breakdown + gaps** structure, which Veyra already computes deterministically | AI copilot, autofill, LLM-generated reasoning |
| Teal | Stages Bookmarked → Applying → Applied → Interviewing → Negotiating → Accepted; an "excitement" rating ([source](https://help.tealhq.com/en/articles/9530119-job-tracker-guidance)) | A **small status enum** | The excitement rating (fit band + Save does that job), CRM notes, resume tools |
| Simplify | Saved / Applied / Interviewing, and auto-tracking when you apply through it ([source](https://simplify.jobs/job-application-tracker)) | **Capture must be near-zero effort** (hence Telegram commands) | Autofill extension, contacts |
| Huntr | Kanban board with an activity timeline per application ([source](https://huntr.co/product/job-tracker)) | A **timeline** (= the event log) | The kanban board, documents, map view, contacts |
| LinkedIn / Indeed *(general knowledge, not re-verified)* | "Date posted" presets, dense list + detail pane, a "Not interested" hide action, Saved/Applied tabs | **Date presets, dense rows with inline detail, Skip-with-reason, a status filter** | The other ~15 filters, social signals, Easy Apply |
| Wellfound *(general knowledge)* | Salary shown on the card when disclosed | Show salary **only when stated** (already the V1 rule) | Equity, startup profiles |

---

## 15. Cost

| Item | Consumption | Cost |
|---|---|---|
| A1–A3 | A few seconds per run; a few MB/month in git | ₹0 |
| M11 sync workflow (every 4 h) | ≈ 6 runs × ~1 min ≈ 150–200 min/month, plus the daily run's ~90–180, so ≈ 250–400 of the **2,000** free private-repo minutes | ₹0 |
| M12 weekly lines | Negligible | ₹0 |
| M13 `veyra ui` | Runs on your laptop | ₹0 |
| Hosting (Future, optional) | Cloudflare Pages + Access free tiers: **vendor and free-tier risk**; the fallback is local mode | ₹0 today, could change |
| **Paid infrastructure required** | **None** | **₹0/month** |

---

## 16. Maintenance burden

- **A1–A3:** nothing ongoing; covered by existing tests plus a round-trip test on the new fields.
- **M11:** the Telegram Bot API is stable and versioned. Adds one extra workflow file, a command parser and its tests. Low risk. Failure mode: a sync fails, commands are retried next sync, nothing is lost.
- **M13:** one HTML file with vanilla JS and **zero dependencies**, so there's nothing to upgrade. The real risk is filter creep. **Rule: add a filter only after you've wanted it three separate times.**
- **What would add real burden (none of it proposed):** a server process, a hosted DB, an npm build chain, an auth provider, auto-learned weights.

---

## 17. Scope split and implementation plan

### V1: inside the current milestones (no UI)
| ID | Change | Folded into | Acceptance |
|---|---|---|---|
| **A1** | Persist the explanation fields + `config_hash` in `last_eval` | M2 (fields) + M3 (store) | Round-trip test; `veyra explain <veyra_id>` works on a stored record with no JD |
| **A2** | Write-once daily JD archive for accept/review jobs | M3 | Each file is written once; re-running a day doesn't rewrite older files; archive loader test |
| **A3** | `explain()` is the only producer of explanation text | M2, used by the M6 digest | The digest's ✓/△/⚠ line comes from `explain()`; snapshot test |

Nothing else changes in M0–M10. **The first real digest (M7) is still the priority.**

### V1.1: only after the V1-done gate, in this order
| M | Deliverable | Acceptance |
|---|---|---|
| **M11** Action loop | `actions.jsonl` (events) + one-time YAML import; `veyra sync` (getUpdates, owner-only, idempotent by `update_id`, ack after push); 4-hourly sync workflow in the same concurrency group; short ids in the digest; `radar_queue()`; "⏳ Not acted on yet" section (≤ 3); `ignored` → `skipped`; M10 funnel reads events | Command parser tests (every verb, bad and ambiguous ids, a foreign chat id ignored); replaying the same updates is a no-op; a failed push leaves commands for the next sync; queue invariants (no acted-on, closed or >7-day items) |
| **M12** Personalization lines | Weekly report: top gap skills across strong/good jobs (30 days), a skip-reason histogram with suggested config edits (text only) | Renders from fixture state; never modifies config |
| **M13** Local radar page | `veyra ui`: pull → render one self-contained `site/index.html` → open. Radar preset, the §6 filters, 2 sorts, inline detail, copy-command buttons | Payload test (fields come only from core); no network except `git pull`; works from `file://`; page < 3 MB at 2,000 jobs; nothing under `site/` is committed |

**Gate before M13:** after two weeks of M11, check whether "Telegram + CSV + queue" already covers what you need. If it does, M13 can wait.

### Future (each needs a demonstrated need)
- Description full-text search (uses A2)
- Hosted page behind Cloudflare Access + Telegram→UI links
- Per-job inline Telegram buttons
- Follow-up nudges for applied jobs
- `veyra rescore` after tuning (uses A2 + `config_hash`)
- LLM JD extraction, as the handoff already specifies (deterministic fallback, JD-only input)

---

## 18. Complexity estimates

| Item | Size | Claude Code sessions | Rough LOC (+ tests) |
|---|---|---|---|
| A1 + A2 + A3 | S | ~0.5, spread over M2/M3/M6 | ~150 |
| M11 Action loop | M | 1 | ~350 |
| M12 Personalization lines | S | 0.5 | ~100 |
| M13 Local radar page | M | 1–2 | ~150 Python + ~350 HTML/JS/CSS |
| **V1.1 total** | | **≈ 3–4 sessions** | |

---

## 19. Handoff amendments (to paste into `docs/HANDOFF.md` once approved)

> **§4 `JobRecord.last_eval`:** add `fit_parts, pref_parts, role_tier, role_match, exp{min,max,requirement,evidence}, skills_matched, skills_gap, salary_display, urgency_basis, is_internship, remote, evaluated_at, config_hash`.
> **§11 Persistence:** add `state/jd/YYYY-MM-DD.jsonl.gz`: write-once, accept+review only, `{veyra_id, text}`.
> **§8:** `evaluate/explain.py::explain()` is the single producer of explanation text for CLI and digest.
> **§4 applications entry:** rename `ignored` → `skipped` (effective in M11, when storage moves to `state/actions.jsonl` events).
> **§15 Not building:** change "dashboard/frontend" to "hosted dashboard/frontend". A local, read-only static page (`veyra ui`) is planned for V1.1 (M13), behind the V1-done gate.
> **§15 Deferred:** move "Telegram commands" from V1.5 to V1.1 (M11), still behind the V1-done gate.

---

## 20. Decisions I need from you

1. **Web UI deferred until the V1-done gate?** (Recommended: yes.)
2. **Fold A1–A3 into M2/M3/M6?** (Recommended: yes. They're the only items that can't be added later without losing data.)
3. **Status model:** event log, non-linear, `skipped` instead of `ignored`, Skip optional?
4. **V1.1 order:** M11 action loop → M12 weekly lines → M13 local page (with the check before M13)?
5. **Hosting:** local-only for now, and revisit Cloudflare Access only if you actually want the page on your phone?
6. **Confirm the milestone** you're currently on, so I know whether A1 is a design change or a migration.
