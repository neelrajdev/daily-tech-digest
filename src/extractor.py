"""Safe article meta-description / lead-paragraph extractor (no AI key needed)."""

from __future__ import annotations

import html
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

from .config import ExtractorConfig
from .http_client import http_get_bytes
from .models import DigestItem
from .text_utils import clean_text, is_junk_summary, truncate

_META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(r'([a-zA-Z0-9:_-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')
_PARAGRAPH_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.IGNORECASE | re.DOTALL)
_SKIP_EXTS = (".pdf", ".zip", ".tar.gz", ".png", ".jpg", ".jpeg", ".gif", ".mp4", ".mp3")


def _parse_attrs(tag: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for m in _ATTR_RE.finditer(tag):
        key = m.group(1).lower()
        val = m.group(2) if m.group(2) is not None else m.group(3)
        attrs[key] = html.unescape(val or "").strip()
    return attrs


def extract_summary_from_html(raw_html: str) -> str:
    """Extract og:description, twitter:description, meta description, or first lead paragraph."""
    candidates: dict[str, str] = {}
    for match in _META_TAG_RE.finditer(raw_html):
        attrs = _parse_attrs(match.group(0))
        content = clean_text(attrs.get("content", ""))
        if not content or is_junk_summary(content):
            continue
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        if key in {"og:description", "twitter:description", "description"} and key not in candidates:
            candidates[key] = content

    for preferred in ("og:description", "twitter:description", "description"):
        if preferred in candidates:
            return truncate(candidates[preferred], 260)

    # Fallback: first substantial paragraph outside script/style noise.
    for p_match in _PARAGRAPH_RE.finditer(raw_html):
        text = clean_text(p_match.group(1))
        if len(text) >= 65 and not is_junk_summary(text):
            low = text.lower()
            if any(skip in low for skip in ("cookie", "subscribe", "sign up", "javascript", "all rights reserved")):
                continue
            return truncate(text, 260)
    return ""


def _should_fetch(url: str) -> bool:
    low = url.lower()
    if not low.startswith(("https://", "http://")):
        return False
    if low.endswith(_SKIP_EXTS):
        return False
    if "news.ycombinator.com/item" in low:
        return False
    return True


def _fetch_one(url: str, cfg: ExtractorConfig) -> str:
    try:
        raw = http_get_bytes(
            url,
            headers={
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
                "Accept-Language": "en-US,en;q=0.8",
            },
            timeout=cfg.timeout_seconds,
            retries=0,
            max_bytes=cfg.max_bytes,
        )
        text = raw.decode("utf-8", errors="replace")
        return extract_summary_from_html(text)
    except Exception:
        return ""


def enrich_missing_summaries(items: list[DigestItem], cfg: ExtractorConfig) -> int:
    """Populate missing or junk summaries in place via bounded parallel page fetches."""
    if not cfg.enabled or cfg.max_fetches_per_run <= 0:
        return 0

    targets = [
        item
        for item in items
        if is_junk_summary(item.summary) and _should_fetch(item.url)
    ][: cfg.max_fetches_per_run]
    if not targets:
        return 0

    enriched = 0
    with ThreadPoolExecutor(max_workers=5) as pool:
        future_map = {pool.submit(_fetch_one, item.url, cfg): item for item in targets}
        for future in as_completed(future_map):
            item = future_map[future]
            summary = future.result()
            if summary:
                item.summary = summary
                enriched += 1
            elif is_junk_summary(item.summary):
                item.summary = ""
    return enriched
