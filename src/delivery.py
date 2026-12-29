"""Delivery backends: Job Summary, archive, GitHub Issues, Discord (embeds + MP3), Telegram, ntfy."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote

from .config import DigestConfig
from .formatter import (
    render_discord_chunks,
    render_discord_embed_batches,
    render_ntfy_body,
    render_telegram_chunks,
)
from .http_client import http_get_json, http_post_bytes, http_post_json, http_post_multipart
from .models import DigestReport


def write_archive(markdown: str, cfg: DigestConfig, date_slug: str, root: Path) -> Path:
    archive_path = root / cfg.general.archive_dir / f"{date_slug}.md"
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    archive_path.write_text(markdown, encoding="utf-8")
    return archive_path


def write_job_summary(markdown: str) -> bool:
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_file:
        return False
    with open(summary_file, "a", encoding="utf-8") as f:
        f.write(markdown + "\n")
    return True


def _close_previous_issues(repo: str, label: str, headers: dict[str, str]) -> None:
    encoded_label = quote(label, safe="")
    url = (
        f"https://api.github.com/repos/{repo}/issues"
        f"?state=open&labels={encoded_label}&per_page=10"
    )
    issues = http_get_json(url, headers=headers, timeout=15)
    if not isinstance(issues, list):
        return
    for issue in issues:
        if not isinstance(issue, dict) or "pull_request" in issue:
            continue
        number = issue.get("number")
        if not isinstance(number, int):
            continue
        patch_url = f"https://api.github.com/repos/{repo}/issues/{number}"
        http_post_json(patch_url, {"state": "closed"}, headers=headers, method="PATCH")


def send_github_issue(markdown: str, report: DigestReport, cfg: DigestConfig) -> str | None:
    """Create a daily GitHub Issue using built-in GITHUB_TOKEN and return its URL."""
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        return None

    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    labels = cfg.delivery.github_issue_labels
    if cfg.delivery.close_previous_issue and labels:
        try:
            _close_previous_issues(repo, labels[0], headers)
        except Exception as exc:
            print(f"[warn] Could not close previous digest issue: {exc}")

    issue_title = f"{report.title} — {report.date_label} ({report.total_items} items)"
    _, data = http_post_json(
        f"https://api.github.com/repos/{repo}/issues",
        {"title": issue_title, "body": markdown, "labels": labels},
        headers=headers,
        timeout=20,
    )
    if isinstance(data, dict) and data.get("html_url"):
        return str(data["html_url"])
    return None


def send_discord(
    report: DigestReport,
    cfg: DigestConfig,
    *,
    audio_path: Path | None = None,
) -> bool:
    """Send rich Discord embeds (plus optional MP3 audio brief) to the single webhook."""
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook_url:
        return False

    if cfg.delivery.discord_embeds:
        batches = render_discord_embed_batches(report, reading_wpm=cfg.general.reading_wpm)
        for embeds in batches:
            http_post_json(
                webhook_url,
                {
                    "embeds": embeds,
                    "allowed_mentions": {"parse": []},
                },
                timeout=20,
            )
    else:
        chunks = render_discord_chunks(report, reading_wpm=cfg.general.reading_wpm)
        for chunk in chunks:
            http_post_json(
                webhook_url,
                {
                    "content": chunk,
                    "allowed_mentions": {"parse": []},
                },
                timeout=20,
            )

    if cfg.delivery.discord_audio and audio_path is not None and audio_path.exists():
        audio_bytes = audio_path.read_bytes()
        payload = {
            "content": f"🎧 **2-Min Audio Brief** — {report.title} ({report.date_label})",
            "allowed_mentions": {"parse": []},
        }
        http_post_multipart(
            webhook_url,
            fields={"payload_json": json.dumps(payload)},
            files={"files[0]": (audio_path.name, audio_bytes, "audio/mpeg")},
            timeout=40,
        )
    return True


def send_telegram(report: DigestReport, cfg: DigestConfig) -> bool:
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not bot_token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    chunks = render_telegram_chunks(report, reading_wpm=cfg.general.reading_wpm)
    for chunk in chunks:
        http_post_json(
            url,
            {
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=20,
        )
    return True


def send_ntfy(report: DigestReport, cfg: DigestConfig, *, issue_url: str = "") -> bool:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return False
    server = (
        os.environ.get("NTFY_SERVER", "").strip().rstrip("/")
        or cfg.delivery.ntfy_default_server
    )
    url = f"{server}/{quote(topic, safe='')}"
    headers = {
        "Title": f"{report.title} - {report.date_label}",
        "Priority": cfg.delivery.ntfy_priority,
        "Markdown": "yes",
        "Content-Type": "text/plain; charset=utf-8",
    }
    if cfg.delivery.ntfy_tags:
        headers["Tags"] = ",".join(cfg.delivery.ntfy_tags)
    if issue_url:
        headers["Click"] = issue_url
    token = os.environ.get("NTFY_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = render_ntfy_body(
        report,
        reading_wpm=cfg.general.reading_wpm,
        issue_url=issue_url,
    ).encode("utf-8")
    http_post_bytes(url, body, headers=headers, timeout=20)
    return True


def deliver_all(
    markdown: str,
    report: DigestReport,
    cfg: DigestConfig,
    *,
    date_slug: str,
    root: Path,
    audio_path: Path | None = None,
) -> dict[str, str]:
    """Run all enabled delivery channels independently so one failure doesn't block others."""
    results: dict[str, str] = {}

    if cfg.delivery.job_summary:
        try:
            ok = write_job_summary(markdown)
            results["job_summary"] = "sent" if ok else "skipped (not in Actions)"
        except Exception as exc:
            results["job_summary"] = f"error: {exc}"

    if report.total_items == 0 and not report.weekly_recap:
        results["archive"] = "skipped (0 items)"
        results["external"] = "skipped (0 items)"
        return results

    if cfg.general.save_archive:
        try:
            path = write_archive(markdown, cfg, date_slug, root)
            results["archive"] = f"saved ({path.relative_to(root)})"
        except Exception as exc:
            results["archive"] = f"error: {exc}"

    issue_url = ""
    if cfg.delivery.github_issue:
        try:
            created = send_github_issue(markdown, report, cfg)
            if created:
                issue_url = created
                results["github_issue"] = f"created ({created})"
            else:
                results["github_issue"] = "skipped (missing GITHUB_TOKEN/GITHUB_REPOSITORY)"
        except Exception as exc:
            results["github_issue"] = f"error: {exc}"

    if cfg.delivery.discord:
        try:
            ok = send_discord(report, cfg, audio_path=audio_path)
            if ok:
                suffix = " + audio" if (cfg.delivery.discord_audio and audio_path and audio_path.exists()) else ""
                results["discord"] = f"sent{suffix}"
            else:
                results["discord"] = "skipped (missing DISCORD_WEBHOOK_URL)"
        except Exception as exc:
            results["discord"] = f"error: {exc}"

    if cfg.delivery.telegram:
        try:
            ok = send_telegram(report, cfg)
            results["telegram"] = "sent" if ok else "skipped (missing TELEGRAM_BOT_TOKEN/CHAT_ID)"
        except Exception as exc:
            results["telegram"] = f"error: {exc}"

    if cfg.delivery.ntfy:
        try:
            ok = send_ntfy(report, cfg, issue_url=issue_url)
            results["ntfy"] = "sent" if ok else "skipped (missing NTFY_TOPIC)"
        except Exception as exc:
            results["ntfy"] = f"error: {exc}"

    return results
