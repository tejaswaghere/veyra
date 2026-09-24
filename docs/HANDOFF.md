# Veyra — Claude Code Handoff Specification (V1)
*Find it early. Apply with intent.* · Phase 0 closed 24 Sep 2026

> **How to use this file.** Put it in the repo at `docs/HANDOFF.md`, together with `docs/PHASE0_REPORT.md` and `docs/companies_validated.csv`. Then tell Claude Code:
>
> *"Read docs/HANDOFF.md fully. Implement milestone M0 only, following §15 Working Rules. Stop when M0's acceptance criteria pass and show me the test output."*
>
> Do one milestone per session. Don't let it run ahead.

---

## 1. Final architecture

```
                ┌──────────── sources (isolated, each with health record) ────────────┐
 GitHub Actions │ workday ×16 │ greenhouse ×2 │ lever ×1 │ jibe ×2 │ adzuna │ email:linkedin │
 cron 01:47 UTC └──────┬───────────────────────────────────────────────────────────────┘
 (07:17 IST)           │ RawPosting
                       ▼
               broad filter (India/remote-India + title matches any role tier; cheap)
                       ▼
               enrich (detail fetch; only survivors; per-source budget)
                       ▼
               normalize  → titles/levels · locations · experience · batch · salary · dates · company alias
                       ▼
               dedupe (4 layers) against JSONL state → JobRecord (+ SourceRecords)
                       ▼
               evaluate: GATE (accept|review|reject+reasons) → FIT (0–100) → PREFERENCE (−10…+15) → URGENCY
                       ▼
               select NEW (never notified) → band by FIT → sort by rank within band
                       ▼
               Telegram digest (top N + compact lists + health footer) + CSV attachment
                       ▼
               mark notified (only after send succeeds) → write state → commit to `veyra-state` branch
```

Principles:
- Pure functions for everything between the adapters and the digest.
- Adapters are the only code that does I/O besides the store and Telegram.
- A failing source never stops the run.
- A digest is sent every day, even when it's empty.

---

## 2. Repository structure

```
veyra/
├─ pyproject.toml              # python>=3.12; deps in §15
├─ README.md                   # what it is, how to run locally, how to set secrets
├─ CONFIGURATION.md            # "If I want to change X, edit Y" table (kept in sync with schema)
├─ docs/
│  ├─ HANDOFF.md  PHASE0_REPORT.md  companies_validated.csv
├─ config/
│  ├─ profile.yaml  rules.yaml  sources.yaml
├─ data/                        # user-edited, lives on main
│  ├─ applications.yaml  missed.yaml
├─ src/veyra/
│  ├─ __init__.py  __main__.py  cli.py  runner.py  clock.py  http.py  health.py  dedupe.py
│  ├─ models.py                 # dataclasses / enums in §4
│  ├─ config/  models.py (pydantic)  loader.py  validate.py
│  ├─ normalize/ text.py titles.py levels.py locations.py experience.py batch.py skills.py salary.py dates.py company.py urls.py
│  ├─ evaluate/ gate.py fit.py preference.py urgency.py pipeline.py explain.py
│  ├─ sources/ base.py registry.py broad_filter.py workday.py greenhouse.py lever.py jibe.py adzuna.py
│  │  └─ email_alerts/ imap_client.py linkedin.py
│  ├─ store/ jsonl_store.py
│  ├─ digest/ render.py telegram.py csv_export.py
│  └─ reports/ weekly.py missed.py applications.py
├─ tests/
│  ├─ unit/ …  adapters/ …  golden/ test_golden_cases.py  invariants/ …
│  └─ fixtures/ workday/ greenhouse/ lever/ jibe/ adzuna/ email/*.eml  jobs/*.yaml (golden cases)
└─ .github/workflows/ veyra.yml  ci.yml
```

State lives on branch **`veyra-state`**, checked out at `.state/` during runs:
```
state/jobs.jsonl  state/source_health.json  state/runs.jsonl  state/adzuna_budget.json  state/archive/YYYY-MM.jsonl
```

---

## 3. Configuration structure (defaults to ship)

### 3.1 `config/profile.yaml`
```yaml
version: 1
candidate:
  batch_year: 2027
  graduation: "2027-08"
  available_fulltime_from: "2027-07"
  open_to_internships: true
  internship_available_from: "2027-01"

roles:                      # matched against normalised title (lowercase, word-boundary regex allowed)
  primary:   ["machine learning", "\\bml\\b", "\\bai\\b", "artificial intelligence", "deep learning",
              "computer vision", "\\bnlp\\b", "natural language", "\\bllm", "generative", "gen ?ai",
              "data scien", "applied scientist"]
  adjacent:  ["python", "back ?-?end", "software engineer", "software developer", "software development engineer",
              "\\bsde\\b", "data engineer", "data science engineer", "automation engineer", "ai applications"]
  backup:    ["data analy", "\\bbi\\b", "business intelligence", "analytics engineer", "reporting analyst"]
  ambiguous: ["associate engineer", "graduate engineer", "engineer trainee", "technology analyst",
              "programmer analyst", "member of technical staff", "associate consultant", "full ?-?stack",
              "\\banalyst\\b", "\\bengineer\\b", "\\bdeveloper\\b"]
  include_backup_roles: true

skills:
  core:  [python, sql, machine learning]                      # weight 2
  other: [pandas, numpy, scikit-learn, tensorflow, xgboost, aws, docker, flask, django,
          rest api, git, mongodb, opencv, computer vision, generative ai, data analysis]   # weight 1
  watch: [pytorch, kubernetes, spark, langchain, rag, llm, java, go, c++, azure, gcp,
          airflow, kafka, power bi, tableau, fastapi]          # only used to show "Gap"
  aliases:
    machine learning: ["\\bml\\b", "machine-learning"]
    scikit-learn: [sklearn, "scikit learn"]
    rest api: ["rest apis?", restful]
    generative ai: ["gen ?ai", "generative"]
    computer vision: ["\\bcv\\b(?! ?/ ?resume)"]
    aws: ["amazon web services"]

experience:
  target_max_years: 2        # 0–2 ideal
  hard_reject_required_min_years: 3

locations:
  tiers:
    1: {label: Pune,      bonus: 8, match: [pune, pimpri, chinchwad, pcmc, hinjewadi, hinjawadi, kharadi, magarpatta,
                                            hadapsar, baner, balewadi, "viman nagar", yerwada, aundh, wakad, talawade]}
    2: {label: Mumbai,    bonus: 5, match: [mumbai, "navi mumbai", thane, airoli, powai, vikhroli, belapur, goregaon]}
    3: {label: Bangalore, bonus: 3, match: [bangalore, bengaluru, whitefield, "electronic city"]}
    4: {label: Other India / Remote India, bonus: 1,
        match: [hyderabad, chennai, noida, gurugram, gurgaon, delhi, kolkata, ahmedabad, kochi,
                trivandrum, indore, coimbatore, jaipur, chandigarh, india]}
  remote_india_tier: 4
  remote_unscoped_tier: 4      # "Remote" with no country → tier 4 + flag remote_unclear
  reject_outside_india: true

salary:
  enabled: true
  mode: preference             # the only valid value in V1 (validator rejects anything else)
  currency: INR
  minimum_preference: 600000   # annual
  strong_preference: 1000000
  bonus_at_minimum: 2
  bonus_at_strong: 4
  below_minimum_penalty: 0
  undisclosed_bonus: 0
  use_estimated: false         # V1: must be false (validator enforces)
  score_internship_stipends: false
```

### 3.2 `config/rules.yaml`
```yaml
version: 1
gates:
  seniority_reject: ["\\bsenior\\b", "\\bsr\\.?\\b", "\\blead\\b", "\\bprincipal\\b", "\\bstaff\\b", "\\bmanager\\b",
                     "\\bdirector\\b", "\\bhead\\b", "\\barchitect\\b", "\\bvp\\b", "vice president", "\\bavp\\b", "\\bchief\\b"]
  seniority_exceptions: ["member of technical staff"]   # handled by the mts_style ladder instead
  multi_level_titles_review: true      # "Senior/Software Engineer" → review, not reject
  entry_level_title_tokens: ["associate software engineer", "associate engineer", "\\bgraduate\\b", trainee,
                             "\\bjunior\\b", "\\bjr\\.?\\b", "new grad", "university grad", "early career"]
                                       # bank ladder takes precedence for bank companies (Associate ≠ entry there)
  non_technical_reject: [sales, "account executive", "account manager", recruiter, "talent acquisition", "\\bhr\\b",
                         payroll, accountant, "customer support", "customer success", marketing, legal, "business development",
                         "instructional designer", treasury]
  off_target_technical_reject: [asic, "\\brtl\\b", "physical design", "formal verification", analog, "layout design",
                                "memory circuit", pcie, mechanical, civil, electrical, hvac, "network engineer"]
  technical_override_tokens: [engineer, developer, scientist, "data", "\\bml\\b", "\\bai\\b", software]
  level_ladders:
    roman:      {"i": entry, "1": entry, "ii": review, "2": review, "iii": reject, "iv": reject, "v": reject}
    mts_style:  {amts: entry, mts: review, "member of technical staff": review, smts: reject, lmts: reject, pmts: reject}
    bank:
      companies: [barclays, deutsche-bank, citi, ubs, hsbc, bny]
      titles: {"graduate analyst": entry, analyst: entry, "\\bas\\b": review, associate: review,
               avp: reject, "assistant vice president": reject, "\\bvp\\b": reject, director: reject}
  experience:
    preferred_markers: [preferred, "nice to have", ideally, "a plus", "is a plus", bonus, desirable, advantageous]
    required_markers: [must, minimum, "at least", required, mandatory, "should have", need]
    fresher_markers: [fresher, freshers, "new grad", "new college grad", "recent graduate", "graduate engineer",
                      "graduate trainee", "entry level", "entry-level", "early career", campus, trainee, apprentice,
                      apprenticeship, internship, intern]
  batch:
    enabled: true
    immediate_joiner_markers: ["immediate joiner", "immediate joining", "join immediately", "immediately available"]

fit:
  role_points: {primary: 50, adjacent: 35, backup: 20, ambiguous: 25, ambiguous_with_skill_evidence: 35}
  ambiguous_skill_evidence_min_core: 2
  experience_points: {explicit_fresher: 25, zero_to_two: 22, entry_level_title_unstated: 20,
                      unstated: 14, stretch: 10, preferred_3plus: 6}
  skills: {max_points: 25, core_weight: 2, other_weight: 1, saturation: 8, no_description_points: 12,
           partial_description_floor: 12}   # e.g. Adzuna snippets: max(floor, computed)

preference:
  cap_min: -10
  cap_max: 15
  internship_ppo_bonus: 2
  immediate_joiner_penalty: -5

urgency:
  hours: {high: 24, medium: 72, low: 168}
  adjust: {high: 3, medium: 1, low: 0, stale: -8, unknown: 0}

bands: {strong: 80, good: 65, review: 55}
ordering: band_then_rank          # or: rank

digest:
  top_n: 8                        # detailed entries (strong first, then good)
  compact_good_max: 5
  review_max: 5
  attach_csv: true
  send_when_empty: true           # heartbeat
  timezone: Asia/Kolkata
  show_gaps: true
```

### 3.3 `config/sources.yaml`
```yaml
version: 1
http:
  user_agent: "Veyra/0.1 (personal job alerts; low volume)"
  timeout_seconds: 20
  per_host_min_interval_seconds: 1.0
  max_retries: 2
sources:
  greenhouse: {enabled: true, fetch_pay_transparency: false}
  lever:      {enabled: true}
  jibe:       {enabled: true, page_limit: 100, max_pages: 5}
  workday:    {enabled: true, page_size: 20, max_pages_full: 15, max_pages_per_query: 3,
               max_detail_fetches_per_company: 25, global_backoff_seconds: 60}
  adzuna:
    enabled: true
    country: in
    max_days_old: 2
    results_per_page: 50
    budget: {per_day: 40, per_week: 900, per_month: 2300}   # below Adzuna defaults 250/1000/2500
    what: ["machine learning engineer", "ai engineer", "data scientist", "python developer",
           "software engineer fresher", "data engineer", "computer vision", "nlp engineer"]
    where: [Pune, Mumbai, Bangalore]
  email_alerts:
    enabled: false                  # turned on in M9
    imap_host: imap.gmail.com
    mailbox: INBOX
    lookback_days: 2
    parsers:
      linkedin: {enabled: true, senders: ["jobalerts-noreply@linkedin.com"]}   # verify against your own alert headers

companies:            # generated in M0 from docs/companies_validated.csv, then hand-maintained here
  - id: redhat
    name: Red Hat
    aliases: ["red hat", "redhat", "red hat india"]
    category: product            # reporting/labels only – NOT scored
    boost: 1                     # 0..3, your explicit preference
    enabled: true
    source: {type: workday, host: redhat.wd5.myworkdayjobs.com, tenant: redhat, site: jobs, mode: full}
  - id: citi
    name: Citi
    aliases: [citi, citibank, citigroup, "citicorp services india"]
    category: bfsi_gcc
    boost: 2
    enabled: true
    source: {type: workday, host: citi.wd5.myworkdayjobs.com, tenant: citi, site: "2", mode: search,
             search_texts: ["machine learning", "data scientist", "python", "software engineer", "analyst"]}
  - id: pubmatic
    name: PubMatic
    aliases: [pubmatic]
    category: product
    boost: 1
    enabled: true
    source: {type: greenhouse, board: pubmatic}
  - id: cybage
    name: Cybage
    aliases: [cybage, "cybage software"]
    category: product_engineering
    boost: 0
    enabled: true
    source: {type: none}         # watchlist-only: recognised in Adzuna/email results
```
**V1 source assignments** (all IDs are in the CSV). Use `mode: search` for Citi, Barclays, Deutsche Bank, Accenture, Salesforce, Adobe and Fiserv; `mode: full` for the rest.
- Workday: nvidia, redhat, broadcom, cohesity (site TBD, verify in M5), arctera, crowdstrike, mastercard, fiserv, barclays, deutsche-bank, citi, fis, adobe, salesforce, accenture, qualys
- Greenhouse: pubmatic, druva
- Lever: mindtickle
- Jibe: zs (`https://jobs.zs.com`), avalara (`https://careers.avalara.com`)
- Every other company: `type: none`

### 3.4 Validation rules (`veyra validate-config`)
- Unknown keys are errors (pydantic `extra="forbid"`). YAML parse errors show file + line.
- `role_points.primary > adjacent > backup`; `ambiguous ≤ ambiguous_with_skill_evidence ≤ adjacent`.
- `role_points.primary + max(experience_points) + skills.max_points == 100`.
- `bands.strong > bands.good > bands.review`, all in 0..100.
- `-20 ≤ preference.cap_min < 0 < preference.cap_max ≤ 20`.
- `salary.mode == "preference"`, `salary.use_estimated == false`, `strong_preference ≥ minimum_preference`.
- Location tier bonuses are non-increasing by tier; company `boost` is in 0..3; company `id`s are unique slugs.
- Workday entries have host/tenant/site; `mode: search` requires non-empty `search_texts`.
- Every regex compiles.
- Secrets never appear in config (reject any key named `*token*`, `*password*`, `*key*`).

### 3.5 Secrets (GitHub Secrets / local `.env`, never committed)
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `GMAIL_USER`, `GMAIL_APP_PASSWORD` (a dedicated alerts-only Gmail account with 2-Step Verification).

---

## 4. Data models (`src/veyra/models.py`)

```python
class DatePrecision(StrEnum): EXACT="exact"; DAY="day"; RELATIVE="relative"; UNKNOWN="unknown"
class SalaryKind(StrEnum): EXACT="exact"; RANGE="range"; ESTIMATED="estimated"; UNDISCLOSED="undisclosed"
class RoleTier(StrEnum): PRIMARY="primary"; ADJACENT="adjacent"; BACKUP="backup"; AMBIGUOUS="ambiguous"; NONE="none"
class Decision(StrEnum): ACCEPT="accept"; REVIEW="review"; REJECT="reject"
class Band(StrEnum): STRONG="strong"; GOOD="good"; REVIEW="review"; BELOW="below"
class UrgencyTier(StrEnum): HIGH="high"; MEDIUM="medium"; LOW="low"; STALE="stale"; UNKNOWN="unknown"
class Completeness(StrEnum): FULL="full"; SEARCH="search"; STREAM="stream"   # FULL lets us infer closures

@dataclass(frozen=True)
class SalaryRaw:
    min: float | None; max: float | None; currency: str | None
    period: Literal["year","month","day","hour"] | None
    is_estimated: bool; source_field: str

@dataclass(frozen=True)
class RawPosting:                       # adapter output – no interpretation beyond field mapping
    source: str                         # "workday:redhat" | "greenhouse:pubmatic" | "adzuna" | "email:linkedin"
    source_job_id: str
    title: str
    company_name: str | None
    company_id: str | None              # known for company-specific sources
    locations_raw: tuple[str, ...]
    url: str                            # public posting page
    apply_url: str | None
    description_text: str | None        # plain text (HTML stripped); None if not fetched
    description_is_partial: bool        # e.g. Adzuna snippet
    published_at: datetime | None       # UTC
    published_precision: DatePrecision
    posted_relative_text: str | None    # Workday "Posted 3 Days Ago"
    salary_raw: SalaryRaw | None
    employment_type: str | None         # full_time | intern | contract | apprentice | None
    remote_hint: str | None
    requisition_id: str | None
    retrieved_at: datetime
    extra: Mapping[str, Any]

@dataclass(frozen=True)
class Location: raw: str; city: str | None; country: str | None; tier: int | None; remote: Literal["no","india","global","unclear"]

@dataclass(frozen=True)
class ExperienceReq:
    min_years: float | None; max_years: float | None
    requirement: Literal["required","preferred","unspecified"]
    fresher_signals: tuple[str, ...]; conflict: bool; evidence: str | None

@dataclass(frozen=True)
class Salary:
    kind: SalaryKind; min: float | None; max: float | None; currency: str | None; period: str | None
    annual_inr_min: float | None; annual_inr_max: float | None; source_field: str | None

@dataclass(frozen=True)
class NormalizedJob:
    raw: RawPosting
    company_id: str | None; company_display: str
    title_clean: str; role_tier: RoleTier; role_match: str | None
    level: Literal["entry","review","reject","unknown"]; level_evidence: str | None; multi_level: bool
    locations: tuple[Location, ...]; best_tier: int | None
    experience: ExperienceReq
    batch_years: tuple[int, ...]; immediate_joiner: bool
    is_internship: bool; has_ppo: bool
    skills_matched: tuple[str, ...]; skills_gap: tuple[str, ...]; skill_evidence_points: float
    salary: Salary
    canonical_url: str; req_id_norm: str | None

@dataclass(frozen=True)
class Evaluation:
    decision: Decision; reasons: tuple[str, ...]          # codes, e.g. SENIORITY, EXPERIENCE_REQUIRED, BATCH_MISMATCH
    fit_role: int; fit_experience: int; fit_skills: int; fit: int
    pref_location: int; pref_salary: int; pref_company: int; pref_program: int; pref_availability: int; preference: int
    urgency: UrgencyTier; urgency_basis: Literal["published","first_seen","email","unknown"]; age_hours: float | None
    urgency_adj: int; rank: int; band: Band; flags: tuple[str, ...]   # no_jd, remote_unclear, multi_level, stale, …

@dataclass
class SourceRef:
    source: str; source_job_id: str; url: str; first_seen_at: datetime; last_seen_at: datetime

@dataclass
class JobRecord:                         # one line in state/jobs.jsonl
    veyra_id: str                        # "vy_" + sha1(identity_key)[:10], identity key fixed at creation
    company_id: str | None; company_display: str; title: str
    locations: list[str]; best_tier: int | None
    canonical_url: str; req_ids: list[str]
    published_at: datetime | None; published_precision: DatePrecision
    first_seen_at: datetime; last_seen_at: datetime
    sources: list[SourceRef]
    probable_duplicate_of: str | None
    status: Literal["open","closed_suspected"]; missing_full_runs: int
    description_hash: str | None
    last_eval: dict                      # compact: decision, band, fit, rank, reasons, flags,
                                         # fit_parts, pref_parts, role_tier, role_match,
                                         # exp{min,max,requirement,evidence}, skills_matched, skills_gap,
                                         # salary_display, urgency_basis, is_internship, remote,
                                         # evaluated_at, config_hash
    notified_at: datetime | None; baseline: bool

@dataclass
class SourceHealth:
    source: str; status: Literal["ok","partial","failed","skipped","warn_zero"]
    retrieved: int; passed_broad_filter: int; enriched: int; eligible: int; new: int
    duration_s: float; http_errors: int; consecutive_failures: int
    last_success_at: datetime | None; last_error: str | None; recent_retrieved: list[int]   # last 7 runs
```
`applications.yaml` entry: `{job: vy_xxxxxxxxxx, status: saved|applied|oa|interview|rejected|offer|ignored, date: YYYY-MM-DD, ignored_reason?: not_relevant|location|seniority|company|other, note?: str}`
(`ignored` is renamed to `skipped` effective in M11, when storage moves to `state/actions.jsonl` events.)
`missed.yaml` entry: `{url: str, company?: str, title?: str, found_on?: str, date: YYYY-MM-DD}`

---

## 5. Source adapter interface (`sources/base.py`)

```python
class SourceError(Exception): ...          # expected, reportable failures (HTTP 4xx/5xx, parse errors)

class SourceAdapter(ABC):
    kind: ClassVar[str]                     # "workday", "greenhouse", …
    completeness: ClassVar[Completeness]

    def __init__(self, cfg: SourceCfg, company: CompanyCfg | None, http: HttpClient, clock: Clock): ...
    @property
    def name(self) -> str: ...              # "workday:redhat"

    @abstractmethod
    def list_postings(self) -> Iterator[RawPosting]:
        """Yield list-level postings. Raise SourceError on failure. Never swallow errors to return []."""

    def enrich(self, p: RawPosting) -> RawPosting:
        """Optional detail fetch (description, exact date, all locations). Called only for broad-filter survivors,
        up to the per-source budget. Per-item failures → return p unchanged and count an error (status=partial)."""
        return p
```
Runner contract (`runner.py`):
- Each adapter runs inside `try/except Exception`, and a failure produces a `SourceHealth(status="failed")` record.
- An anomaly check then applies: `warn_zero` if `retrieved == 0` and the median of `recent_retrieved` is > 3.
- `HttpClient` provides a per-host minimum interval, timeouts, retries (on connect errors, 5xx and 429 with `Retry-After`) and an honest UA. It never logs secrets or query strings containing keys.
- There is no network access in tests: `HttpClient` is injected, and tests use `respx` or recorded fixtures.

---

## 6. Initial sources / adapters (V1)

**Before writing any parser:** run `veyra probe <source> --record` once live to save the real response into `tests/fixtures/<kind>/`. Then write the parser against the recorded fixture. Don't trust field names in this document over the recorded payload.

**Workday** (`completeness = FULL` if `mode: full`, else `SEARCH`)
- List: `POST https://{host}/wday/cxs/{tenant}/{site}/jobs`
  - JSON body `{"appliedFacets": {}, "limit": 20, "offset": n, "searchText": q}`
  - **`limit` must be ≤ 20**: larger values silently return nothing.
  - Paginate until `offset ≥ total`, an empty page, or the page cap.
- `mode: search`: one query per `search_texts` entry, capped by `max_pages_per_query`; dedupe by `externalPath` within the run.
- Row fields: `title`, `externalPath`, `locationsText` (may be "2 Locations"), `postedOn` (relative), `bulletFields` (unreliable req id).
- Posting URL: `https://{host}/{site}{externalPath}`. Detail: `GET https://{host}/wday/cxs/{tenant}/{site}{externalPath}` → `jobPostingInfo.{jobDescription (HTML), startDate, location, additionalLocations, jobReqId, timeType}`.
- `postedOn` → date:
  - Today = 0d, Yesterday = 1d, "N Days Ago" = Nd, all precision `relative`.
  - "30+ Days Ago" → age ≥ 30d → STALE.
  - The detail `startDate` overrides these with precision `day`.
- On 429: one global Workday backoff (`global_backoff_seconds`) shared across tenants, then continue. A second 429 marks the source `partial` and moves on.
- On 422: retry once with hyphens in the tenant replaced by underscores.

**Greenhouse** (`FULL`)
- `GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true`.
- Map `id`, `title`, `location.name`, `absolute_url`, `requisition_id`, `content` (HTML-escaped HTML → text), and `first_published` if present.
- **Never use `updated_at` as the posting date.**
- `pay_input_ranges` only if `fetch_pay_transparency` (off by default).

**Lever** (`FULL`)
- `GET https://api.lever.co/v0/postings/{site}?mode=json`.
- Map `id`, `text`, `categories.location`, `allLocations` (if present), `categories.commitment` → employment type, `createdAt` (ms, exact), `hostedUrl`, `applyUrl`, `descriptionPlain` + lists, `workplaceType`, and `salaryRange` → `SalaryRaw` (exact/range).

**Jibe / iCIMS** (`SEARCH`)
- `GET {base}/api/jobs?location=Pune&limit=…&page=…`; also query "India" to catch other cities.
- Verified fields: `req_id`, `title`, `description`, `location_name`, `city`, `country`, `posted_date`, `apply_url`, `employment_type`, `slug`.
- The response envelope isn't verified yet: inspect the recorded fixture.

**Adzuna** (`STREAM`)
- `GET https://api.adzuna.com/v1/api/jobs/in/search/{page}?app_id&app_key&what&where&max_days_old&sort_by=date&results_per_page=50`.
- Map `id`, `title`, `company.display_name`, `location.display_name` / `area`, `description` (**partial**), `created` (exact), `redirect_url`, `contract_time` / `contract_type`, and `salary_min` / `salary_max`.
- **If `salary_is_predicted == "1"` → `SalaryRaw.is_estimated = True`**: stored, never scored or shown.
- Budget: check and increment `state/adzuna_budget.json` before every call. When the budget is exhausted, status becomes `skipped` with a reason.
- The digest adds "Jobs by Adzuna" whenever any shown job came from Adzuna.

**Email alerts: LinkedIn** (`STREAM`, M9)
- IMAP SSL to `imap.gmail.com:993`; `select(mailbox, readonly=True)`; `SEARCH SINCE <date> FROM <sender>`; `FETCH BODY.PEEK[]`.
- Parse the HTML with selectolax. Job cards are anchors whose href contains `/jobs/view/<digits>`. Extract the id, title, company and location from the card text, with a regex fallback on plain text.
- `url = https://www.linkedin.com/jobs/view/<id>/` (tracking stripped); `published_at` = the email `Date` (precision `day`, basis `email`); `description_text = None`.
- **Never fetch LinkedIn pages.** Zero parsed jobs from ≥1 matching email → `warn_zero` + a "parser may be broken" line in the digest.

**Broad filter** (before enrich; cheap): keep if (any location is India / India-remote / unscoped-remote **or** the location is unknown) **and** the title matches any role tier (including ambiguous). Everything else is dropped and counted only.

---

## 7. Eligibility rules (`evaluate/gate.py`)

Evaluate in this order. The first hard reject wins. Always record every reason code that fired.

1. `OUTSIDE_INDIA`: all parsed locations are outside India and none is remote-india/unclear (when `reject_outside_india`). Careful: "IN" can mean Indiana. Treat it as India only with an India city match or `IND`.
2. `NON_TECHNICAL`: title matches `non_technical_reject` and no `technical_override_tokens`.
3. `OFF_TARGET_ROLE`: title matches `off_target_technical_reject` **or** `role_tier == NONE`.
4. `SENIORITY`: title matches `seniority_reject`, *unless* it's a multi-level alternation ("Senior/Software Engineer", "Principal/Senior/Software Engineer" containing a non-senior option). Those become → **review** with flag `multi_level`.
5. `LEVEL`: the level ladder yields `reject` (Engineer III, SMTS, AVP, VP). A ladder result of `review` → decision review (DB "AS", bank "Associate", MTS, Engineer II).
6. `EXPERIENCE_REQUIRED`: a *required* statement with `min_years ≥ hard_reject_required_min_years`.
   - If fresher markers also appear → `conflict=True` → **review**, not reject.
   - A *preferred* 3+ → accept (6 experience points).
7. `BATCH_MISMATCH`: the posting lists explicit graduation years and `batch_year` isn't among them. Year ranges like "2024–2026" are expanded.
8. Ambiguous-role rule: `role_tier == AMBIGUOUS` and the core-skill evidence is below `ambiguous_skill_evidence_min_core` → **review**.
9. Otherwise → **accept**.

Experience parsing (`normalize/experience.py`):
- Patterns: `N+ yrs/years`, `N-M`, `N to M`, `minimum/at least N`, `N years of (relevant|professional)? experience`.
- Only count numbers within ~60 chars of `experience|exp|yrs`.
- Ignore age/tenure phrases ("years old", "years of history", "N-year degree").
- Qualifier = the nearest preferred/required marker in the same sentence. A bare "N+ years of experience" = required.
- With multiple statements, take the lowest *required* minimum. Record the evidence sentence for `explain`.

---

## 8. Scoring rules (`evaluate/fit.py`, `preference.py`, `urgency.py`)

**Fit (0–100)** = role + experience + skills. The points come from `rules.yaml`.
- **Role:** the tier of the first matching list, checked in order primary → adjacent → backup → ambiguous, on the cleaned title (seniority, level and employment tokens stripped). Internship and trainee titles take the tier of their stem ("AI/ML Intern" → primary).
- **Experience:**
  - `explicit_fresher` (fresher markers, 0–1, intern, trainee, apprentice, new grad)
  - `zero_to_two` (range min 0 and max ≤ 2)
  - `entry_level_title_unstated` (no years stated, and the ladder says entry or `entry_level_title_tokens` match)
  - `unstated`
  - `stretch` (min 1–2, or ranges like 1–3)
  - `preferred_3plus`
- **Skills:**
  - With a full JD: `min(max_points, max_points × weighted_hits / saturation)`, rounded half-up. Core hits count 2, other hits 1, each skill at most once, aliases included.
  - With a partial JD (Adzuna): `max(partial_description_floor, computed)`.
  - With no JD: `no_description_points` + flag `no_jd`.
  - `skills_gap` = `watch` skills present in the JD.

**Preference** = location + salary + company + program + availability, clipped to [cap_min, cap_max].
- **Location:** the bonus of the best tier among the job's locations; unknown → 0 + flag `location_unknown`.
- **Salary** (§9).
- **Company:** the company's `boost` (0–3). Category is never scored.
- **Program:** `internship_ppo_bonus` if the internship mentions PPO / pre-placement offer / conversion.
- **Availability:** `immediate_joiner_penalty` if immediate-joiner markers appear and the role isn't an internship.

**Urgency:**
- `best_date` = `published_at` when the source's date is trusted; else the email date (for email sources); else `first_seen_at` (except on the baseline run, where it's `unknown`).
- Tiers by age hours: ≤24 HIGH, ≤72 MEDIUM, ≤168 LOW, >168 STALE. Workday "30+" → STALE.
- `urgency_adj` comes from config. Flag `deadline_soon` if a parsed application deadline is ≤ 3 days away.

**Band and order:**
- Band by **fit only**: ≥strong → STRONG, ≥good → GOOD, ≥review → REVIEW, else BELOW. `decision == review` forces band REVIEW (at most) if fit ≥ review, else BELOW.
- `rank = fit + preference + urgency_adj`.
- The digest orders by `(band order, -rank, -fit, company, title)` when `ordering: band_then_rank`, or by `-rank` alone when `ordering: rank`.
- Rejected jobs never appear in the digest; they appear in the CSV only when `--csv-include-rejected` is passed.

`veyra explain <veyra_id|url|fixture.yaml>` prints every component, each reason code with its evidence text, and the matched and gap skills.

`evaluate/explain.py::explain()` is the single producer of explanation text for CLI and digest.

---

## 9. Salary preference rules (`normalize/salary.py`, `evaluate/preference.py`)

- **Parse only what the source states:** structured fields (Lever `salaryRange`, Greenhouse `pay_input_ranges`, Adzuna min/max) plus explicit text in the JD: "₹6–8 LPA", "6 LPA", "INR 6,00,000 per annum", "₹25,000/month stipend", "CTC 10 lakhs".
- **Never infer.** "Competitive", "best in industry" and similar → `UNDISCLOSED`.
- **Kind:** both bounds → `RANGE` (or `EXACT` if equal); one bound → `EXACT` with the other `None`; source-flagged estimate → `ESTIMATED`.
- **Annualise to INR:** month ×12; lakh/LPA ×100,000; crore ×10,000,000. Non-INR is stored but gets 0 bonus in V1; show it in the original currency.
- **Bonus:**
  - Undisclosed or estimated → `undisclosed_bonus` (0). Estimated values are never displayed or scored when `use_estimated: false`.
  - Internship stipend → 0 when `score_internship_stipends: false` (still displayed as "Stipend ₹25k/mo").
  - Otherwise, value = the midpoint when both bounds are known, else the single bound:
    - ≥ `strong_preference` → `bonus_at_strong` (4)
    - ≥ `minimum_preference` → `bonus_at_minimum` (2)
    - else `below_minimum_penalty` (0)
- **Invariant (tested):** salary never influences `decision` or `band`.

---

## 10. Deduplication rules (`dedupe.py`)

For each normalised job, apply the layers in order. Stop at the first match.
1. `(source, source_job_id)` already in some record's `sources` → same record; update `last_seen_at`.
2. **Canonical URL** match:
   - lowercase scheme and host; drop the fragment; drop query params `utm_*`, `gh_src`, `source`, `src`, `iis`, `iisn`, `codes`, `lang`, `refId`, `trackingId` (keep `gh_jid`: it identifies the job on embedded Greenhouse boards)
   - Workday: remove the `/en-US` locale segment and any `/apply…` suffix
   - LinkedIn: `/jobs/view/<id>/`
   - strip the trailing slash
3. **Requisition:** `(company_id, req_id_norm)`, where `req_id_norm` is uppercased and a Workday `-<n>` posting suffix is stripped (`R-052002-2` → `R-052002`). Attach as another source/location of the same job.
4. **Cross-source probable duplicate:** only when the two records come from *different* source kinds, with
   - the same `company_id` (after alias resolution)
   - `rapidfuzz.fuzz.token_set_ratio(title_a, title_b) ≥ 92`
   - a shared city
   - `|best_date_a − best_date_b| ≤ 7 days`
   - no conflicting req IDs

   Then set `probable_duplicate_of` and show the pair once in the digest (preferring the direct-ATS apply link), keeping both records.

**Hard rule:** two records from the same source kind with different `source_job_id`s are **never** merged by layers 3–4 unless their req IDs match exactly.

`veyra_id` = `"vy_" + sha1(identity_key)[:10]`, where the identity key is (in order of availability) `company_id|req_id_norm`, the canonical URL, or `source|source_job_id`. It's fixed at creation.

---

## 11. Persistence strategy (`store/jsonl_store.py`)

- Load `state/jobs.jsonl` into `dict[veyra_id, JobRecord]` with secondary indexes (source key, canonical URL, company+req).
- Save by writing to a temp file and renaming it, one JSON object per line, **sorted by `veyra_id`**, keys sorted, UTC ISO-8601 timestamps. This keeps diffs stable.
- **Compact records:** no full descriptions in `jobs.jsonl` (store `description_hash` only); `last_eval` holds only the fields listed in §4.
- **JD archive:** `state/jd/YYYY-MM-DD.jsonl.gz`: write-once, accept+review only, `{veyra_id, text}`.
- **Closure inference:** only for `FULL` sources whose run was `ok`. Missing for 3 consecutive such runs → `closed_suspected`. Reappearing → back to `open`.
- **Archive:** records with `last_seen_at` older than 60 days move to `state/archive/YYYY-MM.jsonl`.
- `state/runs.jsonl` gets one summary line per run: counts per source, per band, duplicates linked, duration.
- **Notification ordering:** render → send → **only on success** set `notified_at` → save. If Telegram fails, jobs stay un-notified and are retried the next day. The state is still saved.
- **Baseline mode** (`veyra run --baseline`): ingest everything and mark all current jobs `baseline=true, notified_at=now`. Instead of the normal digest, send a one-time **"Backlog"** message with the top 10 open STRONG/GOOD jobs.
- The workflow checks out `veyra-state` into `.state/`, runs with `--state-dir .state/state`, then commits and pushes that branch with `GITHUB_TOKEN`. `concurrency: {group: veyra-state, cancel-in-progress: false}`.

---

## 12. Telegram format (`digest/render.py`, `digest/telegram.py`)

Use HTML parse mode (escape `& < >` in all dynamic text) with `disable_web_page_preview=true`. Split at ≤ 4,000 characters, only on entry boundaries. Times are shown in IST.

```
<b>Veyra · Morning Radar</b> — Thu 24 Sep
14 new · <b>3 strong</b> · 4 good · 2 to review

🔥 <b>Strong matches</b>
1. <b>Trainee – Associate Software Engineer</b> — Red Hat — Pune
   Fit 88 · ₹ Not disclosed · 🟢 posted today · vy_3f9a2c01d4
   ✓ Python, Linux, Git   △ Kubernetes
   <a href="https://redhat.wd5.myworkdayjobs.com/jobs/job/Pune/…">Apply</a>
2. <b>AI/ML Intern (6 months, PPO)</b> — PubMatic — Pune
   Fit 87 · Stipend ₹30k/mo · 🟡 2d · 🎓 internship · vy_…
   ✓ Python, Machine learning   (no JD details)
   <a href="…">Apply</a>

👍 <b>Good matches</b>
4. Software Engineer I — Mastercard — Pune · Fit 74 · 🟢 today · <a href="…">Apply</a>
5. ML Engineer — Salesforce — Bengaluru · Fit 71 · ₹12–16 LPA · 🟡 3d · <a href="…">Apply</a>

🔎 <b>Review</b> (2): Associate Engineer — FIS — Pune · Backend Developer, AS — Deutsche Bank — Pune

📊 Sources 7/8 OK · ⚠ workday:citi failed 2× (HTTP 429) · email:linkedin 0 parsed (check parser)
📎 Full list attached (31 eligible). Jobs by Adzuna.
```
- Freshness icons: 🟢 HIGH, 🟡 MEDIUM, ⚪ LOW, 🟤 STALE, ▫️ unknown. 🎓 = internship/apprenticeship.
- The "✓/△" lines appear only when `show_gaps` is on.
- **Empty day:** `Veyra · Morning Radar — 0 new relevant jobs today · Sources 8/8 OK` (always sent).
- **Weekly (Sundays):** an extra message from `reports/weekly.py` with per-source retrieved / unique / only-this-source, overlap summary, duplicate and stale rates, missed.yaml recall, and the application funnel from `applications.yaml`.
- **CSV attachment** (`sendDocument`): `veyra_id, band, fit, rank, decision, reasons, title, company, locations, salary, urgency, age_h, sources, apply_url, flags`.
- **Workflow-level failure** (`if: failure()` step): `⚠️ Veyra run failed — <link to Actions run>`.

---

## 13. Test requirements

Tooling: `pytest`, `respx` (httpx mocking), fixtures on disk. **No network in CI.** Time comes from an injected `Clock`, never `datetime.now()` inside logic.

**Unit tests (per normaliser):**
- Locations: "IND-Pune-EON-Kharadi-Infrastructure", "India - Pune", "Pune---Tower 6", "Pune, Maharashtra, India", "Hinjewadi", "Indianapolis, IN" (not India), "2 Locations", "Remote - India", "Remote".
- Experience: the golden sentences plus false-positive traps ("5 years of history", "4-year degree").
- Titles and levels (all ladder cases), skills with aliases, salary strings, batch years, Workday relative dates, URL canonicalisation.

**Golden cases** (`tests/fixtures/jobs/*.yaml`: an input RawPosting-like dict plus the expected `decision`, `band`, key `reasons`/`flags` and, where given, the exact fit).

| # | Case | Expected |
|---|---|---|
| 1 | Excellent Pune fresher AI/ML (JD: Python, ML, SQL, TensorFlow, Docker; posted 8h) | accept · STRONG · fit 100 |
| 2 | Pune Python backend, 0–2 yrs (Python, Django, REST, SQL, Git, AWS) | accept · STRONG · fit 82 |
| 3 | Bangalore ML Engineer, 1–3 yrs (Python, ML, SQL; PyTorch gap) | accept · GOOD · fit 79 · gap PyTorch |
| 4 | Mumbai "Software Engineer – Python", 0–2 yrs (Python, SQL) | accept · GOOD · fit 70 |
| 5 | "Minimum 3 years of experience required" | reject · EXPERIENCE_REQUIRED |
| 6 | "3+ years preferred", ML Engineer, Pune | accept · GOOD · fit 75 |
| 7 | "Senior Data Scientist" | reject · SENIORITY |
| 8 | "ASIC Verification Engineer – New College Grad" | reject · OFF_TARGET_ROLE |
| 9 | Same job via Workday + LinkedIn email | 1 job, 2 SourceRefs (or probable_duplicate), notified once |
| 10 | Same company/title/city, different Workday req IDs | 2 separate jobs |
| 11 | Missing publication date | urgency basis first_seen; no penalty |
| 12 | Missing location | accept · location bonus 0 · flag location_unknown |
| 13 | "Remote – India" | tier 4 · +1 |
| 14 | "AI/ML Intern – 6 months, PPO", Pune, no JD | accept · STRONG · fit 87 · program +2 |
| 15 | "Apprentice – Data Analytics" | accept · experience 25 |
| 16 | "Graduate Engineer Trainee – Software" (JD Python, SQL) | accept (ambiguous → with skill evidence) |
| 17 | "Associate Engineer", no JD | review · REVIEW · fit 57 |
| 18 | Relevant Pune fresher role, ₹4 LPA | accept · salary 0 · same band as undisclosed twin |
| 19 | Same role, ₹12 LPA | accept · salary +4 · same band |
| 20 | Same role, undisclosed | accept · salary 0 |
| 21 | Barclays "Associate – Software Engineer" | review (bank ladder) |
| 22 | "Engineer III – Backend" | reject · LEVEL |
| 23 | "Open to 2025 and 2026 graduates only" | reject · BATCH_MISMATCH |
| 24 | Workday "Posted 30+ Days Ago" | STALE · −8 · flag stale |
| 25 | Greenhouse, identical updated_at, no first_published | date from first_seen, never updated_at |
| 26 | "Senior/Software Engineer (AI agents)" | review · flag multi_level |
| 27 | Adzuna `salary_is_predicted=1` | kind ESTIMATED · not shown · 0 bonus |
| 28 | "Customer Support Executive" | reject · NON_TECHNICAL |
| 29 | Fresher markers + "3+ years required" in same JD | review · conflict |
| 30 | "Data Analyst", 0–2 yrs, ₹12 LPA (Excel, SQL, Power BI) | BELOW (fit 48 = 20+22+6) → not in digest despite salary |
| 31 | "Member of Technical Staff" (Nutanix-style) | not SENIORITY-rejected ("staff" exception) · review via mts ladder |

**Invariant tests** (loop over all golden cases × mutations):
- Changing salary never changes `decision` or `band`.
- Company boost 0↔3 never changes `band`.
- `cap_min ≤ preference ≤ cap_max`.
- With `ordering: band_then_rank`, no GOOD job is ever rendered above a STRONG job.

**Adapter contract tests:** every adapter parses its recorded fixture(s), including an empty page, a malformed item (skipped and counted, not fatal), and an HTTP 429/500 (→ SourceError / partial). Workday also covers "30+ Days Ago", "2 Locations" + detail, and the `limit` cap. The LinkedIn parser covers ≥2 `.eml` fixtures plus a "template changed" fixture → 0 parsed → warn_zero.

**Failure isolation:** a fake adapter that raises → the run completes, the digest renders a ⚠ line, and health shows `failed` with `consecutive_failures` incremented.

**Persistence:** round-trip equality; stable sort; archive move; closure inference only for FULL+ok runs; notified_at stays unset when a mocked Telegram send fails.

**Telegram:** snapshot tests for a normal digest, an empty heartbeat, a >4,000-char split, HTML escaping (`R&D <Pune>`), and the Adzuna attribution line.

**Config:** a valid default loads; each validation rule in §3.4 has a failing example.

---

## 14. V1 implementation order (each milestone ends green)

| M | Deliverable | Acceptance |
|---|---|---|
| **M0** | Repo skeleton, `pyproject`, ruff + pytest + CI workflow; pydantic config models + loader + `veyra validate-config`; script `tools/csv_to_companies.py` generating the `companies:` block from `docs/companies_validated.csv`; CONFIGURATION.md v1 | Default configs validate; each §3.4 rule has a failing test; CI green |
| **M1** | `normalize/*` (text, titles, levels, locations, experience, batch, skills, salary, dates, company aliases, URLs) | All §13 unit tests for normalisers pass |
| **M2** | `evaluate/*` + `veyra explain fixture.yaml` | Golden cases 1–8, 11–31 pass (the dedupe cases 9–10 wait for M3); invariants pass |
| **M3** | JSONL store, 4-layer dedupe, veyra_id, closure inference, archive, baseline flag | Cases 9–10 pass; persistence tests pass |
| **M4** | `HttpClient`, `SourceAdapter`, runner with isolation + health + warn_zero, broad filter; Greenhouse, Lever, Jibe adapters (record fixtures first via `veyra probe --record`) | Contract + isolation tests pass; `veyra run --dry-run --sources greenhouse,lever,jibe` prints a digest to stdout |
| **M5** | Workday adapter (list + detail + relative dates + search mode + global backoff); enable redhat, mastercard, crowdstrike first, then the rest; confirm the Cohesity site name | Contract tests pass; a live dry-run over the 16 tenants finishes in < 8 min with a health table |
| **M6** | Digest renderer, Telegram sender (sendMessage split + sendDocument CSV), heartbeat, weekly stub | Snapshot tests pass; a real test message reaches your chat from a local run |
| **M7** | `.github/workflows/veyra.yml` (cron `47 1 * * *` = 07:17 IST; `workflow_dispatch` with `dry_run`/`baseline` inputs; state-branch checkout/commit; `if: failure()` alert; `timeout-minutes: 20`); create the `veyra-state` branch; run `--baseline` once | Baseline backlog message received; the next scheduled run sends a normal digest; state commits appear on `veyra-state` |
| **M8** | Adzuna adapter + budget file + attribution | Budget never exceeded (test); predicted salary never shown (test); live run adds Adzuna jobs, deduped against ATS where possible |
| **M9** | IMAP client + LinkedIn alert parser + `.eml` fixtures; set `email_alerts.enabled: true` | Parser tests pass; a live run parses today's alert emails; zero-yield raises warn_zero |
| **M10** | `reports/weekly.py` (overlap, unique contribution, stale/dupe rate), `reports/missed.py` (`veyra check-missed`), `applications.yaml` funnel | Sunday message renders from fixture state; missed.yaml recall reported with rejection reasons |

CLI surface at the end of V1:
- `veyra run [--dry-run] [--baseline] [--sources a,b] [--state-dir P] [--csv-include-rejected]`
- `veyra validate-config`
- `veyra explain <id|url|fixture>`
- `veyra probe <source> [--record]`
- `veyra check-missed`
- `veyra report weekly`

**Definition of V1 done:** 14 consecutive scheduled digests delivered (including heartbeats), and at least 10 applications logged in `data/applications.yaml` from Veyra-surfaced jobs. **No V1.5 work starts before that.** After 14 days, tune thresholds using `veyra explain` on false positives (`ignored: not_relevant`) and on `missed.yaml` entries. Change config, not code, wherever possible.

---

## 15. Working rules for Claude Code + explicitly deferred features

**Working rules**
1. **One milestone per session.** Stop at its acceptance criteria and show the test output.
2. **Allowed runtime deps:** `httpx`, `pydantic>=2`, `pyyaml`, `rapidfuzz`, `selectolax`, `tzdata`. **Dev:** `pytest`, `respx`, `ruff`. Ask before adding anything else. No asyncio, no ORM, no database, no web framework.
3. **Record a live fixture before writing any adapter parser.** If a live endpoint differs from this spec, the recorded payload wins; note the difference in the adapter docstring.
4. Pure, typed functions between adapters and digest; inject `Clock` and `HttpClient`.
5. **Never:** scrape LinkedIn/Naukri/Indeed pages, bypass logins/CAPTCHAs/robots rules, follow LinkedIn links, log or print secrets, commit `.env`, or send profile data to any external service.
6. Every config schema change updates `CONFIGURATION.md` in the same commit.
7. Don't change default thresholds or weights without asking. Propose, with `veyra explain` evidence.
8. **Polite traffic:** ≥1 s between requests to the same host; Workday page size 20; respect `Retry-After`.

**Planned for V1.1 (behind the "V1 done" gate)**
- Telegram commands (`/applied vy_…`) instead of editing YAML (M11).

**Explicitly deferred (V1.5+, each behind a spike and the "V1 done" gate)**
- Eightfold adapter (Siemens, Eaton, BNY, HSBC, Microsoft): endpoints returned 403/404/429 in Phase 0.
- SuccessFactors sitemap adapter (VOIS, John Deere, SAP, Capgemini, possibly Amdocs).
- Oracle Recruiting Cloud adapter (Oracle, Icertis): needs siteNumber discovery.
- Generic RSS adapter (Trakstar/CrelioHealth etc.).
- Page-change watcher for drive pages (TCS NQT, Wipro Elite, Infosys).
- Naukri / Indeed / Cutshort / Internshala alert-email parsers.
- Optional LLM step for JD requirement/skill extraction, only after a documented deterministic failure, JD-only input, behind an interface with a fallback.
- Manual monthly Apify/LinkedIn benchmark, outside the pipeline, if you choose to accept that risk.

**Not building (no demonstrated need):** hosted dashboard/frontend (a local, read-only static page, `veyra ui`, is planned for V1.1 (M13), behind the V1-done gate), auto-apply, browser automation, Docker/Kubernetes, microservices, cloud or vector databases, LangChain/LangGraph, multi-agent anything, n8n, real-time alerts, paid APIs, LinkedIn/Naukri scraping, JobSpy.
