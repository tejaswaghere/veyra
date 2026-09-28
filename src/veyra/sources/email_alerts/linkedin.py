"""LinkedIn job-alert emails (HANDOFF §6 "Email alerts: LinkedIn", M9). `completeness = STREAM`.

Never fetches LinkedIn pages (§15 rule 5): everything comes from the alert email itself.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from datetime import timedelta
from email.message import EmailMessage
from pathlib import Path

from veyra.config.models import EmailAlertsCfg
from veyra.http import HttpClient
from veyra.models import Completeness, RawPosting
from veyra.sources.base import ProbeRequest, SourceAdapter, SourceError, SourceSkipped
from veyra.sources.email_alerts.imap_client import ImapClient, ImapError, parse_email

_URL = re.compile(r"https?://[^\s\"'<>)]+")


def scrub(text: str, secrets: list[str]) -> str:
    """For fixtures: drop every URL's query string and fragment (tracking tokens); blank personal strings."""
    text = _URL.sub(lambda m: m.group(0).split("?", 1)[0].split("#", 1)[0], text)
    for s in secrets:
        if s:
            text = re.sub(re.escape(s), "alerts@example.com", text, flags=re.IGNORECASE)
    return text


class LinkedInEmailAdapter(SourceAdapter):
    kind = "email"
    completeness = Completeness.STREAM

    def __init__(
        self, cfg: EmailAlertsCfg, company, http: HttpClient, clock, *, imap: ImapClient | None = None
    ):
        super().__init__(cfg, company, http, clock)
        self._imap = imap

    @property
    def name(self) -> str:
        return "email:linkedin"

    @property
    def senders(self) -> list[str]:
        return list(self.cfg.parsers["linkedin"].senders)  # type: ignore[attr-defined]

    def imap(self) -> ImapClient:
        if self._imap is not None:
            return self._imap
        user, password = (
            os.environ.get("GMAIL_USER", "").strip(),
            os.environ.get("GMAIL_APP_PASSWORD", "").strip(),
        )
        if not user or not password:
            raise SourceSkipped("no GMAIL_USER / GMAIL_APP_PASSWORD")
        self._imap = ImapClient(self.cfg.imap_host, user, password.replace(" ", ""))  # type: ignore[attr-defined]
        return self._imap

    def fetch_raw(self) -> list[bytes]:
        cfg: EmailAlertsCfg = self.cfg  # type: ignore[assignment]
        since = (self.clock.now() - timedelta(days=cfg.lookback_days)).date()
        try:
            return self.imap().fetch(cfg.mailbox, self.senders, since)
        except ImapError as e:
            raise SourceError(str(e)) from None

    def probe_requests(self) -> list[ProbeRequest]:
        return []  # IMAP, not HTTP: see record()

    def record(self, out_dir: Path) -> list[Path]:
        """Save each matching email as a scrubbed, minimal .eml (From/Subject/Date + text and HTML bodies)."""
        out_dir.mkdir(parents=True, exist_ok=True)
        personal = [os.environ.get("GMAIL_USER", "")]
        paths = []
        for i, raw in enumerate(self.fetch_raw(), 1):
            mail = parse_email(raw)
            msg = EmailMessage()
            msg["From"], msg["Subject"] = mail.sender, scrub(mail.subject, personal)
            if mail.sent_at:
                msg["Date"] = mail.sent_at.strftime("%a, %d %b %Y %H:%M:%S +0000")
            msg.set_content(scrub(mail.text or "", personal))
            if mail.html:
                msg.add_alternative(scrub(mail.html, personal), subtype="html")
            stamp = f"{mail.sent_at:%Y%m%d}" if mail.sent_at else "nodate"
            path = out_dir / f"linkedin_{stamp}_{i:02d}.eml"
            path.write_bytes(bytes(msg))
            paths.append(path)
        return paths

    def list_postings(self) -> Iterator[RawPosting]:
        raise NotImplementedError("parser is written against the recorded .eml fixtures")
