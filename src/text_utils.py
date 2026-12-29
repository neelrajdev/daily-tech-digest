"""Text sanitization, Markdown cleanup, HTML stripping, and URL/token helpers."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WS_RE = re.compile(r"\s+")
_MD_ESCAPE_RE = re.compile(r"([\[\]`])")
_MD_LINK_RE = re.compile(r"\[((?:[^\[\]]|\[[^\]]*\])+)\]\([^)]+\)")
_MD_HEADING_RE = re.compile(r"(?m)^\s*#{1,6}\s*")
_MD_BULLET_RE = re.compile(r"(?m)^\s*[-*+]\s+")
_MD_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")

_JUNK_SUMMARIES = {
    "comments",
    "comment",
    "read more",
    "continue reading",
    "discussion",
    "link",
    "article",
    "view post",
    "no description provided.",
}

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "you", "your", "into", "over", "under",
    "about", "after", "before", "how", "why", "what", "when", "where", "who",
    "new", "now", "out", "can", "will", "just", "its", "their", "our", "more",
    "most", "than", "also", "using", "use", "via", "all", "off", "one", "two",
    "show", "ask", "tell", "blog", "post", "release", "notes", "update", "news",
}


def clean_text(raw: str | None) -> str:
    """Strip HTML tags/entities and collapse whitespace into a single line."""
    if not raw:
        return ""
    text = _SCRIPT_STYLE_RE.sub(" ", raw)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def clean_markdown_prose(raw: str | None) -> str:
    """Convert raw Markdown (e.g., GitHub release notes) into readable plain prose."""
    if not raw:
        return ""
    text = _MD_CODE_FENCE_RE.sub(" ", raw)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _MD_HEADING_RE.sub("", text)
    text = _MD_BULLET_RE.sub("", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    # Remove HTML comments / tags and collapse lines cleanly
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    lines = [clean_text(ln) for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and ln.lower() not in {"what's changed", "full changelog"}]
    joined = ". ".join(ln.rstrip(".") for ln in lines[:4])
    return clean_text(joined + ("." if joined and not joined.endswith((".", "!", "?")) else ""))


def is_junk_summary(text: str | None) -> bool:
    """Return True if an RSS/scraped summary is empty or just boilerplate like 'Comments'."""
    if not text:
        return True
    cleaned = clean_text(text).lower().strip(" .:-[]()")
    if not cleaned:
        return True
    if cleaned in _JUNK_SUMMARIES:
        return True
    if cleaned.startswith(("comments on ", "read more at ", "submitted by ")):
        return True
    return len(cleaned) < 28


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

    try:
        iso_candidate = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def extract_domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def is_blocked_domain(url: str, blocked_domains: list[str]) -> bool:
    if not blocked_domains:
        return False
    host = extract_domain(url)
    if not host:
        return False
    return any(host == d.lower() or host.endswith(f".{d.lower()}") for d in blocked_domains if d)


def tokenize_headline(title: str) -> set[str]:
    return {
        tok for tok in _TOKEN_RE.findall((title or "").lower()) if tok not in _STOPWORDS
    }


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
