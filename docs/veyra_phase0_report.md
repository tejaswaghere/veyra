# Veyra — Phase 0 Report
**Find it early. Apply with intent.**
Research, source validation and architecture review · 24 Sep 2026

---

## 0. The short version

1. **The core idea holds up.** A daily, ₹0 digest built on direct employer sources plus legal aggregators is feasible and has well-trodden prior art. Nothing here needs a paid API, a database server or an LLM.
2. **The 43-company list cannot be the coverage engine, only the precision layer.** 21 of the 48 validated entries (43 seed rows, with Veritas split into Cohesity + Arctera, plus 4 proposed additions) expose usable public data through adapters that are cheap enough for V1. The rest need a spike (Eightfold, SuccessFactors, Oracle Recruiting) or aren't worth an adapter. Breadth has to come from **Adzuna India** and **your own job-alert emails** (LinkedIn first).
3. **One adapter does most of the work: Workday.** 16 V1 companies, including Barclays and Citi, whose careers sites sit on Radancy but whose applications run on Workday. Greenhouse, Lever and iCIMS Jibe add 5 more for about 150 lines of code in total.
4. **Your scoring concept is right in spirit and wrong in numbers.** Keep the Eligibility → Fit → Preference → Urgency split, but treat location as a preference rather than part of fit, cut skills to 25, drop "career relevance", make unknown values neutral, and **order the digest by fit band first** so salary and company type can never outrank fit.
5. **There's a gap you didn't specify: graduation timing.** You graduate in Aug 2027. Many "fresher" postings list eligible batches (2024–2026), or expect you to join immediately. Batch-year checks and first-class internships (Jan–Jul 2027 with a PPO) matter more for your next 9 months than salary logic does.
6. **Persistence: JSONL on a `veyra-state` branch** of a private repo. Don't commit a SQLite file, and don't use the Actions cache.
7. **Cost: ₹0/month** on GitHub Free (a private repo uses roughly 100–180 of the 2,000 included minutes).

Verdicts on each of your architectural ideas are in §E.

---

## A. Prior art: what already exists and what it teaches

| Project | What it does | Lesson for Veyra |
|---|---|---|
| [QDung210/job-hunter](https://github.com/QDung210/job-hunter) | GitHub Actions + Telegram, ~13 free sources (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, remote boards, JobSpy), weighted 0–100 score | Commits `seen_jobs.json` to git for state. Notes that JobSpy's LinkedIn/Glassdoor scraping is unreliable on shared CI IPs, and that GitHub disables scheduled workflows after 60 days of repo inactivity. |
| [LeoIvin/naijajobs](https://github.com/LeoIvin/naijajobs) | Telegram bot polling 5 ATS platforms across 75 hand-validated boards | **Baselines the first run** so launch day isn't a flood. Git as datastore with one writer per file. **SmartRecruiters returns HTTP 200 with zero postings for companies that don't exist**, so validate slugs. |
| [DevRohan33/job-radar](https://github.com/DevRohan33/job-radar) | Reads LinkedIn's own alert emails via IMAP + app password, scores against CV | Committed `.eml` fixtures, parser fallbacks, **non-zero exit on zero yield** ("LinkedIn will change the alert email HTML. Not if — when"). |
| [jdw004/fulltime_newsletter](https://github.com/jdw004/fulltime_newsletter), [prakhar-17/job-monitor](https://github.com/prakhar-17/job-monitor), [kalpit118/Job-Scraper](https://github.com/kalpit118/Job-Scraper) | Greenhouse/Lever/Ashby/Workday → newsletter or Telegram | Confirms that direct ATS APIs are the standard base layer. |
| [JobSpy](https://github.com/speedyapply/JobSpy) + [independent review](https://jobspipe.dev/blog/jobspy-review) | Scrapes LinkedIn/Indeed/Glassdoor/Google | LinkedIn rate-limits around page 10 per IP; proxies are needed; the PyPI release lags main. **Not a foundation.** |
| [ATS pitfalls write-up](https://dev.to/juancarlosguti/ask-workdays-public-api-for-100-jobs-and-you-get-zero-with-no-error-54b2) | Field notes on Workday/Eightfold/Ashby | **Workday: `limit` > 20 silently returns an empty list.** Eightfold silently caps `num` at 10. Ashby hides salary unless `includeCompensation=true`. Several ATSs omit company name. |

**Synthesis.** Everyone who built this converged on: direct ATS JSON + git-committed state + Telegram + a first-run baseline. The failure mode that keeps recurring is *silent zero* (an API returns 200 with nothing), which is why source-health anomaly detection is a V1 requirement, not a nice-to-have.

---

## B. Source architecture

### What each platform actually offers (verified where marked ✔)

| Platform | Access | Verdict for Veyra |
|---|---|---|
| **Workday** | Undocumented but public JSON used by every Workday careers page: `POST https://{host}/wday/cxs/{tenant}/{site}/jobs` with `{appliedFacets, limit≤20, offset, searchText}`; detail at `/job/{slug}`. The list gives `postedOn` as *relative text* ("Posted 3 Days Ago", "30+ Days Ago"); the detail gives `startDate`, all locations and `jobReqId`. Rate limiting is per source IP across tenants. ([ref](https://cleanjobdata.com/articles/how-to-scrape-workday-job-listings)) | **V1, highest ROI.** 16 validated V1 companies are on Workday (NVIDIA ✔, Red Hat ✔, Broadcom ✔, CrowdStrike ✔, Mastercard ✔, Fiserv ✔, Barclays ✔, Deutsche Bank ✔, Citi ✔, FIS ✔, Adobe ✔, Salesforce ✔, Accenture ✔, Qualys ✔, Arctera ✔, Cohesity). Risk: not an official API, so keep volume low and fail loudly. |
| **Greenhouse** | Official public Job Board API, no auth: `GET boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true`; `pay_transparency=true` on the single-job endpoint returns pay ranges. ✔ PubMatic (80 jobs, 22 Pune), ✔ Druva | **V1.** `updated_at` is useless as a posting date: all 22 PubMatic Pune jobs showed the same `updated_at`. Use `first_published` when present (seen in live responses), otherwise `first_seen_at`. |
| **Lever** | Official public Postings API: `GET api.lever.co/v0/postings/{site}?mode=json`, with `createdAt`, `workplaceType` and an optional `salaryRange`. ✔ Mindtickle | **V1** (tiny). |
| **iCIMS Jibe** | `GET {base}/api/jobs?location=…&limit=…` returns JSON with `req_id`, `posted_date`, `apply_url`. ✔ ZS, ✔ Avalara | **V1** (one adapter, two companies, ZS being a genuine fresher hirer). |
| **Ashby** | Official `GET api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true` | Build only when a watched company uses it. None of the 48 do (verified). |
| **SmartRecruiters** | Public postings API; 200-with-zero pitfall | No watched company uses it. Skip. |
| **Eightfold** (Siemens, Eaton, BNY, HSBC, Microsoft; NVIDIA's second front-end) | JSON behind the page; two endpoint families (legacy SmartApply `/api/apply/v2/jobs`, newer PCSX). My probes returned 403/404/429. | **V1.5 spike**, not V1. It covers 5 companies, but it's unverified and tenants are migrating between endpoint families. |
| **SAP SuccessFactors CSB** (John Deere, SAP, VOIS, likely Amdocs; Capgemini on SF) | No JSON API. **The sitemap lists every job URL** (✔ VOIS: ~450 URLs; SAP has a jobs sitemap index), but every `lastmod` is identical, so freshness must come from `first_seen`. | **V1.5 spike:** sitemap diff → fetch only new job pages. |
| **Oracle Recruiting Cloud** (Oracle, Icertis) | Public candidate-experience REST (`recruitingCEJobRequisitions`), but it needs the tenant's `siteNumber`. My calls returned HTTP 400. | **V1.5 spike.** |
| **Avature** (BMC), **Taleo** (Xoriant), **BrassRing** (UBS), **Radancy/Phenom HTML** | HTML only | **No adapters.** Barclays and Citi are reached through Workday instead of their Radancy pages. |

### Aggregators

**Adzuna** is the only legitimate, free, India-covering job API I found. ([docs](https://developer.adzuna.com/overview), [terms](https://developer.adzuna.com/docs/terms_of_service))
- India is supported (`/v1/api/jobs/in/search/{page}`).
- Default limits: 25 hits/min, 250/day, 1,000/week, 2,500/month. Veyra needs about 24 hits/day (8 role queries × 3 cities, `max_days_old=2`, `sort_by=date`).
- The terms require attribution ("Jobs by Adzuna") and allow personal research use; don't republish the data.
- It returns `salary_is_predicted`. **Adzuna's modelled salaries must be ignored in V1**, per your no-inference rule.
- Its apply links are Adzuna redirects, so dedupe falls to the company+title+city layer.

**Verdict:** V1, as the breadth layer. Expect duplicates and uneven quality; the dedupe and eligibility layers exist for exactly that.

### First-party alert emails

**Verdict: correct, and part of V1** (last V1 milestone).
- This is the only legitimate way to get LinkedIn/Naukri coverage, and those are where Indian fresher postings concentrate.
- Mechanism: IMAP with a Google app password. It requires 2-Step Verification and works for personal accounts ([Google](https://support.google.com/mail/answer/185833?hl=en)). Google discourages app passwords but still supports them, and they're revoked when you change your password.
- **Strong recommendation: create a dedicated Gmail account only for job alerts** and point LinkedIn/Naukri/Indeed/Cutshort/Internshala alerts at it. Veyra then never touches your personal inbox.
- Read-only (`BODY.PEEK`), filter by allow-listed senders, and parse into title / company / location / link.
- Limitation: alert emails carry no job description, so skills are unknown. Unknown is scored neutral (§E).
- **Don't fetch LinkedIn job pages to enrich them.** The link is for you to click.
- Parser order: LinkedIn (V1), Naukri (V1.5), then others only if they prove valuable.

### LinkedIn scraping / Apify

**Verdict: your instinct is correct. Not the foundation, and I'd go further: not even the benchmark by default.**
- LinkedIn's user agreement prohibits scraping. LinkedIn sued Proxycurl in Jan 2025 and won a permanent injunction in July 2025, after which Proxycurl shut down ([Social Media Today](https://www.socialmediatoday.com/news/linkedin-wins-legal-case-data-scrapers-proxycurl/756101/)).
- Apify "no-login" LinkedIn Actors are third-party scrapers. Using one moves the operational burden off you, but not the terms problem: you're still the one commissioning the scraping.
- They also cost money per result, break when LinkedIn changes, and vary in quality.
- **Better benchmark: a `missed.yaml` file.** Whenever you find a relevant job anywhere Veyra didn't show you (LinkedIn, a friend, a college group), paste the URL. Veyra checks whether it had the job, and if it did, why it was rejected. That measures false negatives directly, legally and for free.
- If you still want an Apify comparison, do it by hand once a month, outside the pipeline, after reading the Actor's terms. Never make it a dependency.

### Final V1 source set

| Layer | Sources | Why |
|---|---|---|
| Precision (early, direct) | Workday ×16, Greenhouse ×2, Lever ×1, Jibe ×2 = **21 companies** | Official or first-party data, exact apply links, earliest visibility |
| Breadth | Adzuna India (≈24 calls/day) | Legal, free, India-wide, includes startups |
| Platforms you can't scrape | LinkedIn alert emails via IMAP (V1); Naukri (V1.5) | Your own alerts, your own inbox |
| V1.5 (spike each first) | Eightfold, SuccessFactors sitemap, Oracle Recruiting, generic RSS, page-change watcher for drive pages (TCS NQT, Wipro Elite, Infosys) | Each unlocks 2–5 companies; none verified end-to-end yet |
| Never | LinkedIn/Naukri/Indeed scraping, JobSpy, Radancy/Phenom HTML scraping, CAPTCHA/login bypass | Terms, fragility, blocking |

---

## C. 43-company validation (summary)

Full matrix: **`veyra_companies_validated.csv`** (48 rows, with careers URL, ATS, tenant/board IDs, the three-way Pune distinction, fresher evidence, decision and an evidence URL each). Highlights:

**Replace (evidence-driven)**
- **Veritas Technologies → Cohesity + Arctera.** Cohesity completed its acquisition of Veritas's data-protection business in Dec 2024, and Arctera was spun out ([TechTarget](https://www.techtarget.com/searchdatabackup/news/366617112/Cohesity-completes-acquisition-of-Veritas)). Both hire in Pune on Workday; Cohesity had an "Early Career" QA role in Pune in Feb 2026.

**Reclassify (the seed CSV's Pune claim isn't supported)**
- **Microsoft:** its own India page lists Bengaluru, Gurugram, Hyderabad, Mumbai and Noida. No Pune ([source](https://careers.microsoft.com/v2/global/en/locations/india.html)).
- **Adobe:** India roles seen in Noida and Bengaluru only.
- **Salesforce:** engineering in Bengaluru and Hyderabad.
- **Cisco:** early-career hiring is Bengaluru-centric.
- **SAP:** Labs fresher roles seen in Bengaluru.
- All five stay as Tier-3 (Bangalore) stretch targets, which your location model explicitly allows.

**Demote to "watchlist name only"** (no adapter; the name is still recognised and boosted in Adzuna/alert results)
- Cybage: all 7 current openings need 4–12 years.
- Talentica: 4+ years only.
- CrelioHealth: 0 of 8 openings are technical.
- UBS: BrassRing, no usable feed, but good graduate programmes, so alerts cover it.
- Xoriant: Taleo.

**Investigate before building anything**
- Persistent, Amdocs, Thoughtworks India: ATS unclear. Thoughtworks' main Greenhouse board has zero India roles.
- NICE, Dassault Systèmes, Oracle: ATS or `siteNumber` unknown.
- BMC: split into BMC + BMC Helix in 2025, runs Avature.

**IT services (TCS, Infosys, Wipro, Cognizant, Capgemini, Accenture)**
Keep them, but understand that their fresher hiring runs through **national drives** (TCS NQT, Wipro Elite NTH, Infosys SP/DSE, Cognizant GenC), not job postings. The official TCS page covered the 2024–2026 batches for its March 2026 cycle. A tracker dated 30 Aug 2026 reports Wipro Elite as not yet open and Infosys as unclear ([tracker](https://papersadda.com/article/off-campus-drives-2027-batch-tracker/)). A cheap V1.5 "page-change watcher" on the official drive pages is the right tool here, not an adapter.

**Company-mix problem:** the seed has almost nothing in category 5 (AI/data-heavy companies and startups). Proposed additions, each verified Pune + public source:

| Add | Evidence | Source |
|---|---|---|
| **Qualys** | Software Engineer, Pune (Workday) | Workday, V1 |
| **Mindtickle** | AI Product Engineer, Pune (Lever API, Sep 2026) | Lever, V1 |
| **VOIS (Vodafone Intelligent Solutions)** | AI/GenAI Engineer – Agentic Systems, Pune (14 Sep 2026); graduate trainee history | SuccessFactors sitemap, V1.5 |
| **Icertis** | Pune-HQ AI contract-intelligence company | Oracle Recruiting, V1.5 |

The three-way Pune distinction you asked for (office / actively hires technical roles / current relevant openings) is three separate columns in the CSV. Example: Avalara *has* a Pune office and *does* hire there, but *none* of its current 8 Pune openings is technical.

---

## D. ATS / source matrix (V1 + V1.5 companies)

| Company | Pune | Category | Careers / ATS entry point | ATS | Public data usable? | Fresher evidence | Priority | Notes |
|---|---|---|---|---|---|---|---|---|
| Red Hat | ✔ | Product | redhat.wd5 / `jobs` | Workday | ✔ | Trainee–Associate SE, SE Intern (Pune) | P1 · V1 | Best Pune fresher source found |
| NVIDIA | ✔ | Product/AI | nvidia.wd5 / `NVIDIAExternalCareerSite` | Workday | ✔ | NCG 2026 (Pune) | P1 · V1 | Filter out ASIC/HW roles |
| Mastercard | ✔ | Fintech/GCC | mastercard.wd1 / `CorporateCareers` | Workday | ✔ | Software Engineer I (Pune) | P1 · V1 | |
| CrowdStrike | ✔ | Security | crowdstrike.wd5 / `crowdstrikecareers` | Workday | ✔ | Engineering Intern (Pune) | P1 · V1 | Engineer I/II ok, III reject |
| Barclays | ✔ | BFSI/GCC | barclays.wd3 / `External_Career_Site_Barclays` | Workday (Radancy front) | ✔ | Graduate Programme (Hinjewadi) | P1 · V1 | 351 Pune tech results |
| Deutsche Bank | ✔ | BFSI/GCC | db.wd3 / `DBWebsite` | Workday | ✔ | Tech graduate programmes | P1 · V1 | "AS/Associate" = not entry |
| Citi | ✔ | BFSI/GCC | citi.wd5 / `2` | Workday (Radancy front) | ✔ | — | P1 · V1 | Huge tenant: keyword queries only |
| Fiserv | ✔ | Fintech/GCC | fiserv.wd5 / `EXT` | Workday | ✔ | Analyst Program I | P1 · V1 | |
| Qualys (add) | ✔ | Security | qualys.wd5 / `Careers` | Workday | ✔ | — | P1 · V1 | |
| Cohesity | ✔ | Product | cohesity.wd5 / site TBD | Workday | ✔ | Early-career QA (Pune) | P1 · V1 | Confirm site name |
| PubMatic | ✔ | Ad-tech/ML | Greenhouse `pubmatic` | Greenhouse | ✔ (API) | Campus hiring | P1 · V1 | 22 Pune jobs |
| ZS | ✔ | Analytics/AI | jobs.zs.com/api/jobs | Jibe | ✔ (API) | Decision Analytics Associate | P1 · V1 | |
| Broadcom | ✔ | Product | broadcom.wd1 / `External_Career` | Workday | ✔ | — | P2 · V1 | |
| Arctera | ✔ | Product | veritas.wd1 / `Arctera` | Workday | ✔ | — | P2 · V1 | |
| FIS | ✔ | Fintech | fis.wd5 / `SearchJobs` | Workday | ✔ | Associate I | P2 · V1 | |
| Accenture | ✔ | Services | accenture.wd103 / `AccentureCareers` | Workday | ✔ | Campus MyZone | P2 · V1 | Keyword queries only |
| Adobe | ✗ | Product/AI | adobe.wd5 / `external_experienced` | Workday | ✔ | — | P2 · V1 | Noida/Bengaluru |
| Salesforce | ✗ | Product/AI | salesforce.wd12 / `External_Career_Site` | Workday | ✔ | AMTS (Bengaluru) | P2 · V1 | |
| Druva | ✔ | SaaS | Greenhouse `druva` | Greenhouse | ✔ (API) | — | P2 · V1 | All current roles senior |
| Avalara | ✔ | Fintech/SaaS | careers.avalara.com/api/jobs | Jibe | ✔ (API) | — | P2 · V1 | 0 tech roles right now |
| Mindtickle (add) | ✔ | AI SaaS | Lever `mindtickle` | Lever | ✔ (API) | — | P2 · V1 | |
| VOIS (add) | ✔ | GCC/AI | opportunities.vodafone.com | SuccessFactors | sitemap ✔ | Graduate trainee (reported) | P1 · V1.5 | |
| Siemens / Eaton / BNY / HSBC / Microsoft | mixed | GCC/BFSI/Product | Eightfold | Eightfold | spike | Siemens GTE | P2–P3 · V1.5 | |
| John Deere / SAP | ✔ / ? | GCC/Product | SuccessFactors CSB | SuccessFactors | sitemap | — | P2 · V1.5 | |
| Oracle / Icertis (add) | ? / ✔ | Product | Oracle Recruiting | ORC | spike | — | P3/P2 · V1.5 | |

---

## E. Architecture decisions and verdicts

### E1. Eligibility → Fit → Preference → Urgency
**Verdict: correct concept, needs three fixes.**
1. Add a third outcome, **`review`**, between accept and reject. It covers the ambiguous cases ("Associate Engineer", missing experience plus a generic title, DB-style "Associate") so they neither get silently dropped nor sit among the strong matches.
2. **Location is a preference, not fit.** "Does this role match me" and "do I want to work there" are different questions.
3. **Urgency is mostly flat in a new-jobs-only daily digest.** Everything is ≤24h old *from Veyra's point of view*. Urgency matters for three cases: jobs first seen long after they were posted (stale), deadlines, and nudging unapplied strong matches. So it's a small adjustment and a flag, not a scoring pillar.

### E2. The 25/30/20/15/10 weights
**Verdict: wrong as specified.**
- **Skills at 30 is too high.** Many inputs (alert emails, Workday list rows) have no description, and keyword overlap rewards buzzword-stuffed JDs.
- **"Career relevance" duplicates role alignment** and is impossible to define deterministically.
- **Location doesn't belong in fit** (see E1).
- **Nothing handled unknowns.** A missing JD would have zeroed 30 points.

**Replacement (Fit, 0–100):**

| Component | Points | Logic |
|---|---|---|
| Role match | 50 | Primary 50 · Adjacent 35 · Backup 20 · Ambiguous 25 (35 if the JD shows ≥2 core skills) · Unrelated → rejected at the gate |
| Experience match | 25 | Explicit fresher / new grad / 0–1 / intern / trainee 25 · 0–2 22 · unstated + entry-level title token (I, AMTS, Graduate, Trainee) 20 · unstated, no signal 14 · 1–3 or "2 years" 10 · "3+ preferred" 6 · (3+ *required* → rejected) |
| Skill evidence | 25 | Weighted overlap (core skills weight 2, others 1), capped at 8 points of evidence. **No JD → 12 (neutral) + flag "no JD"** |

Role gets the most weight because titles are the most reliable signal you'll have. Experience comes next because it's the fresher-specific discriminator. Skills are real but noisy.

**Preference (bounded, −10 … +15):** location (Pune +8, Mumbai +5, Bangalore +3, other India/remote-India +1, unknown 0) + salary (0/+2/+4) + company boost (0…+3, per company) + internship-with-PPO (+2) − availability mismatch (−5, "immediate joiners" only). The total is clipped to the bounds.

**Urgency adjustment:** HIGH +3, MEDIUM +1, LOW 0, STALE −8, computed from the *best-trusted* date (§E9).

**Ordering (the key invariant):**
- Jobs are placed into **bands by fit alone**: Strong ≥ 80, Good 65–79, Review 55–64 or decision=review. Below 55, they appear only in the CSV attachment.
- **Within a band**, they're sorted by `rank = fit + preference + urgency_adj`.
- Consequence: salary, company type and location can reorder jobs *within* a quality band but can never lift a weaker-fit job above a stronger one.
- If you later decide Pune must dominate everything, flip `ordering: rank` in config.

Worked checks (these become test fixtures):

| Case | Role | Exp | Skills | Fit | Band | Pref | Rank |
|---|---|---|---|---|---|---|---|
| Pune "AI/ML Engineer – Freshers", JD: Python, ML, SQL, TF, Docker | 50 | 25 | 25 | 100 | Strong | +8 | 111 |
| Pune "Python Developer" 0–2y, JD: Python, Django, REST, SQL, Git, AWS | 35 | 22 | 25 | 82 | Strong | +8 | 93 |
| Bangalore "ML Engineer" 1–3y, JD: Python, ML, SQL (+PyTorch gap) | 50 | 10 | 19 | 79 | Good | +3 | 85 |
| Pune "ML Engineer", "3+ yrs preferred", JD: Python, ML, SQL | 50 | 6 | 19 | 75 | Good | +8 | 86 |
| "Associate Engineer", no JD | 25 | 20 | 12 | 57 | Review | — | — |
| "Data Analyst" 0–2y, ₹12 LPA, JD: Excel, SQL, Power BI | 20 | 22 | 6 | 48 | not in digest | +4 | irrelevant |

(Rank assumes every row was posted within 24h, so urgency is +3, and company boost 0.)

The last row is your "high salary + poor fit must not rank first" requirement, enforced by construction rather than by tuning.

### E3. Salary
**Verdict: correct (preference, never eligibility). One reality check:** almost no Indian postings from these sources disclose pay. Workday India postings essentially never do, and Adzuna's figures for India are often modelled (`salary_is_predicted=1`), which V1 must ignore. Expect "Not disclosed" on 90%+ of rows. That's fine. It means the salary logic is low-stakes and should stay simple:
- Store `kind ∈ {exact, range, estimated, undisclosed}`, `min/max`, `currency`, `period`, the annualised INR value and the source field.
- Bonus: undisclosed 0; below `minimum_preference` 0 (penalty configurable, default 0); ≥ `minimum_preference` +2; ≥ `strong_preference` +4. Use the midpoint of a range, or the single known bound.
- Internship stipends are shown but excluded from the salary bonus (monthly stipends aren't comparable to CTC).
- `estimated` values are stored but **never shown or scored in V1**.

### E4. Company type
**Verdict: correct that it must be modest. I'd go further: don't score company *category* at all in V1.**
- Category ("product/GCC/BFSI/services") is a weak proxy. A Barclays AI Engineer role and an Accenture campus role differ far more than their categories suggest.
- Use it for reporting and digest labels, and give an explicit **per-company boost (0–3)** that you set yourself.
- Since your stated plan is to move to a US-headquartered company via a GCC route, the attribute that actually matters is *"does this employer have a large India engineering centre with internal mobility"*. Encode that as boosts on specific companies (Mastercard, Barclays, Deutsche Bank, Citi, NVIDIA, CrowdStrike, VOIS…), not as "product > services".

### E5. The watchlist as core source
**Verdict: partially correct.** It's the right *precision* layer (early, direct, exact apply links). It's the wrong *coverage* strategy, because 27 of the 48 entries have no cheap V1 adapter and many of those with adapters rarely post fresher roles in Pune. Pair it with Adzuna + alert emails and measure unique contribution per source (§E11) before adding more companies.

### E6. Eligibility rules (hard reject vs review)
**Verdict: mostly correct. Additions:**
- **Batch-year gate (new).** If a posting lists eligible graduation years and 2027 isn't among them → reject (`BATCH_MISMATCH`). If it says "immediate joiners" → accept with −5 preference and a flag.
- **Level ladders (new).** Plain seniority keywords miss these. Examples: Engineer I/II/III, AMTS/MTS/SMTS, and bank titles where Analyst = entry, Associate/AS = review, AVP/VP/Director = reject. These are configurable per company group.
- **Required vs preferred experience:** extract the number *and* the nearest qualifier within the same sentence. "Preferred / nice to have / ideally / a plus / bonus" → preferred. "Must / minimum / at least / required / mandatory" or a bare "3+ years of experience" → required. Required ≥ 3 → reject. Preferred ≥ 3 → accept with 6 experience points.
- **Unrelated role:** reject non-technical titles (sales, HR, recruiter, accountant, customer support, marketing…) *unless* an engineering token is also present. Also reject off-target technical families (ASIC/RTL/analog/mechanical/civil/network ops) through a configurable list.
- **Geography:** reject only when the location is clearly outside India and not remote-India. "Remote" with no scope → accept as Tier 4 with a `remote_unclear` flag.

### E7. Internships and timing (missing from your spec)
Right now (Sep 2026, graduating Aug 2027) the actionable pipeline is:
1. 2027-batch campus and off-campus drives.
2. **6-month internships (Jan–Jul 2027) with a PPO.**
3. Full-time postings that explicitly target 2027 graduates.

Generic "fresher, join immediately" postings mostly become actionable around Q2 2027. So internships are first-class (role tier comes from the title minus "intern", experience 25), PPO gets a small boost, and the profile stores graduation and availability dates. This matters more to your outcomes over the next 9 months than salary does.

### E8. Deduplication
**Verdict: correct layering. Two guardrails to add.**

| Layer | Key | Action |
|---|---|---|
| 1 | `(source, source_job_id)` | Same record; update `last_seen_at` |
| 2 | Canonical apply URL (lowercase host; strip `utm_*`, `gh_src`, `source`, `iis`, `iisn`, `codes`; Workday: drop locale segment and `/apply…` suffix; trailing slash) | Same job; attach another source record |
| 3 | `(company_id, requisition_id)` (Workday `JR…`/`R…` with the `-N` posting suffix normalised; Greenhouse `requisition_id`; Jibe `req_id`) | Same job (multi-location posting of one requisition) |
| 4 | Cross-source only: same canonical company + normalised title (token-set ratio ≥ 92) + same city + dates within 7 days + no conflicting req IDs | Linked as `probable_duplicate`: shown once in the digest, both records kept |

**Guardrails:**
1. **Never fuzzy-merge two records from the same ATS source with different IDs.** That's exactly your "same title, same location, different requisition" case.
2. Company names go through an alias table ("Barclays Global Service Centre" → barclays). Without it, Adzuna and email records never dedupe against ATS records.

### E9. Dates and urgency
**Verdict: the thresholds are fine (≤24h HIGH, 1–3d MEDIUM, 4–7d LOW, >7d STALE); the date assumption is not.**
- Store `published_at` + `published_precision ∈ {exact, day, relative, unknown}` + `retrieved_at`, `first_seen_at`, `last_seen_at`.
- Per-source trust: Lever `createdAt` and Jibe `posted_date` are trusted. Greenhouse uses `first_published` or else `first_seen`, never `updated_at`. Workday uses the detail `startDate`, or else relative text. "30+ Days Ago" → STALE. Alert emails use the email's received time as an upper bound.
- `age = now − best_date`, where `best_date` is the trusted `published_at` or else `first_seen_at`.
- On the baseline run, `first_seen_at` is meaningless, so use `published_at` when known and otherwise mark age "unknown".

### E10. Persistence
**Verdict: you're right that SQLite in a runner isn't persistent. Here's the choice.**

| Option | Verdict |
|---|---|
| Actions cache | ✗ Evicted after 7 days without access; branch-scoped; not a database |
| Artifacts | ✗ Retention-limited; awkward to read back |
| SQLite file committed to git | ✗ Binary blob per commit bloats history; undiffable; no hand edits |
| **JSONL on a dedicated `veyra-state` branch** | ✔ Text, diffable, hand-inspectable, ~KB-scale daily deltas, zero infra |
| Cloud DB (Supabase/Turso…) | ✗ No demonstrated need; adds a secret and a dependency |

Layout:
- `state/jobs.jsonl` (compact, sorted by id, no full JDs; description hash only)
- `state/source_health.json`
- `state/runs.jsonl` (metrics)
- `state/adzuna_budget.json`
- Records not seen for 60 days move to `state/archive/YYYY-MM.jsonl`.

Files *you* edit (`data/applications.yaml`, `data/missed.yaml`) live on `main` next to config. In-run, it's plain Python dicts; no database layer. The workflow uses `concurrency:` so two runs never write at once.

### E11. Source health and coverage
**Verdict: correct principle. Implementation:**
- Per source per run: `status (ok/partial/failed/skipped)`, `retrieved`, `passed_broad_filter`, `eligible`, `new`, `duration`, `http_errors`, `consecutive_failures`, `last_success_at`, `last_error` (truncated).
- **Silent-zero detector:** WARN when `retrieved == 0` and the 7-run median is > 3. This catches the Workday `limit>20` trap, bot blocks and HTML changes.
- **Heartbeat:** a digest goes out *every* day, even "0 new relevant jobs · 7/7 sources OK". A final `if: failure()` workflow step sends "Veyra run failed" via curl. Silence therefore always means the run didn't happen, and GitHub will also email you on workflow failure.
- **Coverage (never "% of all jobs"):** weekly Sunday section with unique jobs per source, the overlap matrix, the share of eligible jobs found *only* by each source, duplicate rate, stale rate, and **missed.yaml recall** (found / total pasted, with rejection reasons).

### E12. Telegram
**Verdict: correct.** Top 8 by default, HTML parse mode, messages split at the 4,096-character limit. Two additions:
1. Attach `veyra_YYYY-MM-DD.csv` (every eligible job with its score breakdown) through `sendDocument`. That's your "see everything" view without building a frontend.
2. A one-line source-health footer.

### E13. Configuration
**Verdict: partially.** Five files is more structure than the content needs; three suffice:
- `config/profile.yaml`: who I am and what I want
- `config/rules.yaml`: gates, scoring, bands, freshness, digest
- `config/sources.yaml`: sources + company watchlist

All three are validated by pydantic, with cross-checks (bands ordered, positive preference caps ≤ 15, role tiers descending). Two honest caveats:
- The *schedule* lives in the workflow YAML (GitHub cron can't read your config).
- Don't touch weights for the first two weeks. Tune from `veyra explain` output on real misses, not from intuition.

### E14. AI
**Verdict: correct to exclude from V1.** The first likely real failure case is skill/requirement extraction from messy JDs and ambiguous titles; it will show up in `review` volume and `missed.yaml`. If you add an LLM later:
- Send only the JD text, never your profile.
- Keep it behind an interface with a deterministic fallback.
- Check the free-tier data-use terms: free API tiers from some providers may use prompts for product improvement.

---

## F. Configuration structure (final)

```text
config/
  profile.yaml     # identity-free: target roles, skills, experience window, graduation, locations, salary prefs
  rules.yaml       # gates, level ladders, scoring points, bands, freshness, digest options
  sources.yaml     # source toggles + budgets + company watchlist (ATS ids, aliases, boosts)
data/
  applications.yaml  # you edit: saved/applied/oa/interview/rejected/offer/ignored(+reason)
  missed.yaml        # you edit: URLs of relevant jobs Veyra didn't show you
.github/workflows/veyra.yml   # schedule (cron) lives here
CONFIGURATION.md             # "to change X, edit Y"
```

The full schemas are in the handoff (§3).

---

## G. Testing plan

- **Unit (pure functions):** location parsing, experience parsing (required vs preferred), title → role tier, level ladders, skill matching, salary parsing/annualising, batch-year extraction, date precision.
- **Invariant tests:**
  - Salary never changes `decision`.
  - Preference never moves a job across fit bands.
  - Preference stays within [−10, +15].
  - Two same-source records with different IDs are never merged.
- **Golden fixtures:** your 20 cases plus 6 more (bank "Associate", Engineer III, batch mismatch, Workday "30+ Days Ago", Greenhouse bulk `updated_at`, remote-unclear). Each asserts the decision, band and key reasons.
- **Adapter contract tests** against recorded JSON / `.eml` fixtures; no network in CI.
- **Failure isolation:** an adapter raising mid-run still yields a digest, a health record and a warning line.
- **Persistence round-trip:** load → mutate → save → load is identical, and the output is sorted and stable.
- **Telegram rendering snapshots:** HTML escaping, the 4,096 split, the zero-jobs heartbeat.
- **Config validation:** malformed YAML, unknown keys, invalid bounds.
- **Manual live smoke:** `veyra probe <source>`, never in CI.

---

## H. Cost model

| Item | Usage | Cost |
|---|---|---|
| GitHub Actions (private repo, GitHub Free) | 1 run/day × ~3–6 min ≈ 90–180 min/month of the **2,000 included** ([GitHub](https://docs.github.com/en/billing/concepts/product-billing/github-actions)) | ₹0 |
| State storage | JSONL in git, MB-scale | ₹0 |
| Telegram Bot API | 1–3 messages + 1 document/day | ₹0 |
| Adzuna | ≈24 of 250 calls/day | ₹0 (free developer access; not a promotional tier, but terms can change) |
| Gmail IMAP | dedicated free account | ₹0 |
| LLM | none in V1 | ₹0 |
| Apify | not used | ₹0 |
| **Total** | | **₹0/month** |

Risks to ₹0:
- Adzuna tightening its free terms. Veyra degrades to ATS + email only.
- Making the repo public. Minutes become free, but your profile and state become public. Keep it private.

---

## I. Implementation plan (summary)

11 milestones (M0–M10), each ending in passing tests and a runnable command. The full detail is in the handoff (§14).

1. **M0** Skeleton, config models, `veyra validate-config`
2. **M1** Normalisers (location, experience, title/level, salary, batch)
3. **M2** Gate + fit + preference + urgency + `veyra explain`
4. **M3** JSONL store + 4-layer dedupe + baseline mode
5. **M4** Source runner with isolation/health + Greenhouse, Lever, Jibe
6. **M5** Workday adapter (3 tenants → all 16)
7. **M6** Telegram digest + CSV attachment + health footer
8. **M7** GitHub Actions workflow + state branch + failure alert → **first real daily digest**
9. **M8** Adzuna adapter (budgeted, predicted salary ignored, attribution)
10. **M9** IMAP alert ingestion + LinkedIn parser
11. **M10** Weekly report: overlap, unique contribution, missed.yaml recall, application funnel

**Anti-procrastination gate:** V1.5 work (Eightfold, SuccessFactors, Oracle, Naukri, page watcher) is blocked until Veyra has run for 14 consecutive days **and** you have applied to at least 10 jobs it surfaced. If it isn't producing applications, the fix is source or scoring tuning, not more features.

---

## Sources

- [QDung210/job-hunter](https://github.com/QDung210/job-hunter) · [LeoIvin/naijajobs](https://github.com/LeoIvin/naijajobs) · [DevRohan33/job-radar](https://github.com/DevRohan33/job-radar) · [jdw004/fulltime_newsletter](https://github.com/jdw004/fulltime_newsletter) · [prakhar-17/job-monitor](https://github.com/prakhar-17/job-monitor) · [kalpit118/Job-Scraper](https://github.com/kalpit118/Job-Scraper)
- [JobSpy review](https://jobspipe.dev/blog/jobspy-review) · [Workday/Eightfold silent-zero pitfalls](https://dev.to/juancarlosguti/ask-workdays-public-api-for-100-jobs-and-you-get-zero-with-no-error-54b2) · [Workday CXS endpoint notes](https://cleanjobdata.com/articles/how-to-scrape-workday-job-listings)
- [Greenhouse Job Board API](https://developers.greenhouse.io/job-board.html) · [Lever Postings API](https://github.com/lever/postings-api) · [Ashby posting API](https://developers.ashbyhq.com/docs/public-job-posting-api) · [Oracle Recruiting CE REST](https://docs.oracle.com/en/cloud/saas/human-resources/farws/api-recruiting-ce-job-requisitions.html)
- [Adzuna API overview](https://developer.adzuna.com/overview) · [Adzuna API terms](https://developer.adzuna.com/docs/terms_of_service) · [Adzuna country list (India supported)](https://github.com/folathecoder/adzuna-job-search-mcp)
- [LinkedIn v. Proxycurl](https://www.socialmediatoday.com/news/linkedin-wins-legal-case-data-scrapers-proxycurl/756101/) · [Google app passwords](https://support.google.com/mail/answer/185833?hl=en)
- [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) · [Telegram Bot API](https://core.telegram.org/bots/api)
- [Cohesity completes Veritas acquisition](https://www.techtarget.com/searchdatabackup/news/366617112/Cohesity-completes-acquisition-of-Veritas) · [Arctera spin-off](https://www.techtarget.com/searchdatabackup/news/366615488/Arctera-emerges-as-spinoff-from-Veritas-Cohesity-merger) · [Microsoft India locations](https://careers.microsoft.com/v2/global/en/locations/india.html) · [TCS NQT](https://www.tcs.com/careers/india/tcs-all-india-nqt-hiring) · [2027 drive tracker](https://papersadda.com/article/off-campus-drives-2027-batch-tracker/)
- Per-company evidence URLs are in `veyra_companies_validated.csv`.
