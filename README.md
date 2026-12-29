# Daily Tech Digest — Anti-Doomscroll Automation

A zero-dependency Python + GitHub Actions hub that delivers **one capped morning briefing** instead of endless feeds:

1. **Single Morning Briefing**
   - Top **Hacker News** stories (score + keyword filters, deduped)
   - Favorite **Engineering Blogs** (RSS 2.0 & Atom, capped per feed so no blog floods your morning)
   - **Rising GitHub Repos** (via the official GitHub Search API — no brittle HTML scraping)
2. **arXiv / Research Watcher**
   - Filters recent papers by category and keywords (`cs.AI`, `cs.LG`, `cs.SE`, `cs.CR` by default)
   - Optional 2-bullet AI summary using `GEMINI_API_KEY` or `OPENAI_API_KEY` (gracefully falls back to a clean abstract snippet without a key)
3. **Tool Changelog Tracker**
   - Watches GitHub Releases for your stack (PyTorch, Next.js, Rust, Docker, `uv`, CPython by default)
   - Flags releases containing breaking changes or migration notices with `⚠️`

Everything runs on Python 3.12's standard library — **no `pip install`, no servers, finishes in seconds**.

---

## Quick Setup (5 minutes)

### 1. Push to a new GitHub repository
```bash
cd daily-tech-digest
git init -b main
git add .
git commit -m "feat: initial daily tech digest setup"
git remote add origin https://github.com/<your-username>/daily-tech-digest.git
git push -u origin main
```

### 2. Enable write permissions for Actions
In your GitHub repo:
- Go to **Settings → Actions → General → Workflow permissions**
- Select **Read and write permissions** → **Save**

*(This lets the workflow save `state/seen.json` for deduplication, archive daily Markdown files in `digests/`, and open a daily Issue.)*

### 3. Test it with one click
- Go to the **Actions** tab → **Daily Tech Digest** → **Run workflow**
- Check `dry_run` first to preview the briefing in the job logs without sending alerts or changing state.
- Run again with `dry_run` unchecked to publish your first real digest!

---

## Delivery Channels (pick any combination)

Out of the box (with **zero secrets**), the workflow already:
- Writes a formatted **GitHub Actions Job Summary**
- Saves a daily archive to `digests/YYYY-MM-DD.md`
- Opens a daily **GitHub Issue** labeled `daily-digest` (and auto-closes yesterday's issue so your tab stays clean)

To add push notifications, go to **Settings → Secrets and variables → Actions → New repository secret**:

| Channel | Secret(s) to add | Notes |
| --- | --- | --- |
| **Discord** | `DISCORD_WEBHOOK_URL` | Server Settings → Integrations → Webhooks. Links use `<url>` to suppress noisy embeds. |
| **Telegram** | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Create a bot via `@BotFather`, send it a message, then grab your chat ID. Link previews disabled. |
| **`ntfy.sh`** | `NTFY_TOPIC` *(optional: `NTFY_SERVER`, `NTFY_TOKEN`)* | Install the `ntfy` app and subscribe to a random, hard-to-guess topic name. |
| **AI paper summaries** | `GEMINI_API_KEY` *or* `OPENAI_API_KEY` | Optional. Without a key, arXiv falls back to a concise abstract snippet. |

Missing secrets are skipped cleanly without failing the workflow.

---

## Customizing Your Digest

Everything lives in [`config.toml`](config.toml):
- Adjust `max_items` per section to keep your briefing to a 3–5 minute read.
- Add or swap engineering blog feeds under `[[rss.feeds]]`.
- Change `categories` and `keywords` under `[arxiv]`.
- Add tools you build with (`owner/repo`) under `[releases].repos`.
- Toggle any delivery channel under `[delivery]`.

### Changing the schedule (cron uses UTC)
Edit `.github/workflows/daily-digest.yml`:

| Local Time | Cron Expression (UTC) |
| --- | --- |
| 7:00 AM IST | `30 1 * * *` |
| 8:00 AM IST *(default)* | `30 2 * * *` |
| 9:00 AM IST | `30 3 * * *` |
| 8:00 AM IST (weekdays only) | `30 2 * * 1-5` |
| 8:00 AM UTC | `0 8 * * *` |

> **Tip:** Want arXiv only on Mon/Wed/Fri or releases only on Sundays? Add another workflow calling `python -m src.main --config config.toml --only arxiv` on its own `schedule`.

---

## Local Testing

```bash
# Run unit tests (no network required)
python3 -m unittest discover -s tests -v

# Preview live output without saving state or sending notifications
python3 -m src.main --dry-run

# Test a single section
python3 -m src.main --dry-run --only releases
```

## Notes & Limits
- **60-day inactivity rule:** GitHub disables scheduled workflows after 60 days without repo activity. Automatic state commits to `state/seen.json` keep the workflow alive naturally.
- **State size:** Entries older than `state_retention_days` (default `45`) are pruned automatically so `state/seen.json` stays tiny.
- **Privacy:** Don't commit secrets into `config.toml` — always store webhook URLs, bot tokens, and API keys in GitHub Repository Secrets.
