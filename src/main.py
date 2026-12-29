"""CLI entrypoint for the Daily Tech Digest generator."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import DigestConfig, load_config
from .delivery import deliver_all
from .formatter import render_markdown
from .models import DigestReport
from .sources.arxiv import fetch_arxiv_papers
from .sources.github_trending import fetch_github_trending
from .sources.hackernews import fetch_hacker_news
from .sources.releases import fetch_releases
from .sources.rss import fetch_rss_feeds
from .state import SeenState

VALID_ONLY_CHOICES = ("all", "briefing", "hn", "rss", "github", "arxiv", "releases")


def _local_now(tz_name: str) -> tuple[datetime, str]:
    now_utc = datetime.now(timezone.utc)
    try:
        tz = ZoneInfo(tz_name)
        return now_utc.astimezone(tz), tz_name
    except (ZoneInfoNotFoundError, ValueError):
        return now_utc, "UTC"


def _selected_sections(only: str) -> set[str]:
    if only == "all":
        return {"hn", "rss", "github", "arxiv", "releases"}
    if only == "briefing":
        return {"hn", "rss", "github"}
    return {only}


def build_report(
    cfg: DigestConfig,
    state: SeenState,
    *,
    only: str = "all",
    mark_seen: bool = True,
) -> tuple[DigestReport, str]:
    now_local, tz_label = _local_now(cfg.general.timezone)
    now_utc = datetime.now(timezone.utc)
    date_label = now_local.strftime("%a, %b %d, %Y")
    date_slug = now_local.strftime("%Y-%m-%d")

    sections = _selected_sections(only)
    report = DigestReport(
        title=cfg.general.title,
        date_label=date_label,
        timezone_label=tz_label,
    )

    if "hn" in sections:
        items, warns = fetch_hacker_news(cfg.hacker_news, state, now=now_utc, mark_seen=mark_seen)
        report.hacker_news = items
        report.warnings.extend(warns)

    if "rss" in sections:
        items, warns = fetch_rss_feeds(cfg.rss, state, now=now_utc, mark_seen=mark_seen)
        report.rss = items
        report.warnings.extend(warns)

    if "github" in sections:
        items, warns = fetch_github_trending(
            cfg.github_trending, state, now=now_utc, mark_seen=mark_seen
        )
        report.github_trending = items
        report.warnings.extend(warns)

    if "arxiv" in sections:
        items, warns = fetch_arxiv_papers(
            cfg.arxiv, cfg.summarizer, state, now=now_utc, mark_seen=mark_seen
        )
        report.arxiv = items
        report.warnings.extend(warns)

    if "releases" in sections:
        items, warns = fetch_releases(cfg.releases, state, now=now_utc, mark_seen=mark_seen)
        report.releases = items
        report.warnings.extend(warns)

    return report, date_slug


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build and deliver an anti-doomscroll daily tech digest."
    )
    parser.add_argument(
        "--config",
        default="config.toml",
        help="Path to TOML config file (default: config.toml)",
    )
    parser.add_argument(
        "--only",
        choices=VALID_ONLY_CHOICES,
        default="all",
        help="Run only one section or bundle (default: all)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the digest without updating state, writing archive, or sending alerts",
    )
    parser.add_argument(
        "--output",
        default="",
        help="Optional path to write the rendered Markdown digest",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg_path = Path(args.config).resolve()
    root = cfg_path.parent
    cfg = load_config(cfg_path)

    state_file = root / cfg.general.state_path
    state = SeenState.load(state_file)
    pruned = state.prune(cfg.general.state_retention_days)
    if pruned:
        print(f"[info] Pruned {pruned} expired state entries.")

    report, date_slug = build_report(
        cfg,
        state,
        only=args.only,
        mark_seen=not args.dry_run,
    )
    markdown = render_markdown(report, reading_wpm=cfg.general.reading_wpm)

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
        print(f"[info] Wrote Markdown digest to {out_path}")

    if args.dry_run:
        print(markdown)
        print(f"[dry-run] {report.total_items} items · {len(report.warnings)} warning(s)")
        return 0

    state.save(state_file)
    results = deliver_all(markdown, report, cfg, date_slug=date_slug, root=root)
    print(f"[info] Collected {report.total_items} items across selected sources.")
    for channel, status in results.items():
        print(f"[delivery] {channel}: {status}")
    for warn in report.warnings:
        print(f"[warn] {warn}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
