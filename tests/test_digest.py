"""Offline unit test suite for Daily Tech Digest v2 (stdlib unittest)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src.audio import build_audio_script
from src.config import (
    ArxivConfig,
    DigestConfig,
    ExtractorConfig,
    FilteringConfig,
    GitHubTrendingConfig,
    HackerNewsConfig,
    ReleasesConfig,
    RssConfig,
    RssFeed,
    SecurityConfig,
    SummarizerConfig,
    load_config,
)
from src.delivery import deliver_all, send_discord, send_github_issue, send_ntfy, send_telegram
from src.editor import run_news_editor
from src.extractor import enrich_missing_summaries, extract_summary_from_html
from src.formatter import (
    batch_discord_embeds,
    chunk_lines,
    render_discord_chunks,
    render_discord_embed_batches,
    render_markdown,
    render_ntfy_body,
    render_telegram_chunks,
)
from src.http_client import encode_multipart
from src.main import _resolve_mode, _selected_sections, main
from src.models import DigestItem, DigestReport, InterviewCase, WeeklyRecap
from src.ranking import detect_corroboration, pick_fallback_interview_case, score_and_rank
from src.recap import build_weekly_recap
from src.sources.arxiv import build_arxiv_query, fetch_arxiv_papers, parse_arxiv_xml
from src.sources.github_trending import _build_queries, fetch_github_trending
from src.sources.hackernews import fetch_hacker_news
from src.sources.releases import fetch_releases, has_breaking_change
from src.sources.rss import fetch_rss_feeds, parse_feed_xml
from src.sources.security import fetch_security_alerts
from src.state import SeenState
from src.summarizer import summarize_abstract
from src.text_utils import (
    clean_markdown_prose,
    clean_text,
    is_blocked_domain,
    is_junk_summary,
    matches_keywords,
    parse_datetime,
    safe_md_title,
    truncate,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc)


class TestConfig(unittest.TestCase):
    def test_load_default_config(self) -> None:
        cfg = load_config(REPO_ROOT / "config.toml")
        self.assertEqual(cfg.general.title, "Daily Tech Digest")
        self.assertTrue(cfg.rss.feeds)
        self.assertTrue(any(f.tier == "official" for f in cfg.rss.feeds))
        self.assertTrue(any(f.tier == "editorial" for f in cfg.rss.feeds))
        self.assertTrue(cfg.security.enabled)
        self.assertTrue(cfg.delivery.discord_embeds)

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

    def test_invalid_tier_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.toml"
            p.write_text('[[rss.feeds]]\nname="X"\nurl="https://x.com/rss"\ntier="rumor"\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(p)


class TestTextStateAndExtractor(unittest.TestCase):
    def test_clean_truncate_and_markdown_prose(self) -> None:
        raw = "<script>alert(1)</script><p>Hello &amp; <b>world</b>   today!</p>"
        self.assertEqual(clean_text(raw), "Hello & world today!")
        self.assertEqual(truncate("one two three four five", 14), "one two three…")
        self.assertEqual(safe_md_title("Test [v2] `beta`"), r"Test \[v2\] \`beta\`")
        md_rel = "## Language\n- [Stabilize the `#[optimize]` attribute](https://github.com/rust/pull/1)\n"
        prose = clean_markdown_prose(md_rel)
        self.assertNotIn("##", prose)
        self.assertNotIn("https://", prose)
        self.assertIn("Stabilize the #[optimize] attribute", prose)

    def test_junk_summary_and_domain_blocking(self) -> None:
        self.assertTrue(is_junk_summary("Comments"))
        self.assertTrue(is_junk_summary("Read more"))
        self.assertTrue(is_junk_summary("too short"))
        self.assertFalse(is_junk_summary("GitHub re-architected its internal DNS resolver stack for faster failover."))
        self.assertTrue(is_blocked_domain("https://www.bloomberg.com/news/abc", ["bloomberg.com"]))
        self.assertFalse(is_blocked_domain("https://github.blog/feed/", ["bloomberg.com"]))

    def test_parse_datetime_and_keywords(self) -> None:
        self.assertEqual(
            parse_datetime("2026-12-28T10:30:00Z"),
            parse_datetime("Mon, 28 Dec 2026 10:30:00 +0000"),
        )
        self.assertIsNone(parse_datetime("not-a-date"))
        self.assertTrue(matches_keywords("New Rust compiler", include_keywords=["rust"]))
        self.assertFalse(matches_keywords("Who is hiring?", exclude_keywords=["hiring"]))

    def test_state_roundtrip_and_security_bucket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.json"
            st = SeenState()
            st.add("hacker_news", "1", now=NOW - timedelta(days=60))
            st.add("security", "CVE-2026-0001", now=NOW - timedelta(days=1))
            st.save(path)
            loaded = SeenState.load(path)
            self.assertEqual(loaded.prune(45, now=NOW), 1)
            self.assertFalse(loaded.has("hacker_news", "1"))
            self.assertTrue(loaded.has("security", "CVE-2026-0001"))

    def test_extractor_og_and_paragraph_fallback(self) -> None:
        page_og = (
            '<html><head><meta property="og:description" '
            'content="Engineers cut DNS lookup tail latency by 40 percent using a simpler stack."></head></html>'
        )
        self.assertIn("40 percent", extract_summary_from_html(page_og))

        page_p = (
            "<html><body><p>Accept cookies to continue.</p>"
            "<p>This new Linux kernel patch reduces memory overhead dramatically across container workloads.</p></body></html>"
        )
        self.assertIn("Linux kernel patch", extract_summary_from_html(page_p))

        items = [DigestItem(source="HN", title="Demo", url="https://example.com/post", summary="Comments")]
        with patch("src.extractor.http_get_bytes", return_value=page_og.encode("utf-8")):
            enriched = enrich_missing_summaries(items, ExtractorConfig())
        self.assertEqual(enriched, 1)
        self.assertIn("DNS lookup", items[0].summary)


class TestSourcesAndRanking(unittest.TestCase):
    def test_rss_drops_junk_summary_and_honors_official_only(self) -> None:
        recent_iso = (NOW - timedelta(hours=5)).isoformat().replace("+00:00", "Z")
        atom_xml = f"""<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>urn:1</id>
            <title>Fresh Official Post</title>
            <link rel="alternate" href="https://example.com/fresh"/>
            <updated>{recent_iso}</updated>
            <summary>Comments</summary>
          </entry>
        </feed>""".encode("utf-8")
        parsed = parse_feed_xml(atom_xml, "OffBlog", tier="official")
        self.assertEqual(parsed[0]["summary"], "")
        self.assertEqual(parsed[0]["tier"], "official")

        cfg = RssConfig(
            max_items=5,
            max_age_hours=48,
            feeds=[
                RssFeed("Off", "https://off.example/atom.xml", tier="official"),
                RssFeed("Ed", "https://ed.example/atom.xml", tier="editorial"),
            ],
        )
        with patch("src.sources.rss.http_get_bytes", return_value=atom_xml):
            items, _ = fetch_rss_feeds(cfg, SeenState(), now=NOW, official_only=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "Off")

    def test_hacker_news_reality_check_comments_and_blocklist(self) -> None:
        cfg = HackerNewsConfig(max_items=2, min_score=150, fetch_top_comments=True, max_comments=1)
        fake_items = {
            10: {"type": "story", "score": 300, "title": "Promo", "url": "https://openuncensored.com/x"},
            11: {
                "type": "story",
                "score": 410,
                "title": "New Python JIT benchmark",
                "url": "https://example.org/jit",
                "descendants": 95,
                "kids": [101],
                "time": int(NOW.timestamp()),
            },
            101: {
                "type": "comment",
                "text": "<p>Note that the benchmark skips warm-up iterations, so real speedup is smaller.</p>",
            },
        }

        def fake_get_json(url: str, **_: object) -> object:
            if "topstories" in url:
                return [10, 11]
            for sid, payload in fake_items.items():
                if f"/{sid}.json" in url:
                    return payload
            return None

        with patch("src.sources.hackernews.http_get_json", side_effect=fake_get_json):
            items, warns = fetch_hacker_news(
                cfg, SeenState(), now=NOW, blocked_domains=["openuncensored.com"]
            )
        self.assertEqual(warns, [])
        self.assertEqual(len(items), 1)
        self.assertIn("warm-up iterations", items[0].reality_check)

    def test_security_cisa_kev_prioritizes_stack(self) -> None:
        recent_date = (NOW - timedelta(days=2)).strftime("%Y-%m-%d")
        payload = {
            "vulnerabilities": [
                {
                    "cveID": "CVE-2026-1111",
                    "vendorProject": "Acme",
                    "product": "Printer",
                    "vulnerabilityName": "Acme Printer Auth Bypass",
                    "dateAdded": recent_date,
                    "shortDescription": "Allows unauthenticated access to printer admin panel.",
                    "requiredAction": "Apply vendor patch.",
                },
                {
                    "cveID": "CVE-2026-2222",
                    "vendorProject": "Linux",
                    "product": "Kernel",
                    "vulnerabilityName": "Linux Kernel Privilege Escalation",
                    "dateAdded": recent_date,
                    "shortDescription": "Local privilege escalation exploited in the wild.",
                    "requiredAction": "Update kernel packages immediately.",
                },
            ]
        }
        cfg = SecurityConfig(max_items=2, max_age_days=14, stack_keywords=["linux", "python"])
        with patch("src.sources.security.http_get_json", return_value=payload):
            items, warns = fetch_security_alerts(cfg, SeenState(), now=NOW)
        self.assertEqual(warns, [])
        self.assertEqual(items[0].state_key, "CVE-2026-2222")
        self.assertIn("matches your stack", items[0].meta)

    def test_corroboration_and_ranking(self) -> None:
        items = [
            DigestItem(
                source="Hacker News",
                title="GitHub DNS outage root cause explained",
                url="https://hn.example/1",
                summary="Short HN blurb about the global GitHub DNS outage today.",
                tier="community",
            ),
            DigestItem(
                source="Ars Technica",
                title="GitHub DNS outage root cause and recovery",
                url="https://ars.example/1",
                summary="Detailed coverage of GitHub DNS outage affecting Actions and git.",
                tier="editorial",
            ),
            DigestItem(
                source="Random Blog",
                title="Thoughts on mornings",
                url="https://blog.example/2",
                summary="",
                tier="community",
            ),
        ]
        ranked = score_and_rank(items, FilteringConfig(priority_keywords=["dns", "outage"]))
        self.assertEqual(ranked[0].source, "Ars Technica")
        self.assertIn("Hacker News", ranked[0].corroborated_by)
        detect_corroboration(ranked)
        case = pick_fallback_interview_case(ranked)
        self.assertIsNotNone(case)
        self.assertIn("DNS", case.interview_concept)

    def test_github_arxiv_releases_and_summarizer(self) -> None:
        gh_cfg = GitHubTrendingConfig(max_items=2, languages=["Python", "Rust"])
        self.assertEqual(len(_build_queries(gh_cfg, "2026-12-22")), 2)
        with patch(
            "src.sources.github_trending.http_get_json",
            side_effect=[
                {"items": [{"full_name": "a/py", "stargazers_count": 300, "language": "Python", "description": "Fast"}]},
                {"items": [{"full_name": "b/rs", "stargazers_count": 700, "language": "Rust", "description": "Safe"}]},
            ],
        ):
            gh_items, _ = fetch_github_trending(gh_cfg, SeenState(), now=NOW)
        self.assertEqual([i.title for i in gh_items], ["b/rs", "a/py"])

        ax_cfg = ArxivConfig(categories=["cs.AI", "cs.CR"], keywords=["agent"])
        self.assertEqual(build_arxiv_query(ax_cfg), "(cat:cs.AI OR cat:cs.CR) AND all:agent")
        ax_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <id>http://arxiv.org/abs/2612.00042v2</id>
          <title>Secure Agents</title>
          <summary>Sandboxed execution for autonomous coding agents.</summary>
          <published>2026-12-28T00:00:00Z</published>
          <author><name>Ada</name></author><category term="cs.CR"/>
        </entry></feed>"""
        self.assertEqual(parse_arxiv_xml(ax_xml)[0]["id"], "2612.00042")
        with patch("src.sources.arxiv.http_get_bytes", return_value=ax_xml), patch.dict(
            os.environ, {"GEMINI_API_KEY": "", "OPENAI_API_KEY": ""}
        ):
            ax_items, _ = fetch_arxiv_papers(ax_cfg, SummarizerConfig(), SeenState(), now=NOW)
        self.assertEqual(len(ax_items), 1)

        self.assertTrue(has_breaking_change("v2.0", "BREAKING: API removed"))
        self.assertFalse(has_breaking_change("v1.0.1", "Typo fix"))
        recent = (NOW - timedelta(days=1)).isoformat().replace("+00:00", "Z")
        with patch(
            "src.sources.releases.http_get_json",
            return_value=[{"tag_name": "v2.0", "published_at": recent, "body": "## Changes\n- [Fix bug](https://x.com/1)"}],
        ):
            rel_items, _ = fetch_releases(ReleasesConfig(repos=["acme/tool"]), SeenState(), now=NOW)
        self.assertEqual(rel_items[0].summary, "Changes. Fix bug.")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake"}), patch(
            "src.summarizer.http_post_json",
            return_value=(200, {"candidates": [{"content": {"parts": [{"text": "- Idea\n- Impact"}]}}]}),
        ):
            text, used = summarize_abstract("T", "Abs", SummarizerConfig())
        self.assertTrue(used)
        self.assertEqual(text, "- Idea - Impact")


class TestEditorRecapAudioAndDelivery(unittest.TestCase):
    def _sample_report(self) -> DigestReport:
        story = DigestItem(
            source="GitHub Blog",
            title="Re-architecting GitHub DNS [v2] <fast>",
            url="https://github.blog/dns",
            summary="GitHub simplified its DNS stack to eliminate cascading lookup failures.",
            meta="GitHub Blog · 2026-12-28",
            tier="official",
            corroborated_by=["Ars Technica"],
            why_it_matters="Shows how reducing moving parts improves reliability at scale.",
            reality_check="Engineers note TTL tuning still matters during failover.",
        )
        return DigestReport(
            title="Daily Tech Digest",
            date_label="Tue, Dec 29, 2026",
            timezone_label="Asia/Kolkata",
            mode="sunday",
            editor_used="gemini",
            tldr=["GitHub rebuilt its DNS stack for resilience."],
            top_stories=[story],
            interview_case=InterviewCase(
                title=story.title,
                url=story.url,
                source=story.source,
                what_happened="Cascading resolver failures made root causes hard to isolate.",
                how_solved="Simplified the DNS chain and added direct observability.",
                interview_concept="Fault isolation and DNS caching",
            ),
            security=[
                DigestItem(
                    source="CISA KEV",
                    title="CVE-2026-2222: Linux Kernel Bug",
                    url="https://nvd.nist.gov/vuln/detail/CVE-2026-2222",
                    summary="Actively exploited local privilege escalation.",
                    meta="CISA KEV · 2026-12-28",
                    tier="official",
                    breaking=True,
                )
            ],
            weekly_recap=WeeklyRecap(
                days_covered=5,
                headline="Top stories from the last 5 digest day(s)",
                top_items=[story],
                summary_bullets=["GitHub simplified DNS."],
            ),
        )

    def test_ai_news_editor_parses_json_and_falls_back(self) -> None:
        candidates = [
            DigestItem(source="GitHub Blog", title="DNS overhaul", url="https://a.test/1", summary="Old", tier="official"),
            DigestItem(source="Promo", title="Buy paywall guide", url="https://b.test/2", summary="Ad", tier="community"),
        ]
        ai_json = {
            "tldr": ["GitHub simplified DNS."],
            "stories": [
                {
                    "id": 0,
                    "summary": "GitHub removed redundant DNS hops for clearer debugging.",
                    "why_it_matters": "Great example of production simplicity.",
                    "bs_check": "",
                },
                {"id": 999, "summary": "Should be ignored"},
            ],
            "interview_case": {
                "id": 0,
                "what_happened": "Multi-layer DNS errors.",
                "how_solved": "Consolidated layers.",
                "interview_concept": "DNS & observability",
            },
        }
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake"}), patch(
            "src.editor.http_post_json",
            return_value=(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(ai_json)}]}}]}),
        ):
            tldr, stories, case, editor = run_news_editor(candidates, SummarizerConfig(), max_stories=2)
        self.assertEqual(editor, "gemini")
        self.assertEqual(len(stories), 1)
        self.assertEqual(stories[0].url, "https://a.test/1")
        self.assertEqual(tldr[0], "GitHub simplified DNS.")
        self.assertIsNotNone(case)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "OPENAI_API_KEY": ""}):
            _, fb_stories, _, fb_editor = run_news_editor(candidates, SummarizerConfig(), max_stories=2)
        self.assertEqual(fb_editor, "")
        self.assertEqual(len(fb_stories), 2)

    def test_weekly_recap_and_audio_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            arc = Path(tmp) / "digests"
            arc.mkdir()
            (arc / "2026-12-28.md").write_text(
                "## 📰 Top Stories\n\n- **[DNS Postmortem](https://github.blog/dns)**\n"
                "  <sub>`OFFICIAL`</sub>\n  GitHub rebuilt DNS to improve uptime.\n",
                encoding="utf-8",
            )
            recap = build_weekly_recap(arc, today_slug="2026-12-29", days=7, max_items=5)
        self.assertIsNotNone(recap)
        self.assertEqual(recap.top_items[0].title, "DNS Postmortem")

        script = build_audio_script(self._sample_report(), max_words=200)
        self.assertIn("Good Sunday morning", script)
        self.assertNotIn("https://", script)
        self.assertLessEqual(len(script.split()), 200)

    def test_formatters_embeds_and_multipart(self) -> None:
        report = self._sample_report()
        md = render_markdown(report)
        self.assertIn("TL;DR of the Day", md)
        self.assertIn("System Design / Interview Mini-Case", md)
        self.assertIn("Weekly Recap", md)
        self.assertIn("Security & CVE Radar", md)

        batches = render_discord_embed_batches(report)
        self.assertTrue(batches)
        for batch in batches:
            self.assertLessEqual(len(batch), 10)
            for emb in batch:
                self.assertLessEqual(len(emb.get("title", "")), 256)
                for field in emb.get("fields", []):
                    self.assertLessEqual(len(field["value"]), 1024)
        self.assertIn("simplified its DNS stack", json.dumps(batches))

        plain = render_discord_chunks(report)
        self.assertTrue(all(len(c) <= 1900 for c in plain))
        tg = render_telegram_chunks(report)
        self.assertIn("&lt;fast&gt;", tg[0])
        ntfy = render_ntfy_body(report, max_bytes=400)
        self.assertIn("TL;DR", ntfy)

        self.assertEqual(len(chunk_lines(["a" * 30, "b" * 30, "c" * 30], 65)), 2)
        self.assertEqual(len(batch_discord_embeds([{"title": "A", "description": "x" * 3500}] * 2)), 2)

        body, ctype = encode_multipart({"payload_json": "{}"}, {"files[0]": ("a.mp3", b"ID3", "audio/mpeg")})
        self.assertIn("multipart/form-data; boundary=", ctype)
        self.assertIn(b"ID3", body)

    def test_delivery_discord_embeds_and_audio_upload(self) -> None:
        report = self._sample_report()
        cfg = DigestConfig()
        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "brief.mp3"
            mp3.write_bytes(b"FAKE_MP3")
            with patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.test/hook"}), patch(
                "src.delivery.http_post_json", return_value=(204, None)
            ) as json_mock, patch(
                "src.delivery.http_post_multipart", return_value=(200, b"{}")
            ) as mp_mock:
                self.assertTrue(send_discord(report, cfg, audio_path=mp3))
                self.assertIn("embeds", json_mock.call_args[0][1])
                self.assertEqual(mp_mock.call_count, 1)

            with patch.dict(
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
            ):
                results = deliver_all(render_markdown(report), report, cfg, date_slug="2026-12-29", root=Path(tmp))
                self.assertIn("skipped", results["discord"])

        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}), patch(
            "src.delivery.http_post_json", return_value=(200, {})
        ) as m:
            self.assertTrue(send_telegram(report, cfg))
            self.assertTrue(m.call_args[0][1]["disable_web_page_preview"])

        with patch.dict(os.environ, {"NTFY_TOPIC": "top"}), patch(
            "src.delivery.http_post_bytes", return_value=(200, b"ok")
        ) as m:
            self.assertTrue(send_ntfy(report, cfg, issue_url="https://github.com/a/b/issues/1"))
            self.assertEqual(m.call_count, 1)

        with patch.dict(os.environ, {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "u/r"}), patch(
            "src.delivery.http_get_json", return_value=[{"number": 2}]
        ), patch(
            "src.delivery.http_post_json",
            side_effect=[(200, {}), (201, {"html_url": "https://github.com/u/r/issues/3"})],
        ):
            self.assertEqual(send_github_issue("body", report, cfg), "https://github.com/u/r/issues/3")

    def test_main_modes_and_dry_run(self) -> None:
        self.assertEqual(_selected_sections("briefing"), {"hn", "rss", "github", "security"})
        self.assertEqual(_resolve_mode("auto", "auto", datetime(2026, 12, 27)), "sunday")
        self.assertEqual(_resolve_mode("auto", "auto", datetime(2026, 12, 29)), "weekday")
        with patch("src.main.fetch_hacker_news", return_value=([], [])), patch(
            "src.main.fetch_rss_feeds", return_value=([], [])
        ), patch("src.main.fetch_github_trending", return_value=([], [])), patch(
            "src.main.fetch_security_alerts", return_value=([], [])
        ), patch("src.main.fetch_arxiv_papers", return_value=([], [])), patch(
            "src.main.fetch_releases", return_value=([], [])
        ):
            code = main(["--config", str(REPO_ROOT / "config.toml"), "--dry-run", "--mode", "weekday"])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
