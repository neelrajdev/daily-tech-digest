"""Cross-source corroboration clustering, relevance scoring, and fallback interview case."""

from __future__ import annotations

from .config import FilteringConfig
from .models import DigestItem, InterviewCase
from .text_utils import is_junk_summary, tokenize_headline

TIER_WEIGHT = {
    "official": 4.0,
    "editorial": 3.0,
    "community": 1.5,
}

_ARCH_HINTS = (
    "postmortem",
    "outage",
    "incident",
    "architecture",
    "re-architect",
    "dns",
    "database",
    "distributed",
    "scaling",
    "scale",
    "compiler",
    "kernel",
    "latency",
    "performance",
    "debug",
    "how we",
    "migration",
    "design",
)


def detect_corroboration(items: list[DigestItem], threshold: float = 0.45) -> None:
    """Cluster headlines across independent sources and populate item.corroborated_by."""
    tokens = [tokenize_headline(item.title) for item in items]
    for i, item in enumerate(items):
        if not tokens[i]:
            continue
        partners: list[str] = []
        for j, other in enumerate(items):
            if i == j or other.source == item.source or not tokens[j]:
                continue
            shared = tokens[i] & tokens[j]
            if len(shared) < 2:
                continue
            union = tokens[i] | tokens[j]
            if (len(shared) / len(union)) >= threshold:
                if other.source not in partners:
                    partners.append(other.source)
        item.corroborated_by = partners


def score_and_rank(items: list[DigestItem], cfg: FilteringConfig) -> list[DigestItem]:
    """Score items by source tier, corroboration, student relevance, and summary quality."""
    detect_corroboration(items, threshold=cfg.corroboration_threshold)
    kws = [k.lower() for k in cfg.priority_keywords if k]

    for item in items:
        base = item.score  # preserves HN upvote bonus when present
        tier_bonus = TIER_WEIGHT.get(item.tier, 1.0)
        corrob_bonus = 3.0 * len(item.corroborated_by)
        haystack = f"{item.title} {item.summary}".lower()
        hits = sum(1 for kw in kws if kw in haystack)
        kw_bonus = min(3.2, hits * 0.8)
        summary_bonus = 0.8 if not is_junk_summary(item.summary) else -1.0
        item.score = round(base + tier_bonus + corrob_bonus + kw_bonus + summary_bonus, 2)

    return sorted(items, key=lambda it: (it.score, it.published), reverse=True)


def pick_fallback_interview_case(items: list[DigestItem]) -> InterviewCase | None:
    """Pick the best engineering deep-dive story as a system-design mini-case without AI."""
    best: tuple[int, DigestItem] | None = None
    for item in items:
        if item.tier not in {"official", "editorial"}:
            continue
        haystack = f"{item.title} {item.summary}".lower()
        score = sum(1 for kw in _ARCH_HINTS if kw in haystack)
        if item.tier == "official":
            score += 1
        if item.summary and score > 0:
            if best is None or score > best[0]:
                best = (score, item)
    if best is None:
        return None
    item = best[1]
    return InterviewCase(
        title=item.title,
        url=item.url,
        source=item.source,
        what_happened=item.summary or "Read the full engineering breakdown linked above.",
        how_solved="See the full write-up for architecture diagrams, trade-offs, and implementation details.",
        interview_concept=_guess_concept(f"{item.title} {item.summary}".lower()),
    )


def _guess_concept(text: str) -> str:
    if "dns" in text:
        return "DNS resolution, caching, TTL trade-offs, and fault isolation"
    if "database" in text or "postgres" in text or "sqlite" in text:
        return "Storage engines, indexing, replication lag, and consistency"
    if "outage" in text or "incident" in text or "postmortem" in text:
        return "Graceful degradation, circuit breakers, blast-radius isolation"
    if "distributed" in text or "kubernetes" in text:
        return "Consensus, retries/backoff, observability, and horizontal scaling"
    if "compiler" in text or "kernel" in text or "linux" in text:
        return "Low-level performance, memory layout, and OS/runtime trade-offs"
    return "Production trade-offs, reliability, and root-cause debugging"
