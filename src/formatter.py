"""Format DigestReport into Markdown, Discord, Telegram HTML, and ntfy text."""

from __future__ import annotations

import html

from .models import DigestItem, DigestReport
from .text_utils import safe_md_title, truncate


def _section_list(report: DigestReport) -> list[tuple[str, str, list[DigestItem]]]:
    """Return non-empty (emoji, heading, items) sections in display order."""
    candidates = [
        ("🔥", "Hacker News", report.hacker_news),
        ("✍️", "Engineering Blogs", report.rss),
        ("📈", "Rising GitHub Repos", report.github_trending),
        ("📄", "arXiv Research Watch", report.arxiv),
        ("🚀", "Tool Changelogs & Releases", report.releases),
    ]
    return [(emoji, title, items) for emoji, title, items in candidates if items]


def chunk_lines(lines: list[str], limit: int) -> list[str]:
    """Pack lines into chunks strictly <= limit characters without mid-line splits."""
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in lines:
        if len(line) > limit:
            if current:
                chunks.append("\n".join(current))
                current = []
                current_len = 0
            start = 0
            while start < len(line):
                chunks.append(line[start : start + limit])
                start += limit
            continue

        added = len(line) + (1 if current else 0)
        if current and current_len + added > limit:
            chunks.append("\n".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += added

    if current:
        chunks.append("\n".join(current))
    return chunks


def render_markdown(report: DigestReport, *, reading_wpm: int = 200) -> str:
    """Render full Markdown digest for GitHub Issues, archives, and Job Summaries."""
    est = report.estimated_minutes(reading_wpm)
    lines = [
        f"# {report.title} — {report.date_label}",
        "",
        f"> **~{est} min read** · **{report.total_items} curated items** · "
        f"{report.timezone_label} · read once, close the tab.",
        "",
    ]

    sections = _section_list(report)
    if not sections:
        lines.append("Nothing new matched your filters today. Enjoy the quiet morning!")
    else:
        for emoji, heading, items in sections:
            lines.append(f"## {emoji} {heading}")
            lines.append("")
            for item in items:
                title = safe_md_title(item.title)
                badge = "⚠️ " if item.breaking else ""
                link_line = f"- {badge}**[{title}]({item.url})**"
                if item.comments_url and item.comments_url != item.url:
                    link_line += f" · [discussion]({item.comments_url})"
                lines.append(link_line)
                if item.meta:
                    lines.append(f"  <sub>{item.meta}</sub>")
                if item.summary:
                    lines.append(f"  {item.summary}")
            lines.append("")

    if report.warnings:
        lines.append("---")
        lines.append("<details><summary>Source warnings</summary>")
        lines.append("")
        for warn in report.warnings:
            lines.append(f"- {warn}")
        lines.append("")
        lines.append("</details>")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_discord_chunks(
    report: DigestReport, *, reading_wpm: int = 200, max_chars: int = 1900
) -> list[str]:
    """Render Discord-safe chunks with angle-bracket links to suppress noisy embeds."""
    est = report.estimated_minutes(reading_wpm)
    lines = [
        f"**{report.title} — {report.date_label}**",
        f"~{est} min read · {report.total_items} items · read once, close the tab.",
        "",
    ]
    for emoji, heading, items in _section_list(report):
        lines.append(f"**{emoji} {heading}**")
        for item in items:
            title = safe_md_title(truncate(item.title, 110))
            badge = "⚠️ " if item.breaking else ""
            row = f"• {badge}[{title}](<{item.url}>)"
            if item.comments_url and item.comments_url != item.url:
                row += f" ([disc](<{item.comments_url}>))"
            lines.append(row)
            if item.meta:
                lines.append(f"  _{item.meta}_")
            if item.summary and item.source in {"arXiv", "Releases"}:
                lines.append(f"  {truncate(item.summary, 160)}")
        lines.append("")
    return chunk_lines([ln for ln in lines], max_chars)


def render_telegram_chunks(
    report: DigestReport, *, reading_wpm: int = 200, max_chars: int = 3900
) -> list[str]:
    """Render Telegram HTML-mode chunks with proper escaping."""
    est = report.estimated_minutes(reading_wpm)
    lines = [
        f"<b>{html.escape(report.title)} — {html.escape(report.date_label)}</b>",
        f"<i>~{est} min read · {report.total_items} items · read once, close the tab.</i>",
        "",
    ]
    for emoji, heading, items in _section_list(report):
        lines.append(f"<b>{emoji} {html.escape(heading)}</b>")
        for item in items:
            title = html.escape(truncate(item.title, 120))
            url = html.escape(item.url, quote=True)
            badge = "⚠️ " if item.breaking else ""
            row = f"• {badge}<a href=\"{url}\">{title}</a>"
            if item.comments_url and item.comments_url != item.url:
                curl = html.escape(item.comments_url, quote=True)
                row += f" (<a href=\"{curl}\">disc</a>)"
            lines.append(row)
            if item.meta:
                lines.append(f"  <i>{html.escape(item.meta)}</i>")
            if item.summary and item.source in {"arXiv", "Releases"}:
                lines.append(f"  {html.escape(truncate(item.summary, 180))}")
        lines.append("")
    return chunk_lines(lines, max_chars)


def render_ntfy_body(
    report: DigestReport,
    *,
    reading_wpm: int = 200,
    issue_url: str = "",
    max_bytes: int = 3500,
) -> str:
    """Render a compact Markdown notification body suitable for ntfy.sh."""
    est = report.estimated_minutes(reading_wpm)
    lines = [f"~{est} min read · {report.total_items} items"]
    if issue_url:
        lines.append(f"Full digest: {issue_url}")
    lines.append("")

    for emoji, heading, items in _section_list(report):
        lines.append(f"**{emoji} {heading}**")
        for item in items:
            badge = "⚠️ " if item.breaking else ""
            title = safe_md_title(truncate(item.title, 90))
            lines.append(f"- {badge}[{title}]({item.url})")
        lines.append("")

    body = "\n".join(lines).strip()
    encoded = body.encode("utf-8")
    if len(encoded) <= max_bytes:
        return body
    trimmed = encoded[: max_bytes - 40].decode("utf-8", errors="ignore").rsplit("\n", 1)[0]
    suffix = f"\n\n…full digest: {issue_url}" if issue_url else "\n\n…"
    return trimmed + suffix
