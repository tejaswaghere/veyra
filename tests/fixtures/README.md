# Test fixtures

- `jobs/*.yaml`: golden cases (HANDOFF §13); format documented in `src/veyra/evaluate/explain.py`.
- `greenhouse/`, `lever/`, `jibe/`: **live recordings** made with `veyra probe <kind> --record` on
  2026-09-24, before the parsers were written (HANDOFF §15 rule 3). Adapter docstrings list where the live
  payload differed from the spec.

Recordings were trimmed for repo size: each keeps the response envelope unchanged and a subset of the jobs
(up to 8 India + 4 foreign; 6 + 3 for Jibe) with every field intact, except that Jibe's
`description`/`responsibilities`/`qualifications` are cut to 1,500 characters. `meta.total` (Greenhouse)
was set to the kept count; Jibe's `totalCount` still reports the live total.
`jibe/avalara_india_p2.json` is page 2 of the same query (fetched with curl, same User-Agent).

`ashby/sarvam_jobs.json` (recorded 2026-10-15 with curl, Veyra User-Agent, `includeCompensation=true`):
5 of 42 jobs kept with every field intact except `descriptionHtml`, which was dropped (the adapter reads
`descriptionPlain`).

`adzuna/search_machine-learning-engineer_pune_p1.json` (recorded 2026-09-28 in M8, untrimmed): one search
page; `veyra probe --record` replaced the App ID in each `redirect_url` (`utm_source=`) with `***`.

`workday/` (recorded 2026-09-24 in M5, untrimmed): per tenant, `<id>_list_p0` (unfiltered page 0 with its
`facets`), `<id>_india_p0` / `_india_p1` (the India-filtered listing; page 1 shows that `total` is only
reported on page 0 and that an offset past the end returns page 0 again), and `<id>_india_detail`
(the detail of the first India posting). `barclays`, `fis`, `broadcom` and `qualys` have only `_list_p0`,
kept for their differently-named India location facets.

- `pilot/*-pilot.json` contains two shortened public postings per board from the 30 December 2026 IST Greenhouse and Lever discovery run. The adapter tests exercise field mapping and links. Descriptions are abbreviated and unsuitable for eligibility evaluation. Full snapshots stay local.
