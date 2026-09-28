"""Read-only IMAP access to the alerts-only Gmail account (HANDOFF §6 "Email alerts", §3.5).

`select(mailbox, readonly=True)` + `SEARCH SINCE <date> FROM <sender>` + `FETCH BODY.PEEK[]`: messages are
never modified or even marked as read. Standard library only. The password is never logged or raised.
"""

from __future__ import annotations

import contextlib
import email
import email.policy
import imaplib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.message import EmailMessage
from email.utils import parsedate_to_datetime

PORT = 993


class ImapError(Exception):
    """IMAP failure. The message never contains the password."""


@dataclass(frozen=True)
class AlertEmail:
    message_id: str
    sent_at: datetime | None  # the Date header, UTC
    sender: str
    subject: str
    html: str | None
    text: str | None


def parse_email(raw: bytes) -> AlertEmail:
    msg: EmailMessage = email.message_from_bytes(raw, policy=email.policy.default)  # type: ignore[assignment]
    html = msg.get_body(preferencelist=("html",))
    text = msg.get_body(preferencelist=("plain",))
    try:
        sent = parsedate_to_datetime(msg["Date"]).astimezone(UTC) if msg["Date"] else None
    except (TypeError, ValueError):
        sent = None
    return AlertEmail(
        message_id=str(msg["Message-ID"] or ""),
        sent_at=sent,
        sender=str(msg["From"] or ""),
        subject=str(msg["Subject"] or ""),
        html=html.get_content() if html is not None else None,
        text=text.get_content() if text is not None else None,
    )


def imap_date(d: date) -> str:
    return d.strftime("%d-%b-%Y")  # IMAP wants English month abbreviations: 24-Sep-2026


class ImapClient:
    def __init__(
        self,
        host: str,
        user: str,
        password: str,
        *,
        timeout: float = 30,
        connect: Callable[..., imaplib.IMAP4] = imaplib.IMAP4_SSL,
    ):
        self.host, self.user, self._password, self.timeout, self._connect = (
            host,
            user,
            password,
            timeout,
            connect,
        )

    def __repr__(self) -> str:
        return f"ImapClient(host={self.host!r}, user={self.user!r}, password=***)"

    def fetch(self, mailbox: str, senders: Iterable[str], since: date) -> list[bytes]:
        """Raw messages from any of `senders` since `since` (IMAP day granularity), oldest first."""
        try:
            conn = self._connect(self.host, PORT, timeout=self.timeout)
        except OSError as e:
            raise ImapError(f"cannot connect to {self.host}: {type(e).__name__}") from None
        try:
            try:
                conn.login(self.user, self._password)
            except imaplib.IMAP4.error:
                raise ImapError(f"login failed for {self.user} (check GMAIL_APP_PASSWORD)") from None
            status, _ = conn.select(f'"{mailbox}"', readonly=True)
            if status != "OK":
                raise ImapError(f"cannot open mailbox {mailbox!r}")
            ids: set[bytes] = set()
            for sender in senders:
                status, data = conn.search(None, "SINCE", imap_date(since), "FROM", f'"{sender}"')
                if status != "OK":
                    raise ImapError(f"search failed for {sender}")
                ids.update((data[0] or b"").split())
            raws = []
            for mid in sorted(ids, key=int):
                status, data = conn.fetch(mid, "(BODY.PEEK[])")
                if status == "OK":
                    raws += [part[1] for part in data if isinstance(part, tuple) and len(part) > 1]
            return raws
        except imaplib.IMAP4.error as e:
            raise ImapError(f"IMAP error: {type(e).__name__}") from None
        finally:
            with contextlib.suppress(Exception):
                conn.logout()
