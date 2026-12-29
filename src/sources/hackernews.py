"""Hacker News top-stories source using the official Firebase JSON API."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from urllib.parse import urlparse

from ..config import HackerNewsConfig
from ..http_client import http_get_json
from ..models import DigestItem
from ..state import SeenState
from ..text_utils import clean_text, matches_keywords

HN_TOP_STORIES_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{item_id}.json"
HN_COMMENTS_URL = "https://news.ycombinator.com/item?id={item_id}"


def _extract_domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _fetch_item(item_id: int) -> dict | None:
    try:
        data = http_get_json(HN_ITEM_URL.format(item_id=item_id), timeout=12, retries=1)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def fetch_hacker_news(
    cfg: HackerNewsConfig,
    state: SeenState,
    *,
    now: datetime | None = None,
    mark_seen: bool = True,
) -> tuple[list[DigestItem], list[str]]:
    """Fetch top unseen Hacker News stories matching score and keyword filters."""
    if not cfg.enabled or cfg.max_items <= 0:
        return [], []

    ref = now or datetime.now(timezone.utc)
    warnings: list[str] = []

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
            exclude_keywords=cfg.exclude_keywords,
        ):
            continue

        comments_url = HN_COMMENTS_URL.format(item_id=sid)
        url = str(raw.get("url") or comments_url).strip()
        descendants = int(raw.get("descendants") or 0)
        domain = _extract_domain(url)
        meta_parts = [f"{score} pts", f"{descendants} comments"]
        if domain and domain != "news.ycombinator.com":
            meta_parts.append(domain)

        published = ""
        if isinstance(raw.get("time"), (int, float)):
            published = datetime.fromtimestamp(raw["time"], tz=timezone.utc).isoformat()

        selected.append(
            DigestItem(
                source="Hacker News",
                title=title,
                url=url,
                comments_url=comments_url,
                meta=" · ".join(meta_parts),
                published=published,
            )
        )
        if mark_seen:
            state.add("hacker_news", str(sid), now=ref)
        if len(selected) >= cfg.max_items:
            break

    return selected, warnings
