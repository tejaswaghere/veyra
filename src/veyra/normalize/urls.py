"""URL canonicalisation and requisition-id normalisation (HANDOFF §10 layers 2–3)."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_DROP_PARAMS = {"gh_src", "source", "src", "iis", "iisn", "codes", "lang", "refid", "trackingid"}
_WORKDAY_LOCALE = re.compile(r"^/[a-z]{2}-[a-z]{2}(?=/)", re.IGNORECASE)
_WORKDAY_APPLY = re.compile(r"/apply(?:/.*)?$", re.IGNORECASE)
_LINKEDIN_ID = re.compile(r"/jobs/view/(?:[^/?#]*?-)?(\d{6,})")


def canonical_url(url: str) -> str:
    """Stable form for dedupe:
    lowercase scheme/host · no fragment · tracking params dropped (`gh_jid` kept) · remaining params sorted ·
    Workday `/en-US` and `/apply…` removed · LinkedIn → /jobs/view/<id> · no trailing slash."""
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "https").lower()
    host = parts.netloc.lower()
    path = parts.path or ""

    if host.endswith("linkedin.com"):
        m = _LINKEDIN_ID.search(path)
        if m:
            return f"https://www.linkedin.com/jobs/view/{m.group(1)}"

    if host.endswith("myworkdayjobs.com"):
        path = _WORKDAY_LOCALE.sub("", path)
        path = _WORKDAY_APPLY.sub("", path)

    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _DROP_PARAMS
    ]
    path = path.rstrip("/")
    return urlunsplit((scheme, host, path, urlencode(sorted(query)), ""))


_WORKDAY_POSTING_SUFFIX = re.compile(r"^(.*\d{3,})-\d{1,2}$")


def normalize_req_id(req_id: str | None, *, workday: bool = False) -> str | None:
    """Uppercase, trimmed.

    Workday re-posts append `-<n>`: 'R-052002-2' → 'R-052002' (but 'R-050060' stays).
    """
    if not req_id or not req_id.strip():
        return None
    r = re.sub(r"\s+", "", req_id).upper()
    if workday:
        m = _WORKDAY_POSTING_SUFFIX.match(r)
        if m and "-" in m.group(1):
            r = m.group(1)
    return r
