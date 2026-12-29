"""Tool changelog tracker using the GitHub Releases API with clean prose notes."""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone

from ..config import ReleasesConfig
from ..http_client import http_get_json
from ..models import DigestItem
from ..state import SeenState
from ..text_utils import clean_markdown_prose, parse_datetime, truncate

GITHUB_RELEASES_URL = "https://api.github.com/repos/{repo}/releases?per_page=5"
_BREAKING_RE = re.compile(
    r"(\bbreaking(\s+change[s]?)?\b|\bbackwards?[- ]incompatible\b|"
    r"\bincompatible\s+change[s]?\b|\bmigration\s+(guide|required|notes)\b|"
    r"\bdeprecat(ion|ed)\s+notice\b|\bBREAKING:)",
    re.IGNORECASE,
)


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def has_breaking_change(title: str, body: str) -> bool:
    return bool(_BREAKING_RE.search(f"{title}\n{body}"))


def fetch_releases(
    cfg: ReleasesConfig,
    state: SeenState,
    *,
    now: datetime | None = None,
    mark_seen: bool = True,
) -> tuple[list[DigestItem], list[str]]:
    """Fetch unseen recent GitHub releases for the watched tool stack."""
    if not cfg.enabled or not cfg.repos:
        return [], []

    ref = now or datetime.now(timezone.utc)
    cutoff = ref - timedelta(days=cfg.max_age_days)
    headers = _github_headers()
    warnings: list[str] = []
    selected: list[DigestItem] = []

    for repo in cfg.repos:
        try:
            releases = http_get_json(
                GITHUB_RELEASES_URL.format(repo=repo),
                headers=headers,
                timeout=15,
                retries=1,
            )
        except Exception as exc:
            warnings.append(f"Releases fetch for '{repo}' failed: {exc}")
            continue

        if not isinstance(releases, list):
            continue

        emitted = 0
        for rel in releases:
            if not isinstance(rel, dict) or rel.get("draft"):
                continue
            if rel.get("prerelease") and not cfg.include_prereleases:
                continue
            tag = str(rel.get("tag_name") or "").strip()
            if not tag:
                continue
            state_key = f"{repo}@{tag}"
            if state.has("releases", state_key):
                continue
            pub_dt = parse_datetime(str(rel.get("published_at") or rel.get("created_at") or ""))
            if pub_dt is not None and pub_dt < cutoff:
                continue

            name = str(rel.get("name") or tag).strip()
            body = str(rel.get("body") or "")
            breaking = has_breaking_change(name, body)
            title = f"{repo} {tag}"
            if name and tag not in name:
                title = f"{repo} {tag} — {name}"

            meta_parts = [pub_dt.strftime("%Y-%m-%d") if pub_dt else "recent"]
            if rel.get("prerelease"):
                meta_parts.append("pre-release")
            if breaking:
                meta_parts.append("⚠ breaking changes")

            clean_summary = truncate(clean_markdown_prose(body), 220) if body else ""

            selected.append(
                DigestItem(
                    source="Releases",
                    title=title,
                    url=str(rel.get("html_url") or f"https://github.com/{repo}/releases"),
                    summary=clean_summary,
                    meta=" · ".join(meta_parts),
                    breaking=breaking,
                    published=pub_dt.isoformat() if pub_dt else "",
                    tier="official",
                    state_bucket="releases",
                    state_key=state_key,
                )
            )
            if mark_seen:
                state.add("releases", state_key, now=ref)
            emitted += 1
            if emitted >= cfg.max_items_per_repo:
                break

    selected.sort(key=lambda i: (i.breaking, i.published), reverse=True)
    return selected, warnings
