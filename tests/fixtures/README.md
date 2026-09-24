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
