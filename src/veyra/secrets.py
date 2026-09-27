"""Secrets from the environment (GitHub Secrets) or a local, git-ignored `.env` (HANDOFF §3.5).

A tiny `KEY=VALUE` reader instead of a dependency. Values already in the environment win. Nothing here
prints or logs a value.
"""

from __future__ import annotations

import os
from pathlib import Path

from veyra.digest.telegram import TelegramCredentials


class MissingSecret(Exception):
    pass


def load_dotenv(path: Path | str = ".env") -> list[str]:
    """Set variables from `path` that aren't already set. Returns the names that were loaded."""
    p = Path(path)
    if not p.is_file():
        return []
    loaded = []
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def telegram_credentials() -> TelegramCredentials:
    token, chat = (
        os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
        os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
    )
    missing = [n for n, v in (("TELEGRAM_BOT_TOKEN", token), ("TELEGRAM_CHAT_ID", chat)) if not v]
    if missing:
        raise MissingSecret(f"missing {', '.join(missing)} (set in the environment or a local .env)")
    return TelegramCredentials(token=token, chat_id=chat)
