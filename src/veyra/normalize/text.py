"""Text helpers shared by the normalisers: HTML → text, folding, sentence splitting, pattern compilation."""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache

from selectolax.lexbor import LexborHTMLParser as HTMLParser

_BLOCK_END = re.compile(r"(?i)<\s*(?:br\s*/?|/\s*(?:p|div|li|ul|ol|h[1-6]|tr|table|section))\s*>")
_LI_START = re.compile(r"(?i)<\s*li\b[^>]*>")
_DASHES = re.compile(r"[‐-―−]")  # hyphen, en/em dash, minus → "-"
_SPACES = re.compile(r"[ \t  -​]+")


def strip_html(markup: str | None) -> str | None:
    """HTML (or HTML-escaped HTML, as Greenhouse sends) → plain text with one block per line."""
    if markup is None:
        return None
    if "&lt;" in markup and "<" not in markup:
        markup = html.unescape(markup)
    markup = _LI_START.sub("\n• ", _BLOCK_END.sub("\n", markup))
    text = HTMLParser(markup).text(deep=True, separator="")
    return re.sub(r"\n{2,}", "\n", clean_text(html.unescape(text)))


def clean_text(text: str) -> str:
    """NFKC, unified dashes, collapsed spaces, at most one blank line in a row. Case is preserved."""
    text = _DASHES.sub("-", unicodedata.normalize("NFKC", text))
    lines = [_SPACES.sub(" ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def fold(text: str) -> str:
    """Lowercase single-line form used for matching."""
    return _SPACES.sub(" ", clean_text(text).replace("\n", " ")).lower()


_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+(?=[\"'(•*\-]?[A-Z0-9])|\n+")


def sentences(text: str) -> list[str]:
    """Split on newlines and sentence punctuation. Decimals like '2.5' and 'Sr.Engineer' stay intact."""
    return [s.strip(" •*-\t") for s in _SENTENCE_END.split(text) if s and s.strip(" •*-\t")]


def _wrap(pattern: str, whole_word: bool) -> str:
    return rf"(?<![\w])(?:{pattern})(?![\w])" if whole_word else f"(?:{pattern})"


@lru_cache(maxsize=512)
def _compile(patterns: tuple[str, ...], whole_word: bool) -> re.Pattern[str] | None:
    if not patterns:
        return None
    return re.compile("|".join(_wrap(p, whole_word) for p in patterns), re.IGNORECASE)


def compile_any(patterns: Iterable[str], *, whole_word: bool = False) -> re.Pattern[str] | None:
    """One case-insensitive alternation over config patterns (cached). None when the list is empty.

    whole_word=True adds (?<!\\w)…(?!\\w) so marker 'intern' does not fire inside 'internal'.
    """
    return _compile(tuple(patterns), whole_word)


def find_any(patterns: Iterable[str], text: str, *, whole_word: bool = False) -> re.Match[str] | None:
    rx = compile_any(patterns, whole_word=whole_word)
    return rx.search(text) if rx else None


def find_all(patterns: Iterable[str], text: str, *, whole_word: bool = False) -> list[re.Match[str]]:
    rx = compile_any(patterns, whole_word=whole_word)
    return list(rx.finditer(text)) if rx else []


def first_matching(patterns: Iterable[str], text: str, *, whole_word: bool = False) -> str | None:
    """The first config pattern (in list order) that matches, e.g. to know *which* ladder key fired."""
    for p in patterns:
        if find_any((p,), text, whole_word=whole_word):
            return p
    return None
