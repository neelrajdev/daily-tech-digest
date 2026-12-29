"""CLI entrypoint for the Daily Tech Digest v2 generator."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .audio import generate_audio_brief
from .config import DigestConfig, load_config
from .delivery import deliver_all
from .editor import maybe_enhance_weekly_recap, run_news_editor
from .extractor import enrich_missing_summaries
from .formatter import render_markdown
from .models import DigestReport
from .ranking import score_and_rank
from .recap import build_weekly_recap
from .sources.arxiv import fetch_arxiv_papers
from .sources.github_trending import fetch_github_trending
from .sources.hackernews import fetch_hacker_news
from .sources.releases import fetch_releases
from .sources.rss import fetch_rss_feeds
from .sources.security import fetch_security_alerts
from .state import SeenState

VALID_ONLY_CHOICES = ("all", "briefing", "hn", "rss", "github", "security", "arxiv", "releases")
VALID_MODE_CHOICES = ("auto", "weekday", "sunday", "weekly")


def _local_now(tz_name: str) -> tuple[datetime, str]:
    now_utc = datetime.now(timezone.utc)
    try:
        tz = ZoneInfo(tz_name)
        return now_utc.astimezone(tz), tz_name
    except (ZoneInfoNotFoundError, ValueError):
        return now_utc, "UTC"


def _selected_sections(only: str) -> set[str]:
    if only == "all":
        return {"hn", "rss", "github", "security", "arxiv", "releases"}
    if only == "briefing":
        return {"hn", "rss", "github", "security"}
    return {only}


def _resolve_mode(requested: str, cfg_mode: str, now_local: datetime) -> str:
    choice = requested if requested != "auto" else cfg_mode
    if choice == "auto":
        return "sunday" if now_local.weekday() == 6 else "weekday"
    return choice


def build_report(
    cfg: DigestConfig,
    state: SeenState,
    *,
    root: Path,
    only: str = "all",
    mode: str = "auto",
    mark_seen: bool = True,
) -> tuple[DigestReport, str]:
    now_local, tz_label = _local_now(cfg.general.timezone)
    now_utc = datetime.now(timezone.utc)
    date_label = now_local.strftime("%a, %b %d, %Y")
    date_slug = now_local.strftime("%Y-%m-%d")
    resolved_mode = _resolve_mode(mode, cfg.general.mode, now_local)

    sections = _selected_sections(only)
    report = DigestReport(
        title=cfg.general.title,
        date_label=date_label,
        timezone_label=tz_label,
        mode=resolved_mode,
    )

    if "hn" in sections and not cfg.general.official_only:
        items, warns = fetch_hacker_news(
            cfg.hacker_news,
            state,
            now=now_utc,
            mark_seen=mark_seen,
            blocked_domains=cfg.filtering.blocked_domains,
            extra_exclude_keywords=cfg.filtering.exclude_keywords,
        )
        report.hacker_news = items
        report.warnings.extend(warns)

    if "rss" in sections:
        items, warns = fetch_rss_feeds(
            cfg.rss,
            state,
            now=now_utc,
            mark_seen=mark_seen,
            official_only=cfg.general.official_only,
            blocked_domains=cfg.filtering.blocked_domains,
            exclude_keywords=cfg.filtering.exclude_keywords,
        )
        report.rss = items
        report.warnings.extend(warns)

    if "github" in sections and not cfg.general.official_only:
        items, warns = fetch_github_trending(
            cfg.github_trending, state, now=now_utc, mark_seen=mark_seen
        )
        report.github_trending = items
        report.warnings.extend(warns)

    if "security" in sections:
        items, warns = fetch_security_alerts(
            cfg.security, state, now=now_utc, mark_seen=mark_seen
        )
        report.security = items
        report.warnings.extend(warns)

    if "arxiv" in sections and (resolved_mode == "sunday" or only == "arxiv" or only == "all"):
        if not cfg.general.official_only:
            items, warns = fetch_arxiv_papers(
                cfg.arxiv, cfg.summarizer, state, now=now_utc, mark_seen=mark_seen
            )
            report.arxiv = items
            report.warnings.extend(warns)

    if "releases" in sections:
        items, warns = fetch_releases(cfg.releases, state, now=now_utc, mark_seen=mark_seen)
        report.releases = items
        report.warnings.extend(warns)

    # Enrich empty/junk summaries with real og:description / lead paragraphs.
    enrich_missing_summaries(report.rss + report.hacker_news, cfg.extractor)

    # Rank, detect cross-source corroboration, and run AI News Editor pass on story candidates.
    story_candidates = report.rss + report.hacker_news
    if story_candidates and only in {"all", "briefing"}:
        ranked = score_and_rank(story_candidates, cfg.filtering)
        story_cap = (
            cfg.schedule.sunday_top_stories
            if resolved_mode == "sunday"
            else cfg.schedule.weekday_top_stories
        )
        tldr, top_stories, interview_case, editor_used = run_news_editor(
            ranked, cfg.summarizer, max_stories=story_cap, mode=resolved_mode
        )
        report.tldr = tldr
        report.top_stories = top_stories
        report.interview_case = interview_case
        report.editor_used = editor_used
    elif story_candidates:
        ranked = score_and_rank(story_candidates, cfg.filtering)
        report.tldr = [i.title for i in ranked[:3]]

    # Sunday Deep Read / Weekly Recap from archived digests/*.md files.
    if (
        resolved_mode in {"sunday", "weekly"}
        and cfg.schedule.weekly_recap
        and only == "all"
    ):
        recap = build_weekly_recap(
            root / cfg.general.archive_dir,
            today_slug=date_slug,
            days=cfg.schedule.weekly_recap_days,
            max_items=cfg.schedule.weekly_recap_max_items,
        )
        report.weekly_recap = maybe_enhance_weekly_recap(recap, cfg.summarizer)

    return report, date_slug


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build and deliver an authoritative, readable daily tech digest."
    )
    parser.add_argument("--config", default="config.toml", help="Path to TOML config file")
    parser.add_argument("--only", choices=VALID_ONLY_CHOICES, default="all", help="Section bundle")
    parser.add_argument("--mode", choices=VALID_MODE_CHOICES, default="auto", help="Brief mode")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview without updating state, writing archive, or sending alerts",
    )
    parser.add_argument("--output", default="", help="Optional path to write rendered Markdown")
    parser.add_argument("--audio-out", default="", help="Optional path for generated MP3 audio brief")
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
        root=root,
        only=args.only,
        mode=args.mode,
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
        print(
            f"[dry-run] mode={report.mode} · {report.total_items} items · "
            f"editor={report.editor_used or 'none'} · {len(report.warnings)} warning(s)"
        )
        return 0

    audio_path: Path | None = None
    if cfg.audio.enabled and report.total_items > 0:
        target_mp3 = (
            Path(args.audio_out)
            if args.audio_out
            else root / ".cache" / f"{cfg.audio.filename_prefix}-{date_slug}.mp3"
        )
        try:
            audio_path = generate_audio_brief(report, cfg.audio, target_mp3)
            if audio_path:
                print(f"[info] Generated audio brief: {audio_path}")
            else:
                print("[info] Audio brief skipped (edge-tts not installed or disabled).")
        except Exception as exc:
            print(f"[warn] Audio brief generation failed: {exc}", file=sys.stderr)

    state.save(state_file)
    results = deliver_all(
        markdown, report, cfg, date_slug=date_slug, root=root, audio_path=audio_path
    )
    print(f"[info] Mode={report.mode} · Collected {report.total_items} items · editor={report.editor_used or 'none'}")
    for channel, status in results.items():
        print(f"[delivery] {channel}: {status}")
    for warn in report.warnings:
        print(f"[warn] {warn}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
