"""Automated unit tests for Phase 1 pipeline (history, safety gate, LLM fallback, bot routing)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import llm_brain  # noqa: E402
from history_store import HistoryStore  # noqa: E402
from telegram_bot import BotController  # noqa: E402
from verify_story import VerificationError, verify_story  # noqa: E402


SAMPLE_CANDIDATES = {
    "corroborated_count": 2,
    "corroborated_stories": [
        {
            "headline": "IPL 2027 Mega Auction: RCB & CSK Retain Core Squads",
            "category": "Cricket/IPL",
            "source_count": 3,
            "min_age_hours": 1.2,
            "weight_score": 88.7,
            "sources": [
                {"source": "ESPNcricinfo", "title": "RCB & CSK retention list", "link": "https://espncricinfo.com/story/1"},
                {"source": "The Hindu", "title": "IPL mega auction retentions", "link": "https://thehindu.com/sport/1"},
            ],
        }
    ],
}

SAMPLE_LLM_STORY = {
    "title": "IPL 2027 Retention Drama",
    "category": "Cricket/IPL",
    "date_label": "DEC 16, 2026 • IPL BRIEF",
    "handle": "@dailyindiabrief",
    "presenter": "fox",
    "desk_label": "COMEDY DESK",
    "voice": "en-IN-PrabhatNeural",
    "rate": "+12%",
    "caption": "Who won the retention round? Comment A, B, or C!",
    "verification": {
        "verified": True,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "notes": "Confirmed by ESPNcricinfo and The Hindu.",
        "sources": [
            {"name": "ESPNcricinfo", "url": "https://espncricinfo.com/story/1", "checked": True},
            {"name": "The Hindu", "url": "https://thehindu.com/sport/1", "checked": True},
        ],
        "fact_checks": [
            {"claim": "RCB & CSK announced core retention lists", "confirmed_by": "ESPNcricinfo & The Hindu"}
        ],
    },
    "scenes": [
        {
            "tag": "IPL ALERT",
            "headline": "RETENTION\nDRAMA BEGINS",
            "subtext": "Fans already arguing in group chats.",
            "narration": "IPL retention lists just dropped and group chats are already on fire.",
            "visual": "meme_pop",
            "mood": "shock",
            "sfx": "boing",
            "accent": "#FF453A",
            "pop_lines": ["RCB FANS: HOPEFUL", "CSK FANS: CALM", "AUCTION PURSE: CRYING"],
        }
    ],
}


class Phase1Tests(unittest.TestCase):
    def test_history_dedup_blocks_repeat_topics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryStore(Path(tmp) / "history.json")
            store.record_story(
                title="IPL 2027 Mega Auction: RCB & CSK Retain Core Squads",
                category="Cricket/IPL",
                sources=["ESPNcricinfo", "The Hindu"],
            )
            self.assertTrue(store.is_duplicate("RCB and CSK confirm IPL 2027 retention squads ahead of auction"))
            self.assertFalse(store.is_duplicate("ISRO launches new ocean weather satellite from Sriharikota"))

    def test_verify_story_enforces_2_distinct_domains_and_freshness(self) -> None:
        lines = verify_story(SAMPLE_LLM_STORY)
        self.assertTrue(any("SOURCES:" in l for l in lines))

        bad_single_domain = json.loads(json.dumps(SAMPLE_LLM_STORY))
        bad_single_domain["verification"]["sources"][1]["url"] = "https://espncricinfo.com/story/2"
        with self.assertRaises(VerificationError):
            verify_story(bad_single_domain)

        stale = json.loads(json.dumps(SAMPLE_LLM_STORY))
        stale["verification"]["verified_at"] = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
        with self.assertRaises(VerificationError):
            verify_story(stale)

    def test_free_llm_fallback_chain_uses_third_provider_on_failures(self) -> None:
        def fail_one(_prompt: str) -> str:
            raise RuntimeError("rate limit 429")

        def ok_deepseek(_prompt: str) -> str:
            return json.dumps(SAMPLE_LLM_STORY)

        fake_providers = [
            ("Gemini Free", fail_one),
            ("Groq Free", fail_one),
            ("OpenRouter DeepSeek Free", ok_deepseek),
        ]
        with patch.object(llm_brain, "PROVIDERS", fake_providers):
            story, provider = llm_brain.pick_and_write_story(SAMPLE_CANDIDATES, handle="@testbrand")
            self.assertEqual(provider, "OpenRouter DeepSeek Free")
            self.assertEqual(story["handle"], "@testbrand")
            verify_story(story)

    def test_bot_chat_routing_and_post_logging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            story_path = tmp_path / "story.json"
            video_path = tmp_path / "reel.mp4"
            history_path = tmp_path / "history.json"
            cand_path = tmp_path / "candidates.json"
            cand_path.write_text(json.dumps(SAMPLE_CANDIDATES), encoding="utf-8")

            notes: list[str] = []
            bot = BotController(tg=None, chat_id="")
            bot._notify = notes.append  # type: ignore[method-assign]

            def fake_render(st: dict, progress_cb=None) -> list[str]:
                if progress_cb:
                    progress_cb("Rendering 1080x1920 video: 50%...")
                story_path.write_text(json.dumps(st), encoding="utf-8")
                video_path.write_bytes(b"fake-mp4")
                return ["TITLE: " + st["title"]]

            with (
                patch("telegram_bot.STORY_PATH", story_path),
                patch("telegram_bot.VIDEO_PATH", video_path),
                patch("telegram_bot.HISTORY_PATH", history_path),
                patch("telegram_bot.CANDIDATES_PATH", cand_path),
                patch("telegram_bot.fetch_verified_candidates", return_value=SAMPLE_CANDIDATES),
                patch("telegram_bot.pick_and_write_story", return_value=(SAMPLE_LLM_STORY, "Gemini Free")),
                patch("telegram_bot.revise_story", return_value=(SAMPLE_LLM_STORY, "Groq Free")),
                patch("telegram_bot.render_verified_story", side_effect=fake_render),
            ):
                bot.handle_chat_command("/new ipl")
                self.assertTrue(video_path.exists())
                # Also verify run_in_background actually runs handle_chat_command (regression test for busy-flag bug)
                bot.run_in_background(bot.handle_chat_command, "make it funnier")
                import time
                for _ in range(40):
                    if not bot.busy:
                        break
                    time.sleep(0.05)
                self.assertFalse(bot.busy)
                self.assertFalse(any("Already working in background" in n for n in notes))
                bot.handle_chat_command("post")

            hist = HistoryStore(history_path)
            self.assertEqual(len(hist.entries), 1)
            self.assertIn("IPL 2027", hist.entries[0]["title"])
            self.assertTrue(any("Approved & logged" in n for n in notes))


if __name__ == "__main__":
    unittest.main(verbosity=2)
