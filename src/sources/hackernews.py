"""Hacker News top-stories source with top-comment reality check."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from ..config import HackerNewsConfig
from ..http_client import http_get_json
from ..models import DigestItem
from ..state import SeenState
from ..text_utils import clean_text, extract_domain, is_blocked_domain, matches_keywords, truncate

HN_TOP_STORIES_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{item_id}.json"
HN_COMMENTS_URL = "https://news.ycombinator.com/item?id={item_id}"


def _fetch_item(item_id: int) -> dict | None:
    try:
        data = http_get_json(HN_ITEM_URL.format(item_id=item_id), timeout=10, retries=1)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _fetch_reality_check(kids: list, max_comments: int) -> str:
    """Fetch top 1-2 root HN comments to surface quick caveats or takeaways."""
    if not kids or max_comments <= 0:
        return ""
    snippets: list[str] = []
    for kid in kids[: max_comments + 2]:
        if not isinstance(kid, int):
            continue
        comment = _fetch_item(kid)
        if not comment or comment.get("deleted") or comment.get("dead"):
            continue
        text = clean_text(str(comment.get("text") or ""))
        if len(text) < 45:
            continue
        snippets.append(truncate(text, 190))
        if len(snippets) >= max_comments:
            break
    if not snippets:
        return ""
    return snippets[0] if len(snippets) == 1 else f"{snippets[0]} | Also: {truncate(snippets[1], 110)}"


def fetch_hacker_news(
    cfg: HackerNewsConfig,
    state: SeenState,
    *,
    now: datetime | None = None,
    mark_seen: bool = True,
    blocked_domains: list[str] | None = None,
    extra_exclude_keywords: list[str] | None = None,
) -> tuple[list[DigestItem], list[str]]:
    """Fetch top unseen Hacker News stories with score filtering and BS-check comments."""
    if not cfg.enabled or cfg.max_items <= 0:
        return [], []

    ref = now or datetime.now(timezone.utc)
    warnings: list[str] = []
    combined_excludes = list(cfg.exclude_keywords) + list(extra_exclude_keywords or [])

    try:
        story_ids = http_get_json(HN_TOP_STORIES_URL, timeout=15)
    except Exception as exc:
        return [], [f"Hacker News fetch failed: {exc}"]

    if not isinstance(story_ids, list):
        return [], ["Hacker News returned unexpected payload."]

    candidates = [
        int(sid)
        for sid in story_ids[: cfg.scan_limit]
        if isinstance(sid, int) and not state.has("hacker_news", str(sid))
    ]
    if not candidates:
        return [], warnings

    fetched: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        future_map = {pool.submit(_fetch_item, sid): sid for sid in candidates}
        for future in as_completed(future_map):
            sid = future_map[future]
            item = future.result()
            if item:
                fetched[sid] = item

    selected: list[DigestItem] = []
    for sid in candidates:
        raw = fetched.get(sid)
        if not raw:
            continue
        if raw.get("type") != "story" or raw.get("dead") or raw.get("deleted"):
            continue
        score = int(raw.get("score") or 0)
        if score < cfg.min_score:
            continue
        title = clean_text(raw.get("title"))
        if not title:
            continue
        if not matches_keywords(
            title,
            include_keywords=cfg.include_keywords,
            exclude_keywords=combined_excludes,
        ):
            continue

        comments_url = HN_COMMENTS_URL.format(item_id=sid)
        url = str(raw.get("url") or comments_url).strip()
        if is_blocked_domain(url, blocked_domains or []):
            continue

        descendants = int(raw.get("descendants") or 0)
        domain = extract_domain(url)
        meta_parts = [f"{score} pts", f"{descendants} comments"]
        if domain and domain != "news.ycombinator.com":
            meta_parts.append(domain)

        published = ""
        if isinstance(raw.get("time"), (int, float)):
            published = datetime.fromtimestamp(raw["time"], tz=timezone.utc).isoformat()

        reality_check = ""
        if cfg.fetch_top_comments and isinstance(raw.get("kids"), list):
            reality_check = _fetch_reality_check(raw["kids"], cfg.max_comments)

        summary = ""
        if raw.get("text"):
            summary = truncate(clean_text(str(raw["text"])), 240)

        selected.append(
            DigestItem(
                source="Hacker News",
                title=title,
                url=url,
                summary=summary,
                comments_url=comments_url,
                meta=" · ".join(meta_parts),
                published=published,
                tier="community",
                score=min(3.0, score / 250.0),
                reality_check=reality_check,
                state_bucket="hacker_news",
                state_key=str(sid),
            )
        )
        if mark_seen:
            state.add("hacker_news", str(sid), now=ref)
        if len(selected) >= cfg.max_items:
            break

    return selected, warnings
