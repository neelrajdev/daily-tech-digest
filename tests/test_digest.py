"""Offline unit test suite for Daily Tech Digest (stdlib unittest)."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src.config import (
    ArxivConfig,
    DigestConfig,
    GitHubTrendingConfig,
    HackerNewsConfig,
    ReleasesConfig,
    RssConfig,
    RssFeed,
    SummarizerConfig,
    load_config,
)
from src.delivery import deliver_all, send_discord, send_github_issue, send_ntfy, send_telegram
from src.formatter import (
    chunk_lines,
    render_discord_chunks,
    render_markdown,
    render_ntfy_body,
    render_telegram_chunks,
)
from src.main import _selected_sections, main
from src.models import DigestItem, DigestReport
from src.sources.arxiv import build_arxiv_query, fetch_arxiv_papers, parse_arxiv_xml
from src.sources.github_trending import _build_queries, fetch_github_trending
from src.sources.hackernews import fetch_hacker_news
from src.sources.releases import fetch_releases, has_breaking_change
from src.sources.rss import fetch_rss_feeds, parse_feed_xml
from src.state import SeenState
from src.summarizer import summarize_abstract
from src.text_utils import clean_text, matches_keywords, parse_datetime, safe_md_title, truncate

REPO_ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc)


class TestConfig(unittest.TestCase):
    def test_load_default_config(self) -> None:
        cfg = load_config(REPO_ROOT / "config.toml")
        self.assertEqual(cfg.general.title, "Daily Tech Digest")
        self.assertTrue(cfg.rss.feeds)
        self.assertIn("pytorch/pytorch", cfg.releases.repos)

    def test_invalid_repo_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.toml"
            p.write_text('[releases]\nrepos = ["not-a-valid-repo"]\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(p)

    def test_invalid_provider_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.toml"
            p.write_text('[summarizer]\nprovider = "unknown"\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(p)


class TestTextAndState(unittest.TestCase):
    def test_clean_and_truncate(self) -> None:
        raw = "<script>alert(1)</script><p>Hello &amp; <b>world</b>   today!</p>"
        self.assertEqual(clean_text(raw), "Hello & world today!")
        self.assertEqual(truncate("one two three four five", 14), "one two three…")
        self.assertEqual(safe_md_title("Test [v2] `beta`"), r"Test \[v2\] \`beta\`")

    def test_parse_datetime_formats(self) -> None:
        iso = parse_datetime("2026-12-28T10:30:00Z")
        rfc = parse_datetime("Mon, 28 Dec 2026 10:30:00 +0000")
        self.assertEqual(iso, rfc)
        self.assertIsNone(parse_datetime("not-a-date"))

    def test_matches_keywords(self) -> None:
        self.assertTrue(matches_keywords("New Rust compiler", include_keywords=["rust"]))
        self.assertFalse(matches_keywords("Who is hiring?", exclude_keywords=["hiring"]))
        self.assertFalse(matches_keywords("Go news", include_keywords=["rust"]))

    def test_state_roundtrip_and_prune(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.json"
            st = SeenState()
            old_ts = NOW - timedelta(days=60)
            fresh_ts = NOW - timedelta(days=2)
            st.add("hacker_news", "1", now=old_ts)
            st.add("hacker_news", "2", now=fresh_ts)
            st.save(path)

            loaded = SeenState.load(path)
            removed = loaded.prune(45, now=NOW)
            self.assertEqual(removed, 1)
            self.assertFalse(loaded.has("hacker_news", "1"))
            self.assertTrue(loaded.has("hacker_news", "2"))


class TestSources(unittest.TestCase):
    def test_rss_and_atom_parsing_and_filtering(self) -> None:
        recent_iso = (NOW - timedelta(hours=5)).isoformat().replace("+00:00", "Z")
        old_iso = (NOW - timedelta(days=10)).isoformat().replace("+00:00", "Z")
        atom_xml = f"""<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>Blog</title>
          <entry>
            <id>urn:1</id>
            <title>Fresh Atom Post</title>
            <link rel="alternate" href="https://example.com/fresh"/>
            <updated>{recent_iso}</updated>
            <summary type="html">&lt;p&gt;Great &amp; concise.&lt;/p&gt;</summary>
          </entry>
          <entry>
            <id>urn:2</id>
            <title>Old Atom Post</title>
            <link href="https://example.com/old"/>
            <updated>{old_iso}</updated>
            <summary>Too old.</summary>
          </entry>
        </feed>""".encode("utf-8")

        rss_xml = f"""<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0"><channel><title>RSS</title>
          <item>
            <guid>r1</guid>
            <title>Fresh RSS Post</title>
            <link>https://example.org/r1</link>
            <pubDate>{(NOW - timedelta(hours=2)).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>
            <description>Deep dive into kernels.</description>
          </item>
        </channel></rss>""".encode("utf-8")

        self.assertEqual(len(parse_feed_xml(atom_xml, "AtomBlog")), 2)
        self.assertEqual(len(parse_feed_xml(rss_xml, "RssBlog")), 1)

        cfg = RssConfig(
            max_items=5,
            max_age_hours=48,
            max_per_feed=2,
            feeds=[
                RssFeed("AtomBlog", "https://example.com/atom.xml"),
                RssFeed("RssBlog", "https://example.org/rss.xml"),
            ],
        )
        state = SeenState()
        with patch("src.sources.rss.http_get_bytes", side_effect=[atom_xml, rss_xml]):
            items, warns = fetch_rss_feeds(cfg, state, now=NOW)
        self.assertEqual(warns, [])
        self.assertEqual([i.title for i in items], ["Fresh RSS Post", "Fresh Atom Post"])
        self.assertTrue(state.has("rss", "urn:1"))

    def test_hacker_news_filtering(self) -> None:
        cfg = HackerNewsConfig(
            max_items=2, min_score=100, scan_limit=10, exclude_keywords=["hiring"]
        )
        state = SeenState()
        state.add("hacker_news", "1", now=NOW)
        fake_items = {
            2: {"type": "story", "score": 50, "title": "Low score"},
            3: {"type": "story", "score": 250, "title": "Who is hiring?"},
            4: {
                "type": "story",
                "score": 320,
                "title": "Writing a JIT in Python",
                "url": "https://www.example.com/jit",
                "descendants": 88,
                "time": int(NOW.timestamp()),
            },
        }

        def fake_get_json(url: str, **_: object) -> object:
            if "topstories" in url:
                return [1, 2, 3, 4]
            for sid, payload in fake_items.items():
                if f"/{sid}.json" in url:
                    return payload
            return None

        with patch("src.sources.hackernews.http_get_json", side_effect=fake_get_json):
            items, warns = fetch_hacker_news(cfg, state, now=NOW)
        self.assertEqual(warns, [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Writing a JIT in Python")
        self.assertIn("example.com", items[0].meta)
        self.assertTrue(state.has("hacker_news", "4"))

    def test_github_trending_queries_per_language(self) -> None:
        cfg = GitHubTrendingConfig(
            max_items=2, lookback_days=7, min_stars=50, languages=["Python", "Rust"]
        )
        queries = _build_queries(cfg, "2026-12-22")
        self.assertEqual(len(queries), 2)
        self.assertIn("language:Python", queries[0])
        self.assertIn("language:Rust", queries[1])

        state = SeenState()
        payloads = [
            {"items": [{"full_name": "a/py-tool", "stargazers_count": 400, "language": "Python", "description": "Fast"}]},
            {"items": [{"full_name": "b/rs-tool", "stargazers_count": 900, "language": "Rust", "description": "Blazing"}]},
        ]
        with patch("src.sources.github_trending.http_get_json", side_effect=payloads):
            items, warns = fetch_github_trending(cfg, state, now=NOW)
        self.assertEqual(warns, [])
        self.assertEqual([i.title for i in items], ["b/rs-tool", "a/py-tool"])

    def test_arxiv_query_parse_and_fallback_summary(self) -> None:
        cfg = ArxivConfig(
            max_items=2, categories=["cs.AI", "cs.CR"], keywords=["agent", "compiler"]
        )
        query = build_arxiv_query(cfg)
        self.assertEqual(query, "(cat:cs.AI OR cat:cs.CR) AND (all:agent OR all:compiler)")

        xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>http://arxiv.org/abs/2612.00042v2</id>
            <title>Secure Compiler Agents</title>
            <summary>We build a compiler agent that verifies sandboxes automatically.</summary>
            <published>2026-12-28T00:00:00Z</published>
            <author><name>Ada Lovelace</name></author>
            <author><name>Alan Turing</name></author>
            <author><name>Grace Hopper</name></author>
            <category term="cs.CR"/>
          </entry>
        </feed>"""
        parsed = parse_arxiv_xml(xml)
        self.assertEqual(parsed[0]["id"], "2612.00042")
        self.assertEqual(parsed[0]["url"], "https://arxiv.org/abs/2612.00042")

        state = SeenState()
        with patch("src.sources.arxiv.http_get_bytes", return_value=xml), patch.dict(
            os.environ, {"GEMINI_API_KEY": "", "OPENAI_API_KEY": ""}, clear=False
        ):
            items, warns = fetch_arxiv_papers(cfg, SummarizerConfig(), state, now=NOW)
        self.assertEqual(warns, [])
        self.assertEqual(len(items), 1)
        self.assertIn("Ada Lovelace, Alan Turing et al.", items[0].meta)
        self.assertTrue(state.has("arxiv", "2612.00042"))

    def test_releases_breaking_detection(self) -> None:
        self.assertTrue(has_breaking_change("v2.0.0", "## Breaking Changes\nDropped old API"))
        self.assertTrue(has_breaking_change("v3.0", "Migration guide included"))
        self.assertFalse(has_breaking_change("v1.0.1", "Fixed typo and removed unused import"))

        cfg = ReleasesConfig(max_age_days=7, include_prereleases=False, repos=["acme/tool"])
        state = SeenState()
        recent = (NOW - timedelta(days=1)).isoformat().replace("+00:00", "Z")
        payload = [
            {"tag_name": "v2.0.0-rc1", "prerelease": True, "published_at": recent, "body": "RC"},
            {
                "tag_name": "v2.0.0",
                "name": "v2.0.0 Major Release",
                "prerelease": False,
                "published_at": recent,
                "html_url": "https://github.com/acme/tool/releases/tag/v2.0.0",
                "body": "BREAKING: Config format updated.",
            },
        ]
        with patch("src.sources.releases.http_get_json", return_value=payload):
            items, warns = fetch_releases(cfg, state, now=NOW)
        self.assertEqual(warns, [])
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].breaking)
        self.assertIn("breaking", items[0].meta.lower())

    def test_summarizer_uses_gemini_when_present(self) -> None:
        mock_resp = (200, {"candidates": [{"content": {"parts": [{"text": "- Idea\n- Impact"}]}}]})
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-test-key"}, clear=False), patch(
            "src.summarizer.http_post_json", return_value=mock_resp
        ):
            summary, used_llm = summarize_abstract("T", "Long abstract", SummarizerConfig())
        self.assertTrue(used_llm)
        self.assertEqual(summary, "- Idea - Impact")


class TestFormatterAndDelivery(unittest.TestCase):
    def _sample_report(self) -> DigestReport:
        return DigestReport(
            title="Daily Tech Digest",
            date_label="Tue, Dec 29, 2026",
            timezone_label="Asia/Kolkata",
            hacker_news=[
                DigestItem(
                    source="Hacker News",
                    title="SQLite [internals] <explained>",
                    url="https://example.com/sqlite",
                    comments_url="https://news.ycombinator.com/item?id=99",
                    meta="400 pts · 120 comments",
                )
            ],
            releases=[
                DigestItem(
                    source="Releases",
                    title="pytorch/pytorch v2.9.0",
                    url="https://github.com/pytorch/pytorch/releases/tag/v2.9.0",
                    summary="Breaking changes to export API.",
                    meta="2026-12-28 · ⚠ breaking changes",
                    breaking=True,
                )
            ],
            warnings=["Temporary timeout on one feed"],
        )

    def test_chunk_lines_strict_limit(self) -> None:
        chunks = chunk_lines(["a" * 30, "b" * 30, "c" * 30], limit=65)
        self.assertTrue(all(len(c) <= 65 for c in chunks))
        self.assertEqual(len(chunks), 2)

    def test_formatters_escape_and_bound(self) -> None:
        report = self._sample_report()
        md = render_markdown(report)
        self.assertIn("min read", md)
        self.assertIn("Source warnings", md)
        self.assertIn(r"SQLite \[internals\]", md)

        discord = render_discord_chunks(report)
        self.assertTrue(all(len(c) <= 1900 for c in discord))
        self.assertIn("<https://example.com/sqlite>", discord[0])

        tg = render_telegram_chunks(report)
        self.assertTrue(all(len(c) <= 3900 for c in tg))
        self.assertIn("&lt;explained&gt;", tg[0])

        ntfy = render_ntfy_body(report, issue_url="https://github.com/u/r/issues/1", max_bytes=220)
        self.assertLessEqual(len(ntfy.encode("utf-8")), 260)

    def test_delivery_skips_missing_secrets_and_posts_when_set(self) -> None:
        report = self._sample_report()
        cfg = DigestConfig()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ,
            {
                "GITHUB_STEP_SUMMARY": "",
                "GITHUB_TOKEN": "",
                "GITHUB_REPOSITORY": "",
                "DISCORD_WEBHOOK_URL": "",
                "TELEGRAM_BOT_TOKEN": "",
                "TELEGRAM_CHAT_ID": "",
                "NTFY_TOPIC": "",
            },
            clear=False,
        ):
            results = deliver_all(
                render_markdown(report), report, cfg, date_slug="2026-12-29", root=Path(tmp)
            )
            self.assertIn("saved", results["archive"])
            self.assertIn("skipped", results["discord"])
            self.assertIn("skipped", results["telegram"])
            self.assertIn("skipped", results["ntfy"])

        with patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.test/hook"}), patch(
            "src.delivery.http_post_json", return_value=(204, None)
        ) as post_mock:
            self.assertTrue(send_discord(report, cfg))
            self.assertEqual(post_mock.call_count, 1)

        with patch.dict(
            os.environ, {"TELEGRAM_BOT_TOKEN": "tok", "TELEGRAM_CHAT_ID": "123"}
        ), patch("src.delivery.http_post_json", return_value=(200, {})) as post_mock:
            self.assertTrue(send_telegram(report, cfg))
            self.assertTrue(post_mock.call_args[0][1]["disable_web_page_preview"])

        with patch.dict(os.environ, {"NTFY_TOPIC": "secret-topic"}), patch(
            "src.delivery.http_post_bytes", return_value=(200, b"ok")
        ) as post_mock:
            self.assertTrue(send_ntfy(report, cfg, issue_url="https://github.com/a/b/issues/1"))
            self.assertEqual(post_mock.call_count, 1)

        with patch.dict(
            os.environ, {"GITHUB_TOKEN": "gh-tok", "GITHUB_REPOSITORY": "me/digest"}
        ), patch(
            "src.delivery.http_get_json", return_value=[{"number": 7}]
        ), patch(
            "src.delivery.http_post_json",
            side_effect=[(200, {}), (201, {"html_url": "https://github.com/me/digest/issues/8"})],
        ) as post_mock:
            url = send_github_issue("body", report, cfg)
            self.assertEqual(url, "https://github.com/me/digest/issues/8")
            self.assertEqual(post_mock.call_count, 2)

    def test_main_dry_run_and_only_selection(self) -> None:
        self.assertEqual(_selected_sections("briefing"), {"hn", "rss", "github"})
        with patch("src.main.fetch_hacker_news", return_value=([], [])), patch(
            "src.main.fetch_rss_feeds", return_value=([], [])
        ), patch("src.main.fetch_github_trending", return_value=([], [])), patch(
            "src.main.fetch_arxiv_papers", return_value=([], [])
        ), patch("src.main.fetch_releases", return_value=([], [])):
            code = main(["--config", str(REPO_ROOT / "config.toml"), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertFalse((REPO_ROOT / "state" / "seen.json").exists())


if __name__ == "__main__":
    unittest.main()
