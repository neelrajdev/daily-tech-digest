"""Typed configuration loader using stdlib tomllib."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import tomllib

VALID_TIERS = {"official", "editorial", "community"}


@dataclass(frozen=True)
class GeneralConfig:
    title: str = "Daily Tech Digest"
    timezone: str = "Asia/Kolkata"
    state_retention_days: int = 45
    state_path: str = "state/seen.json"
    archive_dir: str = "digests"
    save_archive: bool = True
    reading_wpm: int = 200
    official_only: bool = False
    mode: str = "auto"  # "auto" | "weekday" | "sunday" | "weekly"


@dataclass(frozen=True)
class FilteringConfig:
    priority_keywords: list[str] = field(default_factory=list)
    blocked_domains: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    corroboration_threshold: float = 0.45


@dataclass(frozen=True)
class ExtractorConfig:
    enabled: bool = True
    max_fetches_per_run: int = 10
    timeout_seconds: int = 8
    max_bytes: int = 262144


@dataclass(frozen=True)
class HackerNewsConfig:
    enabled: bool = True
    max_items: int = 4
    min_score: int = 150
    scan_limit: int = 45
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    fetch_top_comments: bool = True
    max_comments: int = 2


@dataclass(frozen=True)
class RssFeed:
    name: str
    url: str
    tier: str = "editorial"


@dataclass(frozen=True)
class RssConfig:
    enabled: bool = True
    max_items: int = 8
    max_age_hours: int = 72
    max_per_feed: int = 2
    feeds: list[RssFeed] = field(default_factory=list)


@dataclass(frozen=True)
class GitHubTrendingConfig:
    enabled: bool = True
    max_items: int = 3
    lookback_days: int = 7
    min_stars: int = 150
    languages: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SecurityConfig:
    enabled: bool = True
    max_items: int = 3
    max_age_days: int = 14
    stack_keywords: list[str] = field(default_factory=list)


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
    max_items_per_repo: int = 1
    repos: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ScheduleConfig:
    weekday_top_stories: int = 5
    sunday_top_stories: int = 6
    sunday_deep_read: bool = True
    weekly_recap: bool = True
    weekly_recap_days: int = 7
    weekly_recap_max_items: int = 5


@dataclass(frozen=True)
class SummarizerConfig:
    provider: str = "auto"
    gemini_model: str = "gemini-2.5-flash"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    max_tokens: int = 180
    editor_enabled: bool = True
    editor_max_tokens: int = 2400


@dataclass(frozen=True)
class AudioConfig:
    enabled: bool = True
    voice: str = "en-US-AndrewNeural"
    max_words: int = 300
    rate: str = "+5%"
    filename_prefix: str = "daily-brief"


@dataclass(frozen=True)
class DeliveryConfig:
    job_summary: bool = True
    github_issue: bool = True
    github_issue_labels: list[str] = field(default_factory=lambda: ["daily-digest"])
    close_previous_issue: bool = True
    discord: bool = True
    discord_embeds: bool = True
    discord_audio: bool = True
    telegram: bool = True
    ntfy: bool = True
    ntfy_default_server: str = "https://ntfy.sh"
    ntfy_priority: str = "default"
    ntfy_tags: list[str] = field(default_factory=lambda: ["newspaper", "computer"])


@dataclass(frozen=True)
class DigestConfig:
    general: GeneralConfig = field(default_factory=GeneralConfig)
    filtering: FilteringConfig = field(default_factory=FilteringConfig)
    extractor: ExtractorConfig = field(default_factory=ExtractorConfig)
    hacker_news: HackerNewsConfig = field(default_factory=HackerNewsConfig)
    rss: RssConfig = field(default_factory=RssConfig)
    github_trending: GitHubTrendingConfig = field(default_factory=GitHubTrendingConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    arxiv: ArxivConfig = field(default_factory=ArxivConfig)
    releases: ReleasesConfig = field(default_factory=ReleasesConfig)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    summarizer: SummarizerConfig = field(default_factory=SummarizerConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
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
    flt = raw.get("filtering", {})
    ext = raw.get("extractor", {})
    hn = raw.get("hacker_news", {})
    rss = raw.get("rss", {})
    gh = raw.get("github_trending", {})
    sec = raw.get("security", {})
    ax = raw.get("arxiv", {})
    rel = raw.get("releases", {})
    sched = raw.get("schedule", {})
    sum_cfg = raw.get("summarizer", {})
    aud = raw.get("audio", {})
    deliv = raw.get("delivery", {})

    feeds = []
    for entry in rss.get("feeds", []):
        name = str(entry.get("name", "")).strip()
        url = str(entry.get("url", "")).strip()
        tier = str(entry.get("tier", "editorial")).strip().lower()
        if not name or not url:
            raise ValueError(f"Each [[rss.feeds]] entry needs 'name' and 'url', got {entry!r}")
        if not url.startswith(("https://", "http://")):
            raise ValueError(f"Invalid RSS feed URL for {name!r}: {url!r}")
        if tier not in VALID_TIERS:
            raise ValueError(f"Invalid feed tier for {name!r}: {tier!r} (expected {VALID_TIERS})")
        feeds.append(RssFeed(name=name, url=url, tier=tier))

    repos = _str_list(rel.get("repos"))
    for repo in repos:
        parts = repo.split("/")
        if len(parts) != 2 or not all(parts):
            raise ValueError(f"Release repo must be 'owner/repo', got {repo!r}")

    provider = str(sum_cfg.get("provider", "auto")).strip().lower()
    if provider not in {"auto", "gemini", "openai", "none"}:
        raise ValueError(f"Invalid summarizer.provider: {provider!r}")

    mode = str(g.get("mode", "auto")).strip().lower()
    if mode not in {"auto", "weekday", "sunday", "weekly"}:
        raise ValueError(f"Invalid general.mode: {mode!r}")

    return DigestConfig(
        general=GeneralConfig(
            title=str(g.get("title", "Daily Tech Digest")).strip() or "Daily Tech Digest",
            timezone=str(g.get("timezone", "Asia/Kolkata")).strip() or "UTC",
            state_retention_days=max(1, int(g.get("state_retention_days", 45))),
            state_path=str(g.get("state_path", "state/seen.json")).strip(),
            archive_dir=str(g.get("archive_dir", "digests")).strip(),
            save_archive=bool(g.get("save_archive", True)),
            reading_wpm=max(50, int(g.get("reading_wpm", 200))),
            official_only=bool(g.get("official_only", False)),
            mode=mode,
        ),
        filtering=FilteringConfig(
            priority_keywords=_str_list(flt.get("priority_keywords")),
            blocked_domains=_str_list(flt.get("blocked_domains")),
            exclude_keywords=_str_list(flt.get("exclude_keywords")),
            corroboration_threshold=max(0.2, min(0.95, float(flt.get("corroboration_threshold", 0.45)))),
        ),
        extractor=ExtractorConfig(
            enabled=bool(ext.get("enabled", True)),
            max_fetches_per_run=max(0, int(ext.get("max_fetches_per_run", 10))),
            timeout_seconds=max(2, int(ext.get("timeout_seconds", 8))),
            max_bytes=max(8192, int(ext.get("max_bytes", 262144))),
        ),
        hacker_news=HackerNewsConfig(
            enabled=bool(hn.get("enabled", True)),
            max_items=max(0, int(hn.get("max_items", 4))),
            min_score=max(0, int(hn.get("min_score", 150))),
            scan_limit=max(1, int(hn.get("scan_limit", 45))),
            include_keywords=_str_list(hn.get("include_keywords")),
            exclude_keywords=_str_list(hn.get("exclude_keywords")),
            fetch_top_comments=bool(hn.get("fetch_top_comments", True)),
            max_comments=max(0, min(3, int(hn.get("max_comments", 2)))),
        ),
        rss=RssConfig(
            enabled=bool(rss.get("enabled", True)),
            max_items=max(0, int(rss.get("max_items", 8))),
            max_age_hours=max(1, int(rss.get("max_age_hours", 72))),
            max_per_feed=max(1, int(rss.get("max_per_feed", 2))),
            feeds=feeds,
        ),
        github_trending=GitHubTrendingConfig(
            enabled=bool(gh.get("enabled", True)),
            max_items=max(0, int(gh.get("max_items", 3))),
            lookback_days=max(1, int(gh.get("lookback_days", 7))),
            min_stars=max(0, int(gh.get("min_stars", 150))),
            languages=_str_list(gh.get("languages")),
            topics=_str_list(gh.get("topics")),
        ),
        security=SecurityConfig(
            enabled=bool(sec.get("enabled", True)),
            max_items=max(0, int(sec.get("max_items", 3))),
            max_age_days=max(1, int(sec.get("max_age_days", 14))),
            stack_keywords=_str_list(sec.get("stack_keywords")),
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
            max_items_per_repo=max(1, int(rel.get("max_items_per_repo", 1))),
            repos=repos,
        ),
        schedule=ScheduleConfig(
            weekday_top_stories=max(1, int(sched.get("weekday_top_stories", 5))),
            sunday_top_stories=max(1, int(sched.get("sunday_top_stories", 6))),
            sunday_deep_read=bool(sched.get("sunday_deep_read", True)),
            weekly_recap=bool(sched.get("weekly_recap", True)),
            weekly_recap_days=max(2, int(sched.get("weekly_recap_days", 7))),
            weekly_recap_max_items=max(1, int(sched.get("weekly_recap_max_items", 5))),
        ),
        summarizer=SummarizerConfig(
            provider=provider,
            gemini_model=str(sum_cfg.get("gemini_model", "gemini-2.5-flash")).strip(),
            openai_base_url=str(sum_cfg.get("openai_base_url", "https://api.openai.com/v1")).strip().rstrip("/"),
            openai_model=str(sum_cfg.get("openai_model", "gpt-4o-mini")).strip(),
            max_tokens=max(64, int(sum_cfg.get("max_tokens", 180))),
            editor_enabled=bool(sum_cfg.get("editor_enabled", True)),
            editor_max_tokens=max(512, int(sum_cfg.get("editor_max_tokens", 2400))),
        ),
        audio=AudioConfig(
            enabled=bool(aud.get("enabled", True)),
            voice=str(aud.get("voice", "en-US-AndrewNeural")).strip(),
            max_words=max(80, int(aud.get("max_words", 300))),
            rate=str(aud.get("rate", "+5%")).strip() or "+0%",
            filename_prefix=str(aud.get("filename_prefix", "daily-brief")).strip() or "daily-brief",
        ),
        delivery=DeliveryConfig(
            job_summary=bool(deliv.get("job_summary", True)),
            github_issue=bool(deliv.get("github_issue", True)),
            github_issue_labels=_str_list(deliv.get("github_issue_labels"), ["daily-digest"]),
            close_previous_issue=bool(deliv.get("close_previous_issue", True)),
            discord=bool(deliv.get("discord", True)),
            discord_embeds=bool(deliv.get("discord_embeds", True)),
            discord_audio=bool(deliv.get("discord_audio", True)),
            telegram=bool(deliv.get("telegram", True)),
            ntfy=bool(deliv.get("ntfy", True)),
            ntfy_default_server=str(deliv.get("ntfy_default_server", "https://ntfy.sh")).strip().rstrip("/"),
            ntfy_priority=str(deliv.get("ntfy_priority", "default")).strip(),
            ntfy_tags=_str_list(deliv.get("ntfy_tags"), ["newspaper", "computer"]),
        ),
    )
