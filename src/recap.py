"""Weekly 'Actually Worth Remembering' recap built from saved digests/*.md files."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from .models import DigestItem, WeeklyRecap
from .text_utils import is_junk_summary, truncate

_DATE_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
_ITEM_RE = re.compile(r"^- (?:⚠️\s*)?\*\*\[([^\]]+)\]\((https?://[^)\s]+)\)\*\*")


def _unescape_md(text: str) -> str:
    return text.replace(r"\[", "[").replace(r"\]", "]").replace(r"\`", "`")


def _parse_archive_items(path: Path, day_str: str) -> list[DigestItem]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    items: list[DigestItem] = []
    section = ""
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("## "):
            section = line[3:].strip()
            i += 1
            continue
        match = _ITEM_RE.match(line)
        if match:
            title = _unescape_md(match.group(1)).strip()
            url = match.group(2).strip()
            summary = ""
            # Peek next couple lines for <sub> meta and plain summary text.
            j = i + 1
            while j < len(lines) and j <= i + 3:
                nxt = lines[j].strip()
                if not nxt or nxt.startswith(("-", "## ", "---")):
                    break
                if nxt.startswith("<sub>"):
                    j += 1
                    continue
                if nxt.startswith(("Why it matters:", "HN check:")):
                    j += 1
                    continue
                if not is_junk_summary(nxt):
                    summary = truncate(nxt, 180)
                    break
                j += 1
            score = 1.0
            if "Security" in section or "CISA" in section:
                score = 3.0
            elif "Top Stories" in section or "Engineering" in section:
                score = 2.5
            elif "Releases" in section or "Tool Changelogs" in section:
                score = 2.0
            if summary:
                score += 0.5
            items.append(
                DigestItem(
                    source=day_str,
                    title=title,
                    url=url,
                    summary=summary,
                    meta=day_str,
                    tier="editorial",
                    score=score,
                    published=day_str,
                )
            )
        i += 1
    return items


def build_weekly_recap(
    archive_dir: Path,
    *,
    today_slug: str,
    days: int = 7,
    max_items: int = 5,
) -> WeeklyRecap | None:
    """Collect the week's strongest items from archived daily Markdown files."""
    if not archive_dir.exists():
        return None
    try:
        ref_date = datetime.strptime(today_slug, "%Y-%m-%d").date()
    except ValueError:
        return None
    cutoff = ref_date - timedelta(days=max(1, days))

    seen_urls: set[str] = set()
    collected: list[DigestItem] = []
    days_found = 0

    for md_file in sorted(archive_dir.glob("*.md"), reverse=True):
        m = _DATE_FILE_RE.match(md_file.name)
        if not m:
            continue
        day_str = m.group(1)
        try:
            file_date = datetime.strptime(day_str, "%Y-%m-%d").date()
        except ValueError:
            continue
        if file_date < cutoff or file_date > ref_date:
            continue
        days_found += 1
        for item in _parse_archive_items(md_file, day_str):
            if item.url in seen_urls:
                continue
            seen_urls.add(item.url)
            collected.append(item)

    if not collected:
        return None

    collected.sort(key=lambda it: (it.score, it.published), reverse=True)
    top = collected[:max_items]
    bullets = [f"{item.title} ({item.published})" for item in top[:3]]
    return WeeklyRecap(
        days_covered=days_found,
        headline=f"Top stories from the last {days_found} digest day(s)",
        top_items=top,
        summary_bullets=bullets,
    )
