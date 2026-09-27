"""Telegram Bot API sender (HANDOFF §12): sendMessage (HTML, no link previews) and sendDocument (the CSV).

The bot token is part of every API URL, so it must never reach a log or an exception: `HttpClient` errors
are redacted (see `http.redact`), and this module only raises `TelegramError` with its own wording.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from veyra.http import HttpClient, HttpError

API = "https://api.telegram.org/bot{token}/{method}"


class TelegramError(Exception):
    """A send that failed. The message never contains the bot token."""


@dataclass(frozen=True)
class TelegramCredentials:
    token: str
    chat_id: str

    def __repr__(self) -> str:  # never print the token, even by accident
        return f"TelegramCredentials(token=***, chat_id={self.chat_id!r})"


class TelegramSender:
    def __init__(self, creds: TelegramCredentials, http: HttpClient):
        self.creds, self.http = creds, http

    def _call(self, method: str, *, json: dict[str, Any] | None = None, data=None, files=None) -> Any:
        url = API.format(token=self.creds.token, method=method)
        try:
            resp = self.http.request("POST", url, json=json, data=data, files=files)
        except HttpError as e:
            raise TelegramError(f"{method}: {e.status or 'connection error'}") from None
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code >= 400 or not body.get("ok"):
            # Telegram's description is safe to show ("Bad Request: chat not found", …)
            raise TelegramError(
                f"{method}: HTTP {resp.status_code}: {body.get('description', 'no description')}"
            )
        return body.get("result")

    def send_message(self, text: str) -> None:
        self._call(
            "sendMessage",
            json={
                "chat_id": self.creds.chat_id,
                "text": text,
                "parse_mode": "HTML",
                "link_preview_options": {"is_disabled": True},  # current name of disable_web_page_preview
            },
        )

    def send_messages(self, texts: Sequence[str]) -> None:
        for text in texts:
            self.send_message(text)

    def recent_chats(self) -> list[tuple[str, str]]:
        """(chat id, name) of chats that recently messaged the bot, for first-time setup."""
        updates = self._call("getUpdates", json={"timeout": 0}) or []
        chats: dict[str, str] = {}
        for u in updates:
            chat = (u.get("message") or u.get("edited_message") or {}).get("chat") or {}
            if "id" in chat:
                name = chat.get("username") or chat.get("first_name") or chat.get("title") or ""
                chats[str(chat["id"])] = name
        return list(chats.items())

    def send_document(self, filename: str, content: bytes, caption: str | None = None) -> None:
        data = {"chat_id": self.creds.chat_id}
        if caption:
            data |= {"caption": caption, "parse_mode": "HTML"}
        self._call("sendDocument", data=data, files={"document": (filename, content, "text/csv")})
