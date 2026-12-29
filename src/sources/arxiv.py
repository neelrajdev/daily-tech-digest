"""arXiv research paper watcher using the official Atom API."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote_plus

from ..config import ArxivConfig, SummarizerConfig
from ..http_client import http_get_bytes
from ..models import DigestItem
from ..state import SeenState
from ..summarizer import summarize_abstract
from ..text_utils import clean_text, truncate

ARXIV_API_URL = "https://export.arxiv.org/api/query"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}
_VERSION_RE = re.compile(r"v\d+$")


def build_arxiv_query(cfg: ArxivConfig) -> str:
    """Build an arXiv API boolean query from categories and optional keywords."""
    cat_terms = [f"cat:{cat}" for cat in cfg.categories if cat]
    cat_clause = " OR ".join(cat_terms) if cat_terms else "cat:cs.AI"
    if len(cat_terms) > 1:
        cat_clause = f"({cat_clause})"

    if not cfg.keywords:
        return cat_clause

    kw_terms = []
    for kw in cfg.keywords:
        clean_kw = kw.replace('"', "").strip()
        if not clean_kw:
            continue
        if " " in clean_kw:
            kw_terms.append(f'all:"{clean_kw}"')
        else:
            kw_terms.append(f"all:{clean_kw}")
    if not kw_terms:
        return cat_clause
    kw_clause = " OR ".join(kw_terms)
    if len(kw_terms) > 1:
        kw_clause = f"({kw_clause})"
    return f"{cat_clause} AND {kw_clause}"


def _canonical_arxiv_id(raw_id: str) -> str:
    # Example: http://arxiv.org/abs/2501.12345v2 -> 2501.12345
    tail = raw_id.rstrip("/").rsplit("/", 1)[-1]
    return _VERSION_RE.sub("", tail)


def parse_arxiv_xml(xml_bytes: bytes) -> list[dict]:
    """Parse arXiv Atom XML into normalized paper dictionaries."""
    root = ET.fromstring(xml_bytes)
    papers: list[dict] = []
    for entry in root.findall("atom:entry", ATOM_NS):
        raw_id = clean_text(entry.findtext("atom:id", default="", namespaces=ATOM_NS))
        title = clean_text(entry.findtext("atom:title", default="", namespaces=ATOM_NS))
        abstract = clean_text(entry.findtext("atom:summary", default="", namespaces=ATOM_NS))
        published = clean_text(entry.findtext("atom:published", default="", namespaces=ATOM_NS))
        if not raw_id or not title:
            continue
        authors = [
            clean_text(a.findtext("atom:name", default="", namespaces=ATOM_NS))
            for a in entry.findall("atom:author", ATOM_NS)
        ]
        authors = [a for a in authors if a]
        categories = [
            c.attrib.get("term", "").strip()
            for c in entry.findall("atom:category", ATOM_NS)
            if c.attrib.get("term")
        ]
        paper_id = _canonical_arxiv_id(raw_id)
        papers.append(
            {
                "id": paper_id,
                "title": title,
                "url": f"https://arxiv.org/abs/{paper_id}",
                "abstract": abstract,
                "published": published,
                "authors": authors,
                "categories": categories,
            }
        )
    return papers


def _keyword_score(paper: dict, keywords: list[str]) -> tuple[int, list[str]]:
    if not keywords:
        return 0, []
    haystack = f"{paper['title']} {paper['abstract']}".lower()
    matched = [kw for kw in keywords if kw.lower() in haystack]
    # Weight title hits slightly higher.
    title_lower = paper["title"].lower()
    score = len(matched) + sum(1 for kw in matched if kw.lower() in title_lower)
    return score, matched


def fetch_arxiv_papers(
    cfg: ArxivConfig,
    summarizer_cfg: SummarizerConfig,
    state: SeenState,
    *,
    now: datetime | None = None,
    mark_seen: bool = True,
) -> tuple[list[DigestItem], list[str]]:
    """Fetch, rank, and optionally summarize recent unseen arXiv papers."""
    if not cfg.enabled or cfg.max_items <= 0:
        return [], []

    ref = now or datetime.now(timezone.utc)
    query = build_arxiv_query(cfg)
    url = (
        f"{ARXIV_API_URL}?search_query={quote_plus(query)}"
        f"&sortBy=submittedDate&sortOrder=descending&max_results={cfg.fetch_limit}"
    )

    try:
        xml_bytes = http_get_bytes(url, timeout=30, retries=2)
        papers = parse_arxiv_xml(xml_bytes)
    except Exception as exc:
        return [], [f"arXiv fetch failed: {exc}"]

    scored: list[tuple[int, str, dict, list[str]]] = []
    for paper in papers:
        if state.has("arxiv", paper["id"]):
            continue
        score, matched = _keyword_score(paper, cfg.keywords)
        if cfg.keywords and score == 0:
            continue
        scored.append((score, paper["published"], paper, matched))

    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)

    selected: list[DigestItem] = []
    summarized_count = 0
    for _, _, paper, matched in scored[: cfg.max_items]:
        if cfg.summarize and summarized_count < cfg.summarize_max_items:
            summary, used_llm = summarize_abstract(
                paper["title"], paper["abstract"], summarizer_cfg
            )
            if used_llm:
                summarized_count += 1
        else:
            summary = truncate(paper["abstract"], 220)
            used_llm = False

        author_label = ", ".join(paper["authors"][:2])
        if len(paper["authors"]) > 2:
            author_label += " et al."
        meta_parts = []
        if paper["categories"]:
            meta_parts.append(paper["categories"][0])
        if author_label:
            meta_parts.append(author_label)
        if matched:
            meta_parts.append("match: " + ", ".join(matched[:2]))
        if used_llm:
            meta_parts.append("AI summary")

        selected.append(
            DigestItem(
                source="arXiv",
                title=paper["title"],
                url=paper["url"],
                summary=summary,
                meta=" · ".join(meta_parts),
                tags=paper["categories"][:3],
                published=paper["published"],
                tier="editorial",
                state_bucket="arxiv",
                state_key=paper["id"],
            )
        )
        if mark_seen:
            state.add("arxiv", paper["id"], now=ref)

    return selected, []
