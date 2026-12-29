# Daily Tech Digest v2 — Readable News, Rich Discord Embeds & Audio Brief

An anti-doomscroll GitHub Actions newsroom built for tech students — everything delivered to a **single Discord webhook** (plus GitHub Issues, Job Summary, `digests/` archive, and optional Telegram/`ntfy.sh`).

### What's inside v2
- **Vetted, tiered sources:** First-party **Official** blogs (`GitHub`, `Cloudflare`, `Rust`, `Python Insider`, `Julia Evans`, `Martin Fowler`), **Editorial** newsrooms (`Ars Technica`, `The Register`, `BleepingComputer`, `InfoQ`), authoritative **CISA KEV** security alerts, **Tool Changelogs**, **arXiv**, rising **GitHub Repos**, and filtered **Hacker News**.
- **Actual news (not bare link dumps):**
  - Strips junk excerpts like `"Comments"` and raw release Markdown.
  - Fetches `og:description` / lead paragraphs when RSS summaries are missing (works even with **no API key**).
  - Pulls top 1–2 **HN comments** as a quick reality check (`HN check`).
- **One-shot AI News Editor (optional, free tier):** Add `GEMINI_API_KEY` (or `OPENAI_API_KEY`) to turn raw candidates into a **3-bullet TL;DR**, *Morning Brew*-style summaries, **Why it matters**, and hype filtering.
- **Cross-source corroboration & smart scoring:** Boosts stories covered by 2+ independent sources and prioritizes CS/systems/security/AI topics while muting paywalls & promo domains.
- **System Design / Interview Mini-Case:** Highlights 1 engineering breakdown daily (*What happened → How solved → Interview concept*).
- **Rich Discord Embeds:** Color-coded cards sent to your single `DISCORD_WEBHOOK_URL`.
- **2-Minute Morning Audio Brief:** Free neural TTS (`edge-tts`, no API key) uploaded as an MP3 right inside Discord + 7-day Actions artifact.
- **Sunday Deep Read + Weekly Recap:** Automatically switches on Sundays to recap the top stories from the last 7 days of `digests/*.md`.
- **Primary Source Only mode:** Flip `official_only = true` in [`config.toml`](config.toml) for zero-rumor first-party news only.

---

## Secrets (Settings → Secrets and variables → Actions)

| Secret | Required? | Purpose |
| --- | --- | --- |
| `DISCORD_WEBHOOK_URL` | Optional | Sends rich Embeds + MP3 audio brief to one Discord channel |
| `GEMINI_API_KEY` | **Recommended (free tier)** | Enables one-shot AI News Editor from Google AI Studio |
| `OPENAI_API_KEY` | Optional | Alternative OpenAI-compatible AI editor/summarizer |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Optional | Sends HTML-formatted briefing with summaries |
| `NTFY_TOPIC` *(+ `NTFY_SERVER`, `NTFY_TOKEN`)* | Optional | Mobile push notification via `ntfy.sh` |

Missing secrets are skipped gracefully without failing the run.

---

## Local Testing

```bash
# Run offline unit tests (zero external deps required)
python3 -m unittest discover -s tests -v

# Preview live weekday or sunday mode without writing state or alerting
python3 -m src.main --dry-run --mode weekday
python3 -m src.main --dry-run --mode sunday
```

## Customization
Edit [`config.toml`](config.toml) to tweak feeds, tiers, `official_only`, `blocked_domains`, `priority_keywords`, watched `releases.repos`, `audio.voice`, or `delivery.discord_embeds`.
