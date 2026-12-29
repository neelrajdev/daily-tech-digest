"""Shared data models for digest items."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class DigestItem:
    source: str
    title: str
    url: str
    summary: str = ""
    meta: str = ""
    comments_url: str = ""
    tags: list[str] = field(default_factory=list)
    breaking: bool = False
    published: str = ""


@dataclass
class DigestReport:
    title: str
    date_label: str
    timezone_label: str
    hacker_news: list[DigestItem] = field(default_factory=list)
    rss: list[DigestItem] = field(default_factory=list)
    github_trending: list[DigestItem] = field(default_factory=list)
    arxiv: list[DigestItem] = field(default_factory=list)
    releases: list[DigestItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def all_items(self) -> list[DigestItem]:
        return (
            self.hacker_news
            + self.rss
            + self.github_trending
            + self.arxiv
            + self.releases
        )

    @property
    def total_items(self) -> int:
        return len(self.all_items)

    def estimated_minutes(self, wpm: int = 200) -> int:
        words = 0
        for item in self.all_items:
            words += len(item.title.split())
            words += len(item.summary.split())
            words += len(item.meta.split())
        # Add brief per-item scanning overhead so 15 crisp items ~ 3-4 min.
        words += self.total_items * 25
        return max(1, round(words / max(50, wpm)))
