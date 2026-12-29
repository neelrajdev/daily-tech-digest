"""One-shot AI News Editor that turns raw candidates into readable Morning Brew-style news."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from .config import SummarizerConfig
from .http_client import http_post_json
from .models import DigestItem, InterviewCase, WeeklyRecap
from .ranking import pick_fallback_interview_case
from .summarizer import active_provider
from .text_utils import clean_text, truncate

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

EDITOR_SYSTEM_PROMPT = """You are a sharp, zero-hype tech news editor writing a morning briefing for a computer science student.
You will receive a JSON array of candidate stories with integer ids (0, 1, 2...).

Rules:
- DROP promotional landing pages, paywall/pricing skills, vague personal essays without news value, and crypto/drama hype.
- Prefer official engineering blogs, vetted journalism, security news, and corroborated stories.
- NEVER invent facts or URLs. Refer to stories ONLY by their integer id.
- Write crisp, readable news so the student learns what happened WITHOUT having to click every link.
- Return STRICT JSON matching this exact schema:
{
  "tldr": ["3 short takeaway bullets summarizing the day's biggest news"],
  "stories": [
    {
      "id": 0,
      "summary": "2-3 concise sentences explaining the actual news/facts clearly.",
      "why_it_matters": "1 short sentence explaining why a tech student should care.",
      "bs_check": "Optional 1-sentence caveat from HN comments if provided, else empty string."
    }
  ],
  "interview_case": {
    "id": 1,
    "what_happened": "1-2 sentences on the technical problem, outage, or design challenge.",
    "how_solved": "1-2 sentences on the fix or architectural decision.",
    "interview_concept": "Key system-design / CS concept this illustrates."
  }
}
If no candidate fits interview_case, set "interview_case": null.
"""


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    cleaned = _FENCE_RE.sub("", raw_text.strip()).strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def _call_llm_json(
    provider: str,
    cfg: SummarizerConfig,
    system_prompt: str,
    user_payload: str,
    max_tokens: int,
) -> dict[str, Any] | None:
    if provider == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            return None
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{cfg.gemini_model}:generateContent"
        )
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_payload}]}],
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }
        _, data = http_post_json(
            url, payload, headers={"x-goog-api-key": api_key}, timeout=45
        )
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
            return _extract_json_object(text)
        except (KeyError, IndexError, TypeError):
            return None

    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None
    url = f"{cfg.openai_base_url}/chat/completions"
    payload = {
        "model": cfg.openai_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_payload},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    _, data = http_post_json(
        url, payload, headers={"Authorization": f"Bearer {api_key}"}, timeout=45
    )
    try:
        text = str(data["choices"][0]["message"]["content"])
        return _extract_json_object(text)
    except (KeyError, IndexError, TypeError):
        return None


def _build_extractive_tldr(stories: list[DigestItem]) -> list[str]:
    bullets: list[str] = []
    for item in stories[:3]:
        prefix = f"[{item.source}] " if item.source else ""
        if item.corroborated_by:
            bullets.append(f"{prefix}{truncate(item.title, 90)} (also in {', '.join(item.corroborated_by[:2])})")
        else:
            bullets.append(f"{prefix}{truncate(item.title, 100)}")
    return bullets


def run_news_editor(
    candidates: list[DigestItem],
    cfg: SummarizerConfig,
    *,
    max_stories: int = 5,
    mode: str = "weekday",
) -> tuple[list[str], list[DigestItem], InterviewCase | None, str]:
    """Select, rewrite, and synthesize top stories.

    Returns (tldr, selected_stories, interview_case, editor_label).
    """
    if not candidates:
        return [], [], None, ""

    fallback_stories = candidates[:max_stories]
    fallback_tldr = _build_extractive_tldr(fallback_stories)
    fallback_case = pick_fallback_interview_case(candidates)

    provider = active_provider(cfg) if cfg.editor_enabled else None
    if not provider:
        return fallback_tldr, fallback_stories, fallback_case, ""

    compact_input = []
    for idx, item in enumerate(candidates[:18]):
        compact_input.append(
            {
                "id": idx,
                "source": item.source,
                "tier": item.tier,
                "title": item.title,
                "snippet": truncate(item.summary, 300),
                "corroborated_by": item.corroborated_by,
                "hn_top_comment": truncate(item.reality_check, 220),
            }
        )

    prompt = (
        f"Mode: {mode}. Pick the best {max_stories} stories (fewer if weak) from this list.\n"
        f"{json.dumps(compact_input, ensure_ascii=False)}"
    )

    try:
        parsed = _call_llm_json(
            provider, cfg, EDITOR_SYSTEM_PROMPT, prompt, cfg.editor_max_tokens
        )
    except Exception:
        parsed = None

    if not parsed:
        return fallback_tldr, fallback_stories, fallback_case, ""

    # Map AI-selected IDs strictly back to real candidate items (no fabricated URLs).
    edited_stories: list[DigestItem] = []
    seen_ids: set[int] = set()
    for row in parsed.get("stories", []) if isinstance(parsed.get("stories"), list) else []:
        if not isinstance(row, dict):
            continue
        idx = row.get("id")
        if not isinstance(idx, int) or idx < 0 or idx >= len(candidates[:18]) or idx in seen_ids:
            continue
        seen_ids.add(idx)
        base = candidates[idx]
        summary = clean_text(str(row.get("summary") or "")) or base.summary
        why = clean_text(str(row.get("why_it_matters") or ""))
        bs = clean_text(str(row.get("bs_check") or ""))
        edited_stories.append(
            DigestItem(
                source=base.source,
                title=base.title,
                url=base.url,
                summary=truncate(summary, 380),
                meta=base.meta,
                comments_url=base.comments_url,
                tags=base.tags,
                breaking=base.breaking,
                published=base.published,
                tier=base.tier,
                score=base.score,
                corroborated_by=base.corroborated_by,
                why_it_matters=truncate(why, 180),
                reality_check=truncate(bs, 200) if bs else base.reality_check,
                state_bucket=base.state_bucket,
                state_key=base.state_key,
            )
        )
        if len(edited_stories) >= max_stories:
            break

    if not edited_stories:
        edited_stories = fallback_stories

    tldr_raw = parsed.get("tldr")
    tldr = (
        [truncate(clean_text(str(b)), 160) for b in tldr_raw if clean_text(str(b))][:3]
        if isinstance(tldr_raw, list)
        else []
    ) or _build_extractive_tldr(edited_stories)

    interview_case = fallback_case
    raw_case = parsed.get("interview_case")
    if isinstance(raw_case, dict):
        c_idx = raw_case.get("id")
        if isinstance(c_idx, int) and 0 <= c_idx < len(candidates[:18]):
            base = candidates[c_idx]
            what = clean_text(str(raw_case.get("what_happened") or ""))
            how = clean_text(str(raw_case.get("how_solved") or ""))
            concept = clean_text(str(raw_case.get("interview_concept") or ""))
            if what and how and concept:
                interview_case = InterviewCase(
                    title=base.title,
                    url=base.url,
                    source=base.source,
                    what_happened=truncate(what, 240),
                    how_solved=truncate(how, 240),
                    interview_concept=truncate(concept, 140),
                )
    elif raw_case is None and "interview_case" in parsed:
        # Respect explicit null if AI decided nothing fits.
        interview_case = fallback_case if mode == "sunday" else None

    return tldr, edited_stories, interview_case, provider


def maybe_enhance_weekly_recap(recap: WeeklyRecap | None, cfg: SummarizerConfig) -> WeeklyRecap | None:
    """Optionally add 3 concise synthesis bullets to Sunday's weekly recap via LLM."""
    if recap is None or not recap.top_items or not cfg.editor_enabled:
        return recap
    provider = active_provider(cfg)
    if not provider:
        return recap

    payload = json.dumps(
        [{"title": i.title, "source": i.source, "summary": truncate(i.summary, 180)} for i in recap.top_items],
        ensure_ascii=False,
    )
    sys_prompt = (
        "Summarize the week's top tech news for a CS student in strict JSON: "
        '{"headline": "1 short phrase", "bullets": ["3 concise recap bullets"]}.'
    )
    try:
        parsed = _call_llm_json(provider, cfg, sys_prompt, payload, 400)
    except Exception:
        return recap
    if not parsed:
        return recap
    headline = clean_text(str(parsed.get("headline") or ""))
    bullets = parsed.get("bullets")
    if headline:
        recap.headline = truncate(headline, 120)
    if isinstance(bullets, list):
        clean_bullets = [truncate(clean_text(str(b)), 160) for b in bullets if clean_text(str(b))]
        if clean_bullets:
            recap.summary_bullets = clean_bullets[:3]
    return recap
