"""The digest's CSV attachment (HANDOFF §12): every job evaluated this run, in digest order.

Rejected jobs are left out unless `include_rejected` (`veyra run --csv-include-rejected`).
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from datetime import datetime

from veyra.config import VeyraConfig
from veyra.dedupe import digest_order
from veyra.digest.render import apply_url, freshness
from veyra.models import JobRecord

COLUMNS = ("veyra_id", "band", "fit", "rank", "decision", "reasons", "title", "company", "locations",
           "salary", "urgency", "age_h", "sources", "apply_url", "flags")  # fmt: skip


def rows_for(records: Iterable[JobRecord], *, include_rejected: bool = False) -> list[JobRecord]:
    unique = {r.veyra_id: r for r in records}
    return [r for r in unique.values() if include_rejected or r.last_eval.get("decision") != "reject"]


def to_csv(records: Iterable[JobRecord], cfg: VeyraConfig, *, now: datetime) -> bytes:
    """UTF-8 with BOM (so Excel shows ₹ and en-dashes correctly), one row per job."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    ordered = digest_order(list(records), cfg)
    for r in ordered:
        le, fresh = r.last_eval, freshness(r, cfg, now)
        w.writerow([
            r.veyra_id, le.get("band"), le.get("fit"), le.get("rank"), le.get("decision"),
            ";".join(le.get("reasons", [])), r.title, r.company_display, "; ".join(r.locations),
            le.get("salary_display") or "", fresh.tier, "" if fresh.age_h is None else f"{fresh.age_h:.0f}",
            ";".join(s.source for s in r.sources), apply_url(r), ";".join(le.get("flags", [])),
        ])  # fmt: skip
    return ("﻿" + buf.getvalue()).encode("utf-8")
