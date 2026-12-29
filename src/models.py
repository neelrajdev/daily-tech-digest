"""Shared data models for digest items, editorial synthesis, and reports."""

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
    # v2 reliability & news-editor fields
    tier: str = "community"  # "official" | "editorial" | "community"
    score: float = 0.0
    corroborated_by: list[str] = field(default_factory=list)
    why_it_matters: str = ""
    reality_check: str = ""
    state_bucket: str = ""
    state_key: str = ""


@dataclass
class InterviewCase:
    title: str
    url: str
    source: str
    what_happened: str
    how_solved: str
    interview_concept: str


@dataclass
class WeeklyRecap:
    days_covered: int
    headline: str
    top_items: list[DigestItem] = field(default_factory=list)
    summary_bullets: list[str] = field(default_factory=list)


@dataclass
class DigestReport:
    title: str
    date_label: str
    timezone_label: str
    mode: str = "weekday"  # "weekday" | "sunday" | "weekly"
    editor_used: str = ""
    tldr: list[str] = field(default_factory=list)
    top_stories: list[DigestItem] = field(default_factory=list)
    interview_case: InterviewCase | None = None
    weekly_recap: WeeklyRecap | None = None
    hacker_news: list[DigestItem] = field(default_factory=list)
    rss: list[DigestItem] = field(default_factory=list)
    github_trending: list[DigestItem] = field(default_factory=list)
    security: list[DigestItem] = field(default_factory=list)
    arxiv: list[DigestItem] = field(default_factory=list)
    releases: list[DigestItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def primary_stories(self) -> list[DigestItem]:
        """Return curated top_stories if present, else combined news/blogs/HN."""
        if self.top_stories:
            return self.top_stories
        return self.rss + self.hacker_news

    @property
    def all_items(self) -> list[DigestItem]:
        if self.top_stories:
            seen_urls: set[str] = set()
            merged: list[DigestItem] = []
            for item in (
                self.top_stories
                + self.security
                + self.github_trending
                + self.arxiv
                + self.releases
            ):
                if item.url not in seen_urls:
                    seen_urls.add(item.url)
                    merged.append(item)
            return merged
        return (
            self.hacker_news
            + self.rss
            + self.github_trending
            + self.security
            + self.arxiv
            + self.releases
        )

    @property
    def total_items(self) -> int:
        return len(self.all_items)

    def estimated_minutes(self, wpm: int = 200) -> int:
        words = sum(len(b.split()) for b in self.tldr)
        for item in self.all_items:
            words += len(item.title.split())
            words += len(item.summary.split())
            words += len(item.why_it_matters.split())
            words += len(item.reality_check.split())
        if self.interview_case:
            words += len(self.interview_case.what_happened.split())
            words += len(self.interview_case.how_solved.split())
            words += len(self.interview_case.interview_concept.split())
        if self.weekly_recap:
            words += sum(len(b.split()) for b in self.weekly_recap.summary_bullets)
        words += self.total_items * 15
        return max(1, round(words / max(50, wpm)))
