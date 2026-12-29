"""Format DigestReport into Markdown, Rich Discord Embeds, Telegram HTML, and ntfy text."""

from __future__ import annotations

import html
from typing import Any

from .models import DigestItem, DigestReport
from .text_utils import safe_md_title, truncate

_TIER_BADGE = {
    "official": "OFFICIAL",
    "editorial": "NEWS",
    "community": "COMMUNITY",
}

_COLOR_BLURPLE = 0x5865F2
_COLOR_BLUE = 0x2B90D9
_COLOR_GOLD = 0xF0B232
_COLOR_RED = 0xE03E3E
_COLOR_PURPLE = 0x8B5CF6
_COLOR_GREEN = 0x2ECC71
_COLOR_SLATE = 0x64748B


def _tier_label(item: DigestItem) -> str:
    label = _TIER_BADGE.get(item.tier, "COMMUNITY")
    if item.corroborated_by:
        return f"{label} · corroborated ({len(item.corroborated_by) + 1} sources)"
    return label


def _embed_char_count(embed: dict[str, Any]) -> int:
    total = len(str(embed.get("title", ""))) + len(str(embed.get("description", "")))
    footer = embed.get("footer")
    if isinstance(footer, dict):
        total += len(str(footer.get("text", "")))
    for field in embed.get("fields", []):
        total += len(str(field.get("name", ""))) + len(str(field.get("value", "")))
    return total


def batch_discord_embeds(
    embeds: list[dict[str, Any]],
    *,
    max_embeds: int = 10,
    max_total_chars: int = 5800,
) -> list[list[dict[str, Any]]]:
    """Pack Discord embeds into webhook payloads staying strictly under API limits."""
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_chars = 0

    for embed in embeds:
        size = _embed_char_count(embed)
        if current and (len(current) >= max_embeds or current_chars + size > max_total_chars):
            batches.append(current)
            current = [embed]
            current_chars = size
        else:
            current.append(embed)
            current_chars += size

    if current:
        batches.append(current)
    return batches


def _section_list(report: DigestReport) -> list[tuple[str, str, list[DigestItem]]]:
    candidates: list[tuple[str, str, list[DigestItem]]] = []
    if report.top_stories:
        candidates.append(("📰", "Top Stories", report.top_stories))
    else:
        if report.rss:
            candidates.append(("✍️", "News & Engineering Blogs", report.rss))
        if report.hacker_news:
            candidates.append(("🔥", "Hacker News", report.hacker_news))
    if report.security:
        candidates.append(("🛡️", "Security & CVE Radar (CISA KEV)", report.security))
    if report.arxiv:
        candidates.append(("📄", "arXiv Research Watch", report.arxiv))
    if report.releases:
        candidates.append(("🚀", "Tool Changelogs & Releases", report.releases))
    if report.github_trending:
        candidates.append(("📈", "Rising GitHub Repos", report.github_trending))
    return [(e, t, items) for e, t, items in candidates if items]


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
    mode_tag = "Sunday Deep Read" if report.mode == "sunday" else ("Weekly Recap" if report.mode == "weekly" else "Daily Brief")
    editor_tag = f" · Edited by {report.editor_used}" if report.editor_used else ""

    lines = [
        f"# {report.title} — {report.date_label}",
        "",
        f"> **{mode_tag}** · **~{est} min read** · **{report.total_items} items** · "
        f"{report.timezone_label}{editor_tag}",
        "",
    ]

    if report.tldr:
        lines.append("## ⚡ TL;DR of the Day")
        lines.append("")
        for bullet in report.tldr:
            lines.append(f"- {bullet}")
        lines.append("")

    if report.weekly_recap and report.weekly_recap.top_items:
        lines.append(f"## 🗓️ Weekly Recap ({report.weekly_recap.headline})")
        lines.append("")
        if report.weekly_recap.summary_bullets:
            for b in report.weekly_recap.summary_bullets:
                lines.append(f"- {b}")
            lines.append("")
        for item in report.weekly_recap.top_items:
            lines.append(f"- **[{safe_md_title(item.title)}]({item.url})** ({item.published})")
        lines.append("")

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
                meta_text = f"`{_tier_label(item)}`"
                if item.meta:
                    meta_text += f" · {item.meta}"
                lines.append(f"  <sub>{meta_text}</sub>")
                if item.summary:
                    lines.append(f"  {item.summary}")
                if item.why_it_matters:
                    lines.append(f"  **Why it matters:** {item.why_it_matters}")
                if item.reality_check:
                    lines.append(f"  **HN check:** {item.reality_check}")
            lines.append("")

    if report.interview_case:
        ic = report.interview_case
        lines.append("## 🧠 System Design / Interview Mini-Case")
        lines.append("")
        lines.append(f"**[{safe_md_title(ic.title)}]({ic.url})** · _{ic.source}_")
        lines.append(f"- **What happened:** {ic.what_happened}")
        lines.append(f"- **How it was solved:** {ic.how_solved}")
        lines.append(f"- **Interview concept:** {ic.interview_concept}")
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


def _story_field_value(item: DigestItem, *, max_len: int = 900) -> str:
    parts: list[str] = []
    badge = f"`{_tier_label(item)}`"
    if item.meta:
        parts.append(f"{badge} · *{truncate(item.meta, 80)}*")
    else:
        parts.append(badge)

    if item.summary:
        parts.append(truncate(item.summary, 360))
    if item.why_it_matters:
        parts.append(f"**Why it matters:** {truncate(item.why_it_matters, 160)}")
    if item.reality_check:
        parts.append(f"**HN check:** {truncate(item.reality_check, 170)}")

    links = [f"[Read](<{item.url}>)"]
    if item.comments_url and item.comments_url != item.url:
        links.append(f"[Discussion](<{item.comments_url}>)")
    parts.append(" · ".join(links))
    return truncate("\n".join(parts), max_len)


def render_discord_embed_batches(
    report: DigestReport, *, reading_wpm: int = 200
) -> list[list[dict[str, Any]]]:
    """Render readable, color-coded Discord Embed cards packed within webhook limits."""
    est = report.estimated_minutes(reading_wpm)
    mode_label = (
        "Sunday Deep Read"
        if report.mode == "sunday"
        else ("Weekly Recap" if report.mode == "weekly" else "Morning Brief")
    )
    editor_label = f" · AI Editor ({report.editor_used})" if report.editor_used else " · Extractive Brief"

    embeds: list[dict[str, Any]] = []

    # 1. Header + TL;DR card
    tldr_lines = [f"• {truncate(b, 160)}" for b in report.tldr] if report.tldr else [
        "Curated, noise-filtered tech briefing — read once, close the tab."
    ]
    embeds.append(
        {
            "title": truncate(f"{report.title} — {report.date_label}", 240),
            "description": truncate(
                f"**{mode_label}** · ~{est} min read · {report.total_items} items{editor_label}\n\n"
                + "**⚡ TL;DR of the Day**\n"
                + "\n".join(tldr_lines),
                1200,
            ),
            "color": _COLOR_BLURPLE,
            "footer": {"text": "Official = first-party · News = vetted outlets · Community = filtered"},
        }
    )

    # 2. Top Stories (actual readable news summaries inside Discord!)
    stories = report.primary_stories
    if stories:
        # Split into cards of up to 3 stories so mobile reading stays breezy.
        for chunk_idx in range(0, len(stories), 3):
            group = stories[chunk_idx : chunk_idx + 3]
            fields = []
            for item in group:
                prefix = "⚠️ " if item.breaking else ""
                fields.append(
                    {
                        "name": truncate(f"{prefix}{item.title}", 240),
                        "value": _story_field_value(item),
                        "inline": False,
                    }
                )
            heading = "📰 Top Stories" if chunk_idx == 0 else "📰 Top Stories (cont.)"
            embeds.append({"title": heading, "color": _COLOR_BLUE, "fields": fields})

    # 3. System Design / Interview Mini-Case
    if report.interview_case:
        ic = report.interview_case
        embeds.append(
            {
                "title": "🧠 System Design / Interview Mini-Case",
                "description": truncate(f"**[{safe_md_title(ic.title)}](<{ic.url}>)** · *{ic.source}*", 280),
                "color": _COLOR_GOLD,
                "fields": [
                    {"name": "What happened", "value": truncate(ic.what_happened, 400), "inline": False},
                    {"name": "How it was solved", "value": truncate(ic.how_solved, 400), "inline": False},
                    {"name": "Interview concept", "value": truncate(ic.interview_concept, 220), "inline": False},
                ],
            }
        )

    # 4. Security & CVE Radar
    if report.security:
        embeds.append(
            {
                "title": "🛡️ Security & CVE Radar (CISA KEV)",
                "color": _COLOR_RED,
                "fields": [
                    {
                        "name": truncate(f"⚠️ {item.title}", 240),
                        "value": _story_field_value(item, max_len=600),
                        "inline": False,
                    }
                    for item in report.security[:3]
                ],
            }
        )

    # 5. arXiv Research Watch
    if report.arxiv:
        embeds.append(
            {
                "title": "📄 arXiv Research Watch",
                "color": _COLOR_PURPLE,
                "fields": [
                    {
                        "name": truncate(item.title, 240),
                        "value": _story_field_value(item, max_len=600),
                        "inline": False,
                    }
                    for item in report.arxiv[:3]
                ],
            }
        )

    # 6. Tool Changelogs & Releases
    if report.releases:
        embeds.append(
            {
                "title": "🚀 Tool Changelogs & Releases",
                "color": _COLOR_GREEN,
                "fields": [
                    {
                        "name": truncate(f"{'⚠️ ' if item.breaking else ''}{item.title}", 240),
                        "value": _story_field_value(item, max_len=500),
                        "inline": False,
                    }
                    for item in report.releases[:4]
                ],
            }
        )

    # 7. Rising GitHub Repos (compact)
    if report.github_trending:
        repo_lines = [
            f"• **[{safe_md_title(r.title)}](<{r.url}>)** ({r.meta})\n  {truncate(r.summary, 140)}"
            for r in report.github_trending[:3]
        ]
        embeds.append(
            {
                "title": "📈 Rising GitHub Repos",
                "color": _COLOR_SLATE,
                "description": truncate("\n".join(repo_lines), 1200),
            }
        )

    # 8. Sunday Weekly Recap
    if report.weekly_recap and report.weekly_recap.top_items:
        recap = report.weekly_recap
        bullet_block = "\n".join(f"• {truncate(b, 150)}" for b in recap.summary_bullets[:3])
        link_block = "\n".join(
            f"• [{safe_md_title(truncate(i.title, 90))}](<{i.url}>) ({i.published})"
            for i in recap.top_items[:5]
        )
        desc = (
            f"**{recap.headline}**\n{bullet_block}\n\n**Top Reads This Week:**\n{link_block}"
            if bullet_block
            else f"**{recap.headline}**\n{link_block}"
        )
        embeds.append(
            {
                "title": "🗓️ Weekly Recap — Worth Remembering",
                "color": _COLOR_PURPLE,
                "description": truncate(desc, 1400),
            }
        )

    return batch_discord_embeds(embeds)


def render_discord_chunks(
    report: DigestReport, *, reading_wpm: int = 200, max_chars: int = 1900
) -> list[str]:
    """Legacy plain-text Discord chunks (now includes summaries for ALL items)."""
    est = report.estimated_minutes(reading_wpm)
    lines = [
        f"**{report.title} — {report.date_label}**",
        f"~{est} min read · {report.total_items} items · read once, close the tab.",
        "",
    ]
    if report.tldr:
        lines.append("**⚡ TL;DR**")
        for bullet in report.tldr:
            lines.append(f"• {truncate(bullet, 140)}")
        lines.append("")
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
                lines.append(f"  _{_tier_label(item)} · {item.meta}_")
            if item.summary:
                lines.append(f"  {truncate(item.summary, 200)}")
            if item.why_it_matters:
                lines.append(f"  **Why:** {truncate(item.why_it_matters, 140)}")
            if item.reality_check:
                lines.append(f"  **HN check:** {truncate(item.reality_check, 140)}")
        lines.append("")
    return chunk_lines(lines, max_chars)


def render_telegram_chunks(
    report: DigestReport, *, reading_wpm: int = 200, max_chars: int = 3900
) -> list[str]:
    """Render Telegram HTML-mode chunks with summaries and proper escaping."""
    est = report.estimated_minutes(reading_wpm)
    lines = [
        f"<b>{html.escape(report.title)} — {html.escape(report.date_label)}</b>",
        f"<i>~{est} min read · {report.total_items} items · read once, close the tab.</i>",
        "",
    ]
    if report.tldr:
        lines.append("<b>⚡ TL;DR</b>")
        for bullet in report.tldr:
            lines.append(f"• {html.escape(truncate(bullet, 150))}")
        lines.append("")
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
                lines.append(f"  <i>{html.escape(_tier_label(item))} · {html.escape(item.meta)}</i>")
            if item.summary:
                lines.append(f"  {html.escape(truncate(item.summary, 220))}")
            if item.why_it_matters:
                lines.append(f"  <b>Why:</b> {html.escape(truncate(item.why_it_matters, 150))}")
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

    if report.tldr:
        lines.append("**⚡ TL;DR**")
        for bullet in report.tldr[:3]:
            lines.append(f"- {truncate(bullet, 120)}")
        lines.append("")

    for emoji, heading, items in _section_list(report):
        lines.append(f"**{emoji} {heading}**")
        for item in items[:3]:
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
