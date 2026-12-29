"""RSS 2.0 and Atom feed parser using stdlib ElementTree."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from ..config import RssConfig
from ..http_client import http_get_bytes
from ..models import DigestItem
from ..state import SeenState
from ..text_utils import clean_text, parse_datetime, truncate


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _child_text(elem: ET.Element, *names: str) -> str:
    wanted = set(names)
    for child in elem:
        if _local_name(child.tag) in wanted:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _atom_link(entry: ET.Element) -> str:
    fallback = ""
    for child in entry:
        if _local_name(child.tag) != "link":
            continue
        href = (child.attrib.get("href") or "").strip()
        if not href:
            continue
        rel = (child.attrib.get("rel") or "alternate").lower()
        if rel == "alternate":
            return href
        if not fallback:
            fallback = href
    return fallback


def parse_feed_xml(xml_bytes: bytes, feed_name: str) -> list[dict]:
    """Parse RSS 2.0 or Atom XML bytes into normalized article dictionaries."""
    root = ET.fromstring(xml_bytes)
    root_name = _local_name(root.tag)
    entries: list[dict] = []

    if root_name == "feed":
        # Atom 1.0
        for entry in root:
            if _local_name(entry.tag) != "entry":
                continue
            title = clean_text(_child_text(entry, "title"))
            url = _atom_link(entry)
            guid = _child_text(entry, "id") or url
            published_raw = _child_text(entry, "published", "updated")
            summary = _child_text(entry, "summary", "content")
            if title and url:
                entries.append(
                    {
                        "source": feed_name,
                        "key": guid,
                        "title": title,
                        "url": url,
                        "published": parse_datetime(published_raw),
                        "summary": truncate(summary, 180, strip_html=True),
                    }
                )
    else:
        # RSS 2.0 / RSS 1.0
        for node in root.iter():
            if _local_name(node.tag) != "item":
                continue
            title = clean_text(_child_text(node, "title"))
            url = clean_text(_child_text(node, "link"))
            guid = _child_text(node, "guid") or url
            published_raw = _child_text(node, "pubdate", "date", "published", "updated")
            summary = _child_text(node, "description", "encoded", "summary")
            if title and url:
                entries.append(
                    {
                        "source": feed_name,
                        "key": guid,
                        "title": title,
                        "url": url,
                        "published": parse_datetime(published_raw),
                        "summary": truncate(summary, 180, strip_html=True),
                    }
                )
    return entries


def fetch_rss_feeds(
    cfg: RssConfig,
    state: SeenState,
    *,
    now: datetime | None = None,
    mark_seen: bool = True,
) -> tuple[list[DigestItem], list[str]]:
    """Fetch recent unseen engineering blog posts across configured RSS/Atom feeds."""
    if not cfg.enabled or cfg.max_items <= 0 or not cfg.feeds:
        return [], []

    ref = now or datetime.now(timezone.utc)
    cutoff = ref - timedelta(hours=cfg.max_age_hours)
    warnings: list[str] = []
    candidates: list[dict] = []

    for feed in cfg.feeds:
        try:
            raw = http_get_bytes(feed.url, timeout=15, retries=1)
            parsed = parse_feed_xml(raw, feed.name)
        except Exception as exc:
            warnings.append(f"RSS feed '{feed.name}' failed: {exc}")
            continue

        kept_for_feed = 0
        for entry in parsed:
            key = entry["key"]
            if state.has("rss", key):
                continue
            pub_dt = entry["published"]
            if pub_dt is not None and pub_dt < cutoff:
                continue
            candidates.append(entry)
            kept_for_feed += 1
            if kept_for_feed >= cfg.max_per_feed:
                break

    # Sort newest first; entries without timestamps go after dated ones.
    candidates.sort(
        key=lambda e: e["published"] or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )

    selected: list[DigestItem] = []
    for entry in candidates[: cfg.max_items]:
        pub_dt = entry["published"]
        date_str = pub_dt.strftime("%Y-%m-%d") if pub_dt else "recent"
        selected.append(
            DigestItem(
                source=entry["source"],
                title=entry["title"],
                url=entry["url"],
                summary=entry["summary"],
                meta=f"{entry['source']} · {date_str}",
                published=pub_dt.isoformat() if pub_dt else "",
            )
        )
        if mark_seen:
            state.add("rss", entry["key"], now=ref)

    return selected, warnings
