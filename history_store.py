"""Persistent no-repeat story history store."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Set

STOPWORDS = {
    "the", "and", "for", "with", "that", "from", "this", "after", "over",
    "into", "amid", "says", "said", "india", "indian", "news", "new",
    "today", "will", "have", "has", "are", "was", "were", "its", "not",
    "match", "ahead", "report", "latest", "update", "breaking", "how", "why",
}


def extract_keywords(text: str) -> Set[str]:
    """Extract normalized alphanumeric keywords excluding common stopwords."""
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    return {t for t in tokens if len(t) > 2 and t not in STOPWORDS}


class HistoryStore:
    """Manages previously covered topics in JSON to prevent repeat Reels."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: List[Dict] = []
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.entries = data.get("stories", []) if isinstance(data, dict) else []
            except Exception:
                self.entries = []
        else:
            self.entries = []

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"stories": self.entries}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def recent_entries(self, retention_days: int = 14) -> List[Dict]:
        cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
        kept: List[Dict] = []
        for entry in self.entries:
            ts_raw = entry.get("created_at", "")
            try:
                dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt >= cutoff:
                    kept.append(entry)
            except Exception:
                kept.append(entry)
        return kept

    def is_duplicate(self, headline: str, summary: str = "", retention_days: int = 14) -> bool:
        """Return True if candidate overlaps substantially with a recent covered story."""
        cand_kw = extract_keywords(f"{headline} {summary}")
        if not cand_kw:
            return False
        for entry in self.recent_entries(retention_days=retention_days):
            old_kw = set(entry.get("keywords", [])) | extract_keywords(entry.get("title", ""))
            if not old_kw:
                continue
            overlap = cand_kw & old_kw
            union = cand_kw | old_kw
            jaccard = len(overlap) / max(1, len(union))
            if len(overlap) >= 3 or jaccard >= 0.42:
                return True
        return False

    def record_story(
        self,
        title: str,
        category: str,
        sources: List[str],
        platforms: List[str] | None = None,
        extra_text: str = "",
    ) -> None:
        kw = sorted(extract_keywords(f"{title} {extra_text}"))
        self.entries.append(
            {
                "title": title,
                "category": category,
                "keywords": kw,
                "sources": sources,
                "platforms": platforms or [],
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        # Keep most recent 200 entries
        self.entries = self.entries[-200:]
        self.save()
