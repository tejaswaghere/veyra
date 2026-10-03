"""`veyra ui` (docs/veyra_ui_review.md §6–8, M13): one self-contained HTML page built on your laptop from the
state branch, plus `tracker.csv` (the applications tracker, for Excel / Google Sheets).

Read-only and offline: no server, no framework, works from `file://`. The page only filters and sorts fields
the core already computed (band, rank, fit, freshness, explanations); nothing is scored in JavaScript. It
never triggers a source fetch. Applications are still logged in `data/applications.yaml`; each job card has a
button that copies the YAML line to paste there.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from veyra.config import VeyraConfig
from veyra.dedupe import AGGREGATOR_KINDS, digest_order, source_kind
from veyra.digest.render import esc, freshness
from veyra.evaluate.explain import explain_record, render_full, render_line
from veyra.models import JobRecord
from veyra.reports.applications import STAGES, Application, funnel, funnel_lines

LINKEDIN_APPLIED = "https://www.linkedin.com/my-items/saved-jobs/?cardType=APPLIED"
TRACKER_COLUMNS = ("applied_on", "days_since", "status", "updated_on", "company", "title", "location", "fit",
                   "band", "posting_url", "progress_url", "veyra_id", "note")  # fmt: skip


# ── links ─────────────────────────────────────────────────────────────────────


def related(rec: JobRecord, records: Mapping[str, JobRecord]) -> list[JobRecord]:
    """The record plus its probable duplicates in either direction (the same job seen on several sources)."""
    out = [rec]
    if rec.probable_duplicate_of and (other := records.get(rec.probable_duplicate_of)):
        out.append(other)
    out += [r for r in records.values() if r.probable_duplicate_of == rec.veyra_id and r is not rec]
    return out


def posting_url(rec: JobRecord, records: Mapping[str, JobRecord]) -> str:
    """The employer's own posting when any copy of the job has one, else the first source's URL."""
    group = related(rec, records)
    for r in group:
        for s in r.sources:
            if source_kind(s.source) not in AGGREGATOR_KINDS:
                return s.url
    return rec.sources[0].url if rec.sources else rec.canonical_url


def workday_home(url: str) -> str | None:
    """`https://citi.wd5.myworkdayjobs.com/[en-US/]2/job/…` → that site's candidate home (`…/2/userHome`),
    where a signed-in candidate sees their application status."""
    parts = urlsplit(url)
    if not parts.netloc.endswith(".myworkdayjobs.com"):
        return None
    segments = [s for s in parts.path.split("/") if s]
    if "job" not in segments or segments.index("job") == 0:
        return None
    site = "/".join(segments[: segments.index("job")])
    return f"https://{parts.netloc}/{site}/userHome"


def progress_url(rec: JobRecord, records: Mapping[str, JobRecord]) -> str | None:
    """Where to check an application's status: the Workday candidate home, or LinkedIn's "Applied" list.
    Greenhouse / Lever / Jibe have no candidate portal (updates come by email) → None."""
    sources = [s for r in related(rec, records) for s in r.sources]
    for s in sources:
        if source_kind(s.source) == "workday" and (home := workday_home(s.url)):
            return home
    if any(s.source.startswith("email:linkedin") for s in sources):
        return LINKEDIN_APPLIED
    return None


# ── the applications tracker ──────────────────────────────────────────────────


@dataclass(frozen=True)
class TrackerRow:
    veyra_id: str
    applied_on: date | None  # first applied (or later stage) entry; None for saved/ignored only
    status: str  # latest status
    updated_on: date
    company: str
    title: str
    location: str
    fit: int | None
    band: str
    posting_url: str
    progress_url: str | None
    note: str
    known: bool  # the id exists in Veyra's state

    def days_since(self, today: date) -> int | None:
        return (today - self.applied_on).days if self.applied_on else None


def tracker_rows(apps: Sequence[Application], records: Mapping[str, JobRecord]) -> list[TrackerRow]:
    """One row per job in data/applications.yaml (its latest status), newest application first."""
    by_job: dict[str, list[Application]] = {}
    for a in sorted(enumerate(apps), key=lambda t: (t[1].date, t[0])):
        by_job.setdefault(a[1].job, []).append(a[1])
    rows = []
    for job, history in by_job.items():
        latest = history[-1]
        applied = next((a.date for a in history if a.status in STAGES), None)
        note = next((a.note for a in reversed(history) if a.note), None) or ""
        rec = records.get(job)
        if rec is None:
            rows.append(TrackerRow(job, applied, latest.status, latest.date, "?", "(not in Veyra's state)", "",
                                   None, "", "", None, note, False))  # fmt: skip
            continue
        rows.append(TrackerRow(
            job, applied, latest.status, latest.date, rec.company_display, rec.title, ", ".join(rec.locations),
            rec.last_eval.get("fit"), rec.last_eval.get("band", ""), posting_url(rec, records),
            progress_url(rec, records), note, True,
        ))  # fmt: skip
    return sorted(rows, key=lambda r: (r.applied_on or r.updated_on, r.updated_on), reverse=True)


def tracker_csv(rows: Iterable[TrackerRow], *, today: date) -> bytes:
    """UTF-8 with BOM so Excel shows ₹ and dashes correctly."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(TRACKER_COLUMNS)
    for r in rows:
        days = r.days_since(today)
        w.writerow([
            r.applied_on or "", "" if days is None else days, r.status, r.updated_on, r.company, r.title,
            r.location, "" if r.fit is None else r.fit, r.band, r.posting_url, r.progress_url or "",
            r.veyra_id, r.note,
        ])  # fmt: skip
    return ("﻿" + buf.getvalue()).encode("utf-8")


# ── the page ──────────────────────────────────────────────────────────────────


def _job(rec: JobRecord, cfg: VeyraConfig, now: datetime, records: Mapping[str, JobRecord],
         status: str | None) -> dict:  # fmt: skip
    le = rec.last_eval
    fresh = freshness(rec, cfg, now)
    e = explain_record(rec, now=now)
    return {
        "id": rec.veyra_id,
        "t": rec.title,
        "c": rec.company_display,
        "loc": rec.locations,
        "tier": rec.best_tier,
        "remote": le.get("remote", "no") != "no",
        "band": le.get("band", "below"),
        "dec": le.get("decision", "reject"),
        "fit": le.get("fit", 0),
        "rank": le.get("rank", 0),
        "sal": le.get("salary_display") or "",
        "fresh": fresh.tier,
        "age": None if fresh.age_h is None else round(fresh.age_h, 1),
        "seen": rec.first_seen_at.date().isoformat(),
        "closed": rec.status != "open",
        "intern": bool(le.get("is_internship")),
        "url": posting_url(rec, records),
        "src": sorted({s.source for s in rec.sources}),
        "line": render_line(e),
        "why": render_full(e),
        "app": status or "",
    }


def page_data(
    records: Mapping[str, JobRecord], apps: Sequence[Application], cfg: VeyraConfig, *, now: datetime,
    last_run: str | None,
) -> dict:  # fmt: skip
    latest: dict[str, str] = {}
    for a in sorted(apps, key=lambda a: a.date):
        latest[a.job] = a.status
    ordered = digest_order([r for r in records.values() if r.last_eval], cfg)
    today = now.astimezone(ZoneInfo(cfg.rules.digest.timezone)).date()
    rows = tracker_rows(apps, records)
    tiers = {str(k): v.label for k, v in cfg.profile.locations.tiers.items()}
    return {
        "generated": now.astimezone(ZoneInfo(cfg.rules.digest.timezone)).strftime("%a %d %b %Y, %H:%M"),
        "last_run": last_run,
        "tiers": tiers,
        "jobs": [_job(r, cfg, now, records, latest.get(r.veyra_id)) for r in ordered],
        "funnel": funnel_lines(funnel(apps, lambda job: job in records)),
        "tracker": [
            {
                "id": r.veyra_id,
                "applied": r.applied_on.isoformat() if r.applied_on else "",
                "days": r.days_since(today),
                "status": r.status,
                "updated": r.updated_on.isoformat(),
                "c": r.company,
                "t": r.title,
                "loc": r.location,
                "fit": r.fit,
                "band": r.band,
                "url": r.posting_url,
                "progress": r.progress_url or "",
                "note": r.note,
                "known": r.known,
            }
            for r in rows
        ],
        "csv": tracker_csv(rows, today=today).decode("utf-8"),
    }


def render_page(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return PAGE.replace("__TITLE__", esc(f"Veyra · {data['generated']}")).replace("__DATA__", payload)


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--muted:#6b6b66;--line:#e3e2dd;--accent:#2457c5;
  --strong:#1f7a3f;--good:#2457c5;--review:#9a6a00;--below:#8a8a85;--chip:#efeee9}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#1f1f1d;--ink:#ecebe6;--muted:#a3a29c;
  --line:#33332f;--accent:#7ea2ff;--strong:#5cc283;--good:#7ea2ff;--review:#e0b14f;--below:#8f8f89;--chip:#2a2a27}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
header{padding:16px 20px 0;max-width:1100px;margin:auto}
h1{font-size:18px;margin:0 0 2px}
.sub{color:var(--muted);font-size:12px}
nav{display:flex;gap:4px;margin-top:12px;border-bottom:1px solid var(--line)}
nav button{background:none;border:0;border-bottom:2px solid transparent;padding:8px 12px;color:var(--muted);
  font:inherit;cursor:pointer}
nav button.on{color:var(--ink);border-color:var(--accent);font-weight:600}
main{max-width:1100px;margin:auto;padding:12px 20px 40px}
.filters{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;background:var(--card);
  border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:10px}
.filters input[type=search]{flex:1 1 240px;padding:6px 8px;border:1px solid var(--line);border-radius:6px;
  background:var(--bg);color:var(--ink);font:inherit}
.filters select{padding:5px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--ink);font:inherit}
.filters label{white-space:nowrap;color:var(--muted)}
.count{color:var(--muted);margin:6px 2px}
.job{background:var(--card);border:1px solid var(--line);border-radius:8px;margin-bottom:6px}
.job>.head{display:grid;grid-template-columns:62px 1fr auto;gap:10px;padding:9px 12px;cursor:pointer;align-items:start}
.badge{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.03em}
.b-strong{color:var(--strong)}.b-good{color:var(--good)}.b-review{color:var(--review)}.b-below{color:var(--below)}
.fit{font-size:18px;font-weight:700;line-height:1}
.t{font-weight:600}
.meta{color:var(--muted);font-size:12.5px}
.chip{display:inline-block;background:var(--chip);border-radius:10px;padding:0 7px;font-size:11.5px;margin-left:4px}
.right{text-align:right;white-space:nowrap}
.body{display:none;border-top:1px solid var(--line);padding:10px 12px}
.job.open .body{display:block}
pre{white-space:pre-wrap;font:12px/1.45 ui-monospace,Consolas,monospace;margin:0 0 10px;color:var(--ink)}
a{color:var(--accent)}
.btn{display:inline-block;border:1px solid var(--line);border-radius:6px;padding:4px 10px;margin-right:6px;
  background:var(--bg);color:var(--ink);font:inherit;font-size:12.5px;cursor:pointer;text-decoration:none}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:8px}
th,td{text-align:left;padding:7px 9px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;color:var(--muted);font-weight:600}
.funnel{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:10px}
.toast{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);background:var(--ink);color:var(--bg);
  padding:6px 12px;border-radius:6px;font-size:13px;opacity:0;transition:opacity .2s}
.toast.on{opacity:1}
.hidden{display:none}
@media (max-width:640px){.job>.head{grid-template-columns:48px 1fr}.right{grid-column:2;text-align:left}
  th:nth-child(n+6),td:nth-child(n+6){display:none}}
</style>
</head>
<body>
<header>
  <h1>Veyra</h1>
  <div class="sub" id="sub"></div>
  <nav><button data-tab="jobs" class="on">Jobs</button><button data-tab="apps">Applications</button></nav>
</header>
<main>
<section id="jobs">
  <div class="filters">
    <input type="search" id="q" placeholder="Search title, company, location, skills…">
    <select id="where"><option value="">Any location</option></select>
    <label><input type="checkbox" class="band" value="strong" checked> Strong</label>
    <label><input type="checkbox" class="band" value="good" checked> Good</label>
    <label><input type="checkbox" class="band" value="review"> Review</label>
    <label><input type="checkbox" class="band" value="below"> Below</label>
    <select id="age"><option value="72">Last 3 days</option><option value="168" selected>Last 7 days</option>
      <option value="720">Last 30 days</option><option value="">Any age</option></select>
    <select id="status"><option value="none" selected>Not acted on</option><option value="saved">Saved</option>
      <option value="applied">Applied+</option><option value="ignored">Ignored</option><option value="">Any status</option></select>
    <select id="sort"><option value="rank">Best match</option><option value="new">Newest</option></select>
    <label><input type="checkbox" id="closed"> Include closed</label>
    <label><input type="checkbox" id="rejected"> Show rejected</label>
    <button class="btn" id="reset">Radar preset</button>
  </div>
  <div class="count" id="count"></div>
  <div id="list"></div>
</section>
<section id="apps" class="hidden">
  <div class="funnel"><pre id="funnel"></pre>
    <button class="btn primary" id="dl">Download tracker.csv</button>
    <span class="meta">Opens in Excel or Google Sheets. Edit data/applications.yaml to change it, then rerun <code>veyra ui</code>.</span>
  </div>
  <table><thead><tr><th>Applied</th><th>Days</th><th>Status</th><th>Company</th><th>Title</th><th>Location</th>
    <th>Fit</th><th>Links</th><th>Note</th></tr></thead><tbody id="rows"></tbody></table>
</section>
</main>
<div class="toast" id="toast"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const h = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const STAGES = ['applied','oa','interview','offer','rejected'];
$('#sub').textContent = `${D.jobs.length} jobs in state · page built ${D.generated}` + (D.last_run ? ` · last run ${D.last_run}` : '');
for (const [k, label] of Object.entries(D.tiers)) $('#where').insertAdjacentHTML('beforeend', `<option value="${k}">${h(label)}</option>`);
$('#where').insertAdjacentHTML('beforeend', '<option value="remote">Remote</option><option value="unknown">Unknown</option>');
for (const j of D.jobs) j.hay = [j.t, j.c, j.loc.join(' '), j.line, j.src.join(' ')].join(' ').toLowerCase();

function toast(msg){const t=$('#toast');t.textContent=msg;t.classList.add('on');setTimeout(()=>t.classList.remove('on'),1600)}
function copy(text){
  if (navigator.clipboard) navigator.clipboard.writeText(text).then(()=>toast('Copied — paste it into data/applications.yaml'),()=>prompt('Copy this line:', text));
  else prompt('Copy this line:', text);
}
function today(){const d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')}

function filtered(){
  const q = $('#q').value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const bands = new Set($$('.band:checked').map(b => b.value));
  const where = $('#where').value, age = $('#age').value, st = $('#status').value;
  const closed = $('#closed').checked, rejected = $('#rejected').checked;
  let out = D.jobs.filter(j => {
    if (j.dec === 'reject' ? !rejected : !bands.has(j.band)) return false;
    if (j.closed && !closed) return false;
    if (age && (j.age === null || j.age > +age)) return false;
    if (where === 'remote' ? !j.remote : where === 'unknown' ? j.tier !== null : where && String(j.tier) !== where) return false;
    if (st === 'none' ? j.app : st === 'applied' ? !STAGES.includes(j.app) : st && j.app !== st) return false;
    return q.every(w => j.hay.includes(w));
  });
  if ($('#sort').value === 'new') out = out.slice().sort((a, b) => (a.age ?? 1e9) - (b.age ?? 1e9));
  return out;
}

function card(j){
  const age = j.age === null ? 'age unknown' : j.age < 24 ? 'today' : Math.round(j.age / 24) + 'd';
  const chips = [j.app && `<span class="chip">${h(j.app)}</span>`, j.intern && '<span class="chip">internship</span>',
    j.closed && '<span class="chip">closed?</span>', j.dec === 'reject' && '<span class="chip">rejected</span>'].filter(Boolean).join('');
  const yaml = `- {job: ${j.id}, status: applied, date: ${today()}}`;
  return `<div class="job" data-id="${j.id}"><div class="head">
    <div><div class="badge b-${h(j.band)}">${h(j.band)}</div><div class="fit">${j.fit}</div></div>
    <div><div class="t">${h(j.t)}${chips}</div><div class="meta">${h(j.c)} · ${h(j.loc.slice(0,2).join(', ') || 'location unknown')}${j.sal ? ' · ' + h(j.sal) : ''}</div>
      ${j.line ? `<div class="meta">${h(j.line)}</div>` : ''}</div>
    <div class="right meta">${age}<br>${h(j.id)}</div></div>
    <div class="body"><pre>${h(j.why)}</pre>
      <a class="btn primary" href="${h(j.url)}" target="_blank" rel="noopener">Open posting</a>
      <button class="btn" data-copy="${h(yaml)}">Copy "applied" YAML line</button>
      <button class="btn" data-copy="${h(j.id)}">Copy id</button>
      <span class="meta">sources: ${h(j.src.join(', '))} · first seen ${h(j.seen)}</span></div></div>`;
}

let shown = [], limit = 0;
function render(){
  shown = filtered(); limit = 150;
  $('#count').textContent = `${shown.length} job${shown.length === 1 ? '' : 's'}`;
  draw();
}
function draw(){
  $('#list').innerHTML = shown.slice(0, limit).map(card).join('') +
    (shown.length > limit ? `<button class="btn" id="more">Show more (${shown.length - limit} left)</button>` : '');
}
$('#list').addEventListener('click', e => {
  const c = e.target.closest('[data-copy]'); if (c) { copy(c.dataset.copy); return; }
  if (e.target.id === 'more') { limit += 150; draw(); return; }
  if (e.target.closest('a')) return;
  const head = e.target.closest('.head'); if (head) head.parentElement.classList.toggle('open');
});
$$('.filters input, .filters select').forEach(el => el.addEventListener(el.type === 'search' ? 'input' : 'change', render));
function preset(){
  $('#q').value=''; $('#where').value=''; $$('.band').forEach(b => b.checked = b.value === 'strong' || b.value === 'good');
  $('#age').value='168'; $('#status').value='none'; $('#sort').value='rank'; $('#closed').checked=false; $('#rejected').checked=false;
  render();
}
$('#reset').addEventListener('click', preset);

$('#funnel').textContent = D.funnel.join('\n');
$('#rows').innerHTML = D.tracker.length ? D.tracker.map(r => `<tr>
  <td>${h(r.applied || '—')}</td><td>${r.days ?? '—'}</td><td><b>${h(r.status)}</b><div class="meta">${h(r.updated)}</div></td>
  <td>${h(r.c)}</td><td>${h(r.t)}<div class="meta">${h(r.id)}</div></td><td>${h(r.loc)}</td><td>${r.fit ?? '—'}</td>
  <td>${r.url ? `<a href="${h(r.url)}" target="_blank" rel="noopener">Posting</a>` : ''}
      ${r.progress ? `<br><a href="${h(r.progress)}" target="_blank" rel="noopener">Check status</a>` : ''}</td>
  <td>${h(r.note)}</td></tr>`).join('') : '<tr><td colspan="9" class="meta">No applications logged yet.</td></tr>';
$('#dl').addEventListener('click', () => {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([D.csv], {type: 'text/csv;charset=utf-8'}));
  a.download = 'tracker.csv'; a.click();
});
$$('nav button').forEach(b => b.addEventListener('click', () => {
  $$('nav button').forEach(x => x.classList.toggle('on', x === b));
  $('#jobs').classList.toggle('hidden', b.dataset.tab !== 'jobs');
  $('#apps').classList.toggle('hidden', b.dataset.tab !== 'apps');
}));
render();
</script>
</body>
</html>
"""
