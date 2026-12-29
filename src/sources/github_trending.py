"""Rising GitHub repositories source via the official GitHub Search API."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from ..config import GitHubTrendingConfig
from ..http_client import http_get_json
from ..models import DigestItem
from ..state import SeenState
from ..text_utils import truncate

GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _build_queries(cfg: GitHubTrendingConfig, since_date: str) -> list[str]:
    base_parts = [f"created:>={since_date}", f"stars:>={cfg.min_stars}"]
    topic_parts = [f"topic:{t}" for t in cfg.topics]
    if not cfg.languages:
        return [" ".join(base_parts + topic_parts)]
    queries: list[str] = []
    for lang in cfg.languages:
        lang_term = f'language:"{lang}"' if " " in lang else f"language:{lang}"
        queries.append(" ".join(base_parts + [lang_term] + topic_parts))
    return queries


def fetch_github_trending(
    cfg: GitHubTrendingConfig,
    state: SeenState,
    *,
    now: datetime | None = None,
    mark_seen: bool = True,
) -> tuple[list[DigestItem], list[str]]:
    """Fetch fast-rising recent repositories using GitHub's official Search API."""
    if not cfg.enabled or cfg.max_items <= 0:
        return [], []

    ref = now or datetime.now(timezone.utc)
    since_date = (ref - timedelta(days=cfg.lookback_days)).strftime("%Y-%m-%d")
    headers = _github_headers()
    warnings: list[str] = []
    repos_by_name: dict[str, dict] = {}

    for query in _build_queries(cfg, since_date):
        params = urlencode(
            {
                "q": query,
                "sort": "stars",
                "order": "desc",
                "per_page": max(5, cfg.max_items * 2),
            }
        )
        try:
            data = http_get_json(f"{GITHUB_SEARCH_URL}?{params}", headers=headers, timeout=20)
        except Exception as exc:
            warnings.append(f"GitHub Trending query '{query}' failed: {exc}")
            continue

        for repo in data.get("items", []):
            full_name = str(repo.get("full_name") or "").strip()
            if not full_name or state.has("github_trending", full_name):
                continue
            repos_by_name[full_name] = repo

    ranked = sorted(
        repos_by_name.values(),
        key=lambda r: int(r.get("stargazers_count") or 0),
        reverse=True,
    )

    selected: list[DigestItem] = []
    for repo in ranked[: cfg.max_items]:
        full_name = str(repo["full_name"])
        stars = int(repo.get("stargazers_count") or 0)
        lang = str(repo.get("language") or "Multi").strip()
        desc = truncate(str(repo.get("description") or "No description provided."), 160)
        selected.append(
            DigestItem(
                source="GitHub Rising",
                title=full_name,
                url=str(repo.get("html_url") or f"https://github.com/{full_name}"),
                summary=desc,
                meta=f"★ {stars:,} · {lang}",
                published=str(repo.get("created_at") or ""),
                tier="community",
                state_bucket="github_trending",
                state_key=full_name,
            )
        )
        if mark_seen:
            state.add("github_trending", full_name, now=ref)

    return selected, warnings
