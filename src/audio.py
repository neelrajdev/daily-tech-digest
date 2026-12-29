"""Optional 2-minute spoken morning audio briefing via free edge-tts (no API key)."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from .config import AudioConfig
from .models import DigestReport
from .text_utils import clean_text, truncate

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def _speakable(text: str) -> str:
    text = _MD_LINK_RE.sub(r"\1", text or "")
    text = re.sub(r"[*_`#>]+", " ", text)
    return clean_text(text)


def build_audio_script(report: DigestReport, *, max_words: int = 300) -> str:
    """Build a crisp, natural radio-style spoken script capped near 2 minutes."""
    greeting = (
        f"Good morning. Here is your {report.title} for {report.date_label}."
        if report.mode != "sunday"
        else f"Good Sunday morning. Here is your deep read {report.title} for {report.date_label}."
    )
    parts = [greeting]

    if report.tldr:
        parts.append("Quick headlines first.")
        for bullet in report.tldr[:3]:
            parts.append(_speakable(bullet).rstrip(".") + ".")

    stories = report.primary_stories[:4]
    if stories:
        parts.append("Now the top stories.")
        for idx, item in enumerate(stories, start=1):
            line = f"Story {idx}, from {item.source}: {_speakable(item.title).rstrip('.')}."
            if item.summary:
                line += f" {_speakable(truncate(item.summary, 180)).rstrip('.')}."
            if item.why_it_matters:
                line += f" Why it matters: {_speakable(item.why_it_matters).rstrip('.')}."
            parts.append(line)

    if report.security:
        sec = report.security[0]
        parts.append(
            f"Security alert from CISA: {_speakable(truncate(sec.title, 100)).rstrip('.')}."
        )

    if report.interview_case:
        parts.append(
            f"Today's engineering lesson is about {_speakable(report.interview_case.interview_concept).rstrip('.')}."
        )

    if report.releases:
        rel_names = ", ".join(r.title.split(" — ")[0] for r in report.releases[:3])
        parts.append(f"Stack updates include {rel_names}.")

    parts.append("That is your briefing. Close the tabs and have a productive day.")

    words = " ".join(parts).split()
    if len(words) > max_words:
        words = words[: max_words - 10] + [
            "That", "wraps", "up", "your", "briefing.", "Have", "a", "great", "day."
        ]
    return " ".join(words)


def generate_audio_brief(
    report: DigestReport,
    cfg: AudioConfig,
    output_path: Path,
) -> Path | None:
    """Synthesize an MP3 audio brief using edge-tts if installed; else return None."""
    if not cfg.enabled or report.total_items == 0:
        return None
    try:
        import edge_tts  # type: ignore[import-not-found]
    except ImportError:
        return None

    script = build_audio_script(report, max_words=cfg.max_words)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    async def _run() -> None:
        communicate = edge_tts.Communicate(script, voice=cfg.voice, rate=cfg.rate)
        await communicate.save(str(output_path))

    asyncio.run(_run())
    if output_path.exists() and output_path.stat().st_size > 0:
        return output_path
    return None
