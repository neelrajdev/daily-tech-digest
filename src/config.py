"""Typed configuration loader using stdlib tomllib."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import tomllib


@dataclass(frozen=True)
class GeneralConfig:
    title: str = "Daily Tech Digest"
    timezone: str = "Asia/Kolkata"
    state_retention_days: int = 45
    state_path: str = "state/seen.json"
    archive_dir: str = "digests"
    save_archive: bool = True
    reading_wpm: int = 200


@dataclass(frozen=True)
class HackerNewsConfig:
    enabled: bool = True
    max_items: int = 5
    min_score: int = 100
    scan_limit: int = 40
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RssFeed:
    name: str
    url: str


@dataclass(frozen=True)
class RssConfig:
    enabled: bool = True
    max_items: int = 5
    max_age_hours: int = 72
    max_per_feed: int = 2
    feeds: list[RssFeed] = field(default_factory=list)


@dataclass(frozen=True)
class GitHubTrendingConfig:
    enabled: bool = True
    max_items: int = 4
    lookback_days: int = 7
    min_stars: int = 50
    languages: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ArxivConfig:
    enabled: bool = True
    max_items: int = 3
    categories: list[str] = field(default_factory=lambda: ["cs.AI", "cs.LG"])
    keywords: list[str] = field(default_factory=list)
    fetch_limit: int = 25
    summarize: bool = True
    summarize_max_items: int = 3


@dataclass(frozen=True)
class ReleasesConfig:
    enabled: bool = True
    max_age_days: int = 7
    include_prereleases: bool = False
    max_items_per_repo: int = 2
    repos: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SummarizerConfig:
    provider: str = "auto"
    gemini_model: str = "gemini-2.5-flash"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    max_tokens: int = 180


@dataclass(frozen=True)
class DeliveryConfig:
    job_summary: bool = True
    github_issue: bool = True
    github_issue_labels: list[str] = field(default_factory=lambda: ["daily-digest"])
    close_previous_issue: bool = True
    discord: bool = True
    telegram: bool = True
    ntfy: bool = True
    ntfy_default_server: str = "https://ntfy.sh"
    ntfy_priority: str = "default"
    ntfy_tags: list[str] = field(default_factory=lambda: ["newspaper", "computer"])


@dataclass(frozen=True)
class DigestConfig:
    general: GeneralConfig = field(default_factory=GeneralConfig)
    hacker_news: HackerNewsConfig = field(default_factory=HackerNewsConfig)
    rss: RssConfig = field(default_factory=RssConfig)
    github_trending: GitHubTrendingConfig = field(default_factory=GitHubTrendingConfig)
    arxiv: ArxivConfig = field(default_factory=ArxivConfig)
    releases: ReleasesConfig = field(default_factory=ReleasesConfig)
    summarizer: SummarizerConfig = field(default_factory=SummarizerConfig)
    delivery: DeliveryConfig = field(default_factory=DeliveryConfig)


def _str_list(value: Any, default: list[str] | None = None) -> list[str]:
    if value is None:
        return list(default or [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"Expected list of strings, got {value!r}")
    return [v.strip() for v in value if v.strip()]


def load_config(path: str | Path) -> DigestConfig:
    """Load and validate configuration from a TOML file."""
    cfg_path = Path(path)
    with cfg_path.open("rb") as f:
        raw = tomllib.load(f)

    g = raw.get("general", {})
    hn = raw.get("hacker_news", {})
    rss = raw.get("rss", {})
    gh = raw.get("github_trending", {})
    ax = raw.get("arxiv", {})
    rel = raw.get("releases", {})
    sum_cfg = raw.get("summarizer", {})
    deliv = raw.get("delivery", {})

    feeds = []
    for entry in rss.get("feeds", []):
        name = str(entry.get("name", "")).strip()
        url = str(entry.get("url", "")).strip()
        if not name or not url:
            raise ValueError(f"Each [[rss.feeds]] entry needs 'name' and 'url', got {entry!r}")
        if not url.startswith(("https://", "http://")):
            raise ValueError(f"Invalid RSS feed URL for {name!r}: {url!r}")
        feeds.append(RssFeed(name=name, url=url))

    repos = _str_list(rel.get("repos"))
    for repo in repos:
        parts = repo.split("/")
        if len(parts) != 2 or not all(parts):
            raise ValueError(f"Release repo must be 'owner/repo', got {repo!r}")

    provider = str(sum_cfg.get("provider", "auto")).strip().lower()
    if provider not in {"auto", "gemini", "openai", "none"}:
        raise ValueError(f"Invalid summarizer.provider: {provider!r}")

    return DigestConfig(
        general=GeneralConfig(
            title=str(g.get("title", "Daily Tech Digest")).strip() or "Daily Tech Digest",
            timezone=str(g.get("timezone", "Asia/Kolkata")).strip() or "UTC",
            state_retention_days=max(1, int(g.get("state_retention_days", 45))),
            state_path=str(g.get("state_path", "state/seen.json")).strip(),
            archive_dir=str(g.get("archive_dir", "digests")).strip(),
            save_archive=bool(g.get("save_archive", True)),
            reading_wpm=max(50, int(g.get("reading_wpm", 200))),
        ),
        hacker_news=HackerNewsConfig(
            enabled=bool(hn.get("enabled", True)),
            max_items=max(0, int(hn.get("max_items", 5))),
            min_score=max(0, int(hn.get("min_score", 100))),
            scan_limit=max(1, int(hn.get("scan_limit", 40))),
            include_keywords=_str_list(hn.get("include_keywords")),
            exclude_keywords=_str_list(hn.get("exclude_keywords")),
        ),
        rss=RssConfig(
            enabled=bool(rss.get("enabled", True)),
            max_items=max(0, int(rss.get("max_items", 5))),
            max_age_hours=max(1, int(rss.get("max_age_hours", 72))),
            max_per_feed=max(1, int(rss.get("max_per_feed", 2))),
            feeds=feeds,
        ),
        github_trending=GitHubTrendingConfig(
            enabled=bool(gh.get("enabled", True)),
            max_items=max(0, int(gh.get("max_items", 4))),
            lookback_days=max(1, int(gh.get("lookback_days", 7))),
            min_stars=max(0, int(gh.get("min_stars", 50))),
            languages=_str_list(gh.get("languages")),
            topics=_str_list(gh.get("topics")),
        ),
        arxiv=ArxivConfig(
            enabled=bool(ax.get("enabled", True)),
            max_items=max(0, int(ax.get("max_items", 3))),
            categories=_str_list(ax.get("categories"), ["cs.AI", "cs.LG"]),
            keywords=_str_list(ax.get("keywords")),
            fetch_limit=max(1, min(100, int(ax.get("fetch_limit", 25)))),
            summarize=bool(ax.get("summarize", True)),
            summarize_max_items=max(0, int(ax.get("summarize_max_items", 3))),
        ),
        releases=ReleasesConfig(
            enabled=bool(rel.get("enabled", True)),
            max_age_days=max(1, int(rel.get("max_age_days", 7))),
            include_prereleases=bool(rel.get("include_prereleases", False)),
            max_items_per_repo=max(1, int(rel.get("max_items_per_repo", 2))),
            repos=repos,
        ),
        summarizer=SummarizerConfig(
            provider=provider,
            gemini_model=str(sum_cfg.get("gemini_model", "gemini-2.5-flash")).strip(),
            openai_base_url=str(sum_cfg.get("openai_base_url", "https://api.openai.com/v1")).strip().rstrip("/"),
            openai_model=str(sum_cfg.get("openai_model", "gpt-4o-mini")).strip(),
            max_tokens=max(64, int(sum_cfg.get("max_tokens", 180))),
        ),
        delivery=DeliveryConfig(
            job_summary=bool(deliv.get("job_summary", True)),
            github_issue=bool(deliv.get("github_issue", True)),
            github_issue_labels=_str_list(deliv.get("github_issue_labels"), ["daily-digest"]),
            close_previous_issue=bool(deliv.get("close_previous_issue", True)),
            discord=bool(deliv.get("discord", True)),
            telegram=bool(deliv.get("telegram", True)),
            ntfy=bool(deliv.get("ntfy", True)),
            ntfy_default_server=str(deliv.get("ntfy_default_server", "https://ntfy.sh")).strip().rstrip("/"),
            ntfy_priority=str(deliv.get("ntfy_priority", "default")).strip(),
            ntfy_tags=_str_list(deliv.get("ntfy_tags"), ["newspaper", "computer"]),
        ),
    )
