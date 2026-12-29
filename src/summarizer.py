"""Optional LLM summarizer (Gemini or OpenAI-compatible) with safe fallback."""

from __future__ import annotations

import os

from .config import SummarizerConfig
from .http_client import http_post_json
from .text_utils import clean_text, truncate

SYSTEM_PROMPT = (
    "You summarize technical research papers for a computer science student. "
    "Reply with exactly 2 ultra-concise bullet points (max 22 words each): "
    "what the paper proposes, and why it matters practically. No preamble."
)


def _call_gemini(api_key: str, cfg: SummarizerConfig, title: str, abstract: str) -> str | None:
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{cfg.gemini_model}:generateContent"
    )
    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [
            {
                "role": "user",
                "parts": [{"text": f"Title: {title}\n\nAbstract: {abstract}"}],
            }
        ],
        "generationConfig": {
            "maxOutputTokens": cfg.max_tokens,
            "temperature": 0.2,
        },
    }
    _, data = http_post_json(
        url,
        payload,
        headers={"x-goog-api-key": api_key},
        timeout=25,
    )
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = " ".join(p.get("text", "") for p in parts).strip()
        return text or None
    except (KeyError, IndexError, TypeError):
        return None


def _call_openai_compat(api_key: str, cfg: SummarizerConfig, title: str, abstract: str) -> str | None:
    url = f"{cfg.openai_base_url}/chat/completions"
    payload = {
        "model": cfg.openai_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Title: {title}\n\nAbstract: {abstract}"},
        ],
        "max_tokens": cfg.max_tokens,
        "temperature": 0.2,
    }
    _, data = http_post_json(
        url,
        payload,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=25,
    )
    try:
        text = str(data["choices"][0]["message"]["content"]).strip()
        return text or None
    except (KeyError, IndexError, TypeError):
        return None


def active_provider(cfg: SummarizerConfig) -> str | None:
    """Return whichever LLM provider is configured and has an API key available."""
    if cfg.provider == "none":
        return None
    has_gemini = bool(os.environ.get("GEMINI_API_KEY", "").strip())
    has_openai = bool(os.environ.get("OPENAI_API_KEY", "").strip())
    if cfg.provider == "gemini":
        return "gemini" if has_gemini else None
    if cfg.provider == "openai":
        return "openai" if has_openai else None
    if has_gemini:
        return "gemini"
    if has_openai:
        return "openai"
    return None


def summarize_abstract(
    title: str,
    abstract: str,
    cfg: SummarizerConfig,
) -> tuple[str, bool]:
    """Summarize a paper abstract if an API key is configured.

    Returns (summary_text, used_llm).
    """
    provider = active_provider(cfg)
    cleaned_abs = clean_text(abstract)
    if not provider or not cleaned_abs:
        return truncate(cleaned_abs, 220), False

    try:
        if provider == "gemini":
            result = _call_gemini(
                os.environ["GEMINI_API_KEY"].strip(), cfg, title, cleaned_abs
            )
        else:
            result = _call_openai_compat(
                os.environ["OPENAI_API_KEY"].strip(), cfg, title, cleaned_abs
            )
        if result:
            # Collapse to clean inline summary lines without breaking Markdown bullets.
            normalized = " ".join(line.strip() for line in result.splitlines() if line.strip())
            return normalized, True
    except Exception:
        pass

    return truncate(cleaned_abs, 220), False
