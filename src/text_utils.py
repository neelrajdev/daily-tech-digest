"""Text sanitization, HTML stripping, and date parsing helpers."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WS_RE = re.compile(r"\s+")
_MD_ESCAPE_RE = re.compile(r"([\[\]`])")


def clean_text(raw: str | None) -> str:
    """Strip HTML tags/entities and collapse whitespace into a single line."""
    if not raw:
        return ""
    text = _SCRIPT_STYLE_RE.sub(" ", raw)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def truncate(text: str, max_chars: int = 220, *, strip_html: bool = False) -> str:
    """Truncate cleanly at a word boundary with an ellipsis."""
    cleaned = clean_text(text) if strip_html else _WS_RE.sub(" ", text or "").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 1:
        return "…"
    cut = max_chars - 1
    if cleaned[cut].isspace():
        clipped = cleaned[:cut]
    else:
        clipped = cleaned[:cut].rsplit(" ", 1)[0]
    clipped = clipped.rstrip(",;:.!?- ")
    if not clipped:
        clipped = cleaned[:cut].rstrip()
    return f"{clipped}…"


def safe_md_title(text: str) -> str:
    """Prevent brackets or backticks in scraped titles from breaking Markdown links."""
    normalized = _WS_RE.sub(" ", text or "").strip()
    return _MD_ESCAPE_RE.sub(lambda m: f"\\{m.group(1)}", normalized)


def parse_datetime(value: str | None) -> datetime | None:
    """Parse RFC 2822 or ISO 8601 timestamps into timezone-aware UTC datetimes."""
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None

    # ISO 8601 (handles trailing Z and offsets)
    try:
        iso_candidate = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    # RFC 2822 (common in RSS 2.0 pubDate)
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def matches_keywords(
    text: str,
    *,
    include_keywords: list[str] | None = None,
    exclude_keywords: list[str] | None = None,
) -> bool:
    """Case-insensitive substring filter for include/exclude lists."""
    haystack = text.lower()
    if exclude_keywords:
        if any(kw.lower() in haystack for kw in exclude_keywords if kw):
            return False
    if include_keywords:
        return any(kw.lower() in haystack for kw in include_keywords if kw)
    return True
