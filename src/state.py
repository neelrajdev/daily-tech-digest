"""Persistent deduplication state stored as a compact JSON file."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

BUCKETS = ("hacker_news", "rss", "github_trending", "security", "arxiv", "releases")


@dataclass
class SeenState:
    """Tracks seen item keys with UTC ISO timestamps for automatic pruning."""

    buckets: dict[str, dict[str, str]] = field(
        default_factory=lambda: {name: {} for name in BUCKETS}
    )

    @classmethod
    def load(cls, path: str | Path) -> "SeenState":
        state_path = Path(path)
        if not state_path.exists():
            return cls()
        try:
            raw = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        buckets: dict[str, dict[str, str]] = {}
        for name in BUCKETS:
            entry = raw.get(name, {})
            if isinstance(entry, dict):
                buckets[name] = {str(k): str(v) for k, v in entry.items()}
            else:
                buckets[name] = {}
        return cls(buckets=buckets)

    def has(self, bucket: str, key: str) -> bool:
        return key in self.buckets.get(bucket, {})

    def add(self, bucket: str, key: str, now: datetime | None = None) -> None:
        ts = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        self.buckets.setdefault(bucket, {})[key] = ts

    def prune(self, retention_days: int, now: datetime | None = None) -> int:
        ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        cutoff = ref - timedelta(days=max(1, retention_days))
        removed = 0
        for name, items in self.buckets.items():
            kept: dict[str, str] = {}
            for key, ts in items.items():
                try:
                    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if dt >= cutoff:
                        kept[key] = ts
                    else:
                        removed += 1
                except ValueError:
                    kept[key] = ref.isoformat()
            self.buckets[name] = kept
        return removed

    def save(self, path: str | Path) -> None:
        state_path = Path(path)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        ordered = {
            name: dict(sorted(self.buckets.get(name, {}).items()))
            for name in BUCKETS
        }
        state_path.write_text(
            json.dumps(ordered, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )
