"""Automated unit tests for V2 pipeline (digest, safety gate, multi-language, ASS captions, studio render)."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import numpy as np

import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import llm_brain  # noqa: E402
from ass_captions import build_ass_file  # noqa: E402
from audio_engine import SAMPLE_RATE, SceneAudio, WordTiming, resolve_scene_voice  # noqa: E402
from history_store import HistoryStore  # noqa: E402
from media_fetcher import resolve_scene_image  # noqa: E402
from renderer import render_video  # noqa: E402
from telegram_bot import BotController  # noqa: E402
from verify_story import VerificationError, verify_story  # noqa: E402


SAMPLE_CANDIDATES = {
    "corroborated_count": 3,
    "corroborated_stories": [
        {
            "headline": "IPL 2027 Mega Auction: Pathirana Sold for 28 Crore",
            "category": "Cricket/IPL",
            "source_count": 3,
            "min_age_hours": 1.2,
            "weight_score": 88.7,
            "sources": [
                {"source": "ESPNcricinfo", "title": "Pathirana 28 Cr", "link": "https://espncricinfo.com/story/1"},
                {"source": "The Hindu", "title": "IPL auction", "link": "https://thehindu.com/sport/1"},
            ],
        }
    ],
}

SAMPLE_DIGEST_STORY = {
    "title": "Top 3 Stories Today: IPL, Trade & Markets",
    "story_titles": [
        "IPL 2027 Mega Auction: Pathirana Sold for 28 Crore",
        "India-US Trade Framework Talks",
        "Sensex & Nifty Rebound on Tech Rally",
    ],
    "category": "Digest",
    "language": "en",
    "voice_mode": "dual_host",
    "date_label": "DEC 16, 2026 • TOP 3 NEWS",
    "handle": "@dailyindiabrief",
    "presenter": "fox",
    "desk_label": "INDIA DESK",
    "rate": "+5%",
    "caption": "Which story surprised you most: 1, 2, or 3?",
    "verification": {
        "verified": True,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "notes": "Confirmed across ESPNcricinfo, The Hindu, and Indian Express.",
        "sources": [
            {"name": "ESPNcricinfo", "url": "https://espncricinfo.com/story/1", "checked": True},
            {"name": "The Hindu", "url": "https://thehindu.com/sport/1", "checked": True},
        ],
        "fact_checks": [
            {"claim": "Pathirana fetched 28 Crore in IPL auction", "confirmed_by": "ESPNcricinfo & The Hindu"},
            {"claim": "India-US interim trade talks progressed", "confirmed_by": "The Hindu & Indian Express"},
            {"claim": "Markets rebounded on IT stocks", "confirmed_by": "The Hindu & Indian Express"},
        ],
    },
    "scenes": [
        {
            "tag": "IPL 2027",
            "headline": "28 CRORE FOR\nPATHIRANA!",
            "subtext": "Fast bowler breaks auction charts.",
            "narration": "Three big stories right now, starting with a twenty eight crore IPL bid.",
            "host": 0,
            "visual": "cricket_ipl",
            "mood": "shock",
            "sfx": "ding",
            "accent": "#FF453A",
        },
        {
            "tag": "GEOPOLITICS",
            "headline": "INDIA-US TRADE\nPUSH ON",
            "subtext": "New bilateral framework talks.",
            "narration": "Meanwhile, India and the US are accelerating bilateral trade talks.",
            "host": 1,
            "visual": "geo_globe",
            "mood": "neutral",
            "sfx": "whoosh",
            "accent": "#00D4FF",
        },
        {
            "tag": "MARKETS",
            "headline": "TECH STOCKS\nBOUNCE BACK",
            "subtext": "Which story shocked you: 1, 2, or 3?",
            "narration": "And markets bounced back today. Which story surprised you most?",
            "host": 0,
            "visual": "economy_chart",
            "mood": "question",
            "sfx": "pop",
            "accent": "#30D158",
        },
    ],
}


class V2PipelineTests(unittest.TestCase):
    def test_history_dedup_blocks_repeat_topics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryStore(Path(tmp) / "history.json")
            store.record_story(
                title="IPL 2027 Mega Auction: Pathirana Sold for 28 Crore",
                category="Cricket/IPL",
                sources=["ESPNcricinfo", "The Hindu"],
            )
            self.assertTrue(store.is_duplicate("Pathirana sold for 28 Crore in IPL 2027 auction"))
            self.assertFalse(store.is_duplicate("ISRO launches new ocean weather satellite from Sriharikota"))

    def test_verify_story_enforces_multi_story_fact_checks(self) -> None:
        lines = verify_story(SAMPLE_DIGEST_STORY)
        self.assertTrue(any("VERIFIED FACTS:" in l for l in lines))

        under_verified = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
        under_verified["verification"]["fact_checks"] = under_verified["verification"]["fact_checks"][:1]
        with self.assertRaises(VerificationError):
            verify_story(under_verified)

        stale = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
        stale["verification"]["verified_at"] = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
        with self.assertRaises(VerificationError):
            verify_story(stale)

    def test_single_language_and_dual_host_voice_resolution(self) -> None:
        v0, _, _ = resolve_scene_voice({"language": "hi", "voice_mode": "dual_host"}, {}, 0)
        v1, _, _ = resolve_scene_voice({"language": "hi", "voice_mode": "dual_host"}, {}, 1)
        self.assertTrue(v0.startswith("hi-IN-") and v1.startswith("hi-IN-"))
        self.assertNotEqual(v0, v1)

        vk, _, _ = resolve_scene_voice({"language": "kannada", "voice_mode": "single_host"}, {}, 0)
        self.assertTrue(vk.startswith("kn-IN-"))

    def test_ass_captions_and_broadcast_render_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wav_path = tmp_path / "silence.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(SAMPLE_RATE)
                wf.writeframes(np.zeros(int(SAMPLE_RATE * 1.5), dtype=np.int16).tobytes())

            scene_audios = [
                SceneAudio(index=0, start=0.0, duration=0.5, words=[WordTiming("Three", 0.05, 0.2), WordTiming("big", 0.2, 0.4)]),
                SceneAudio(index=1, start=0.5, duration=0.5, words=[WordTiming("trade", 0.55, 0.8)]),
                SceneAudio(index=2, start=1.0, duration=0.5, words=[WordTiming("rally", 1.05, 1.4)]),
            ]

            hindi_story = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
            hindi_story["language"] = "hi"
            hindi_story["scenes"][0]["headline"] = "आईपीएल नीलामी\n28 करोड़!"
            ass_file = build_ass_file(hindi_story, scene_audios, tmp_path / "hi.ass", use_ass_headlines=True)
            ass_txt = ass_file.read_text(encoding="utf-8-sig")
            self.assertIn("Nirmala UI", ass_txt)
            self.assertIn("आईपीएल नीलामी", ass_txt)

            five_story = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
            five_story["story_titles"] = [f"Story {i}" for i in range(1, 6)]
            five_story["verification"]["fact_checks"] = [
                {"claim": f"Claim {i}", "confirmed_by": "ESPNcricinfo & The Hindu"} for i in range(1, 6)
            ]
            five_story["scenes"] = (five_story["scenes"] * 3)[:8]
            eight_audios = [
                SceneAudio(index=i, start=i * 0.18, duration=0.18, words=[WordTiming("news", i * 0.18 + 0.02, i * 0.18 + 0.12)])
                for i in range(8)
            ]
            out_mp4 = tmp_path / "out" / "smoke.mp4"
            with patch("media_fetcher._fetch_openverse_cc0", return_value=None):
                render_video(
                    story=five_story,
                    scene_audios=eight_audios,
                    total_duration=1.44,
                    mixed_wav=wav_path,
                    out_mp4=out_mp4,
                    voice_env=[0.4] * 45,
                    preview_dir=tmp_path / "out",
                )
            self.assertTrue(out_mp4.exists() and out_mp4.stat().st_size > 10_000)

            with patch("media_fetcher._fetch_openverse_cc0", return_value=None):
                prop_path, credit = resolve_scene_image({"visual": "cricket_ipl", "headline": "THREE MASSIVE IPL UPDATES"}, tmp_path)
                self.assertIsNotNone(prop_path)
                self.assertEqual(prop_path.name, "cricket_ipl.png")
                self.assertEqual(credit, "")

                # Topic-first matching: schedule story shouldn't show economy stock chart even if LLM picked economy_chart
                sched_path, _ = resolve_scene_image(
                    {"visual": "economy_chart", "tag": "SCHEDULE", "headline": "IPL 2027 DATES MARCH 27"},
                    tmp_path,
                )
                self.assertIsNotNone(sched_path)
                self.assertEqual(sched_path.name, "calendar_schedule.png")

                # Interactive counter keeps its animated counter ring rather than static prop
                cnt_path, _ = resolve_scene_image({"visual": "counter", "headline": "28 CRORE BID"}, tmp_path)
                self.assertIsNone(cnt_path)

    def test_free_llm_fallback_and_language_switch(self) -> None:
        def fail_one(_prompt: str) -> str:
            raise RuntimeError("rate limit 429")

        def ok_openrouter(_prompt: str) -> str:
            return json.dumps(SAMPLE_DIGEST_STORY)

        with patch.object(
            llm_brain,
            "PROVIDERS",
            [("Gemini Free", fail_one), ("Groq Free", fail_one), ("OpenRouter Free", ok_openrouter)],
        ):
            story, provider = llm_brain.pick_and_write_story(SAMPLE_CANDIDATES, handle="@testbrand", language="hi")
            self.assertEqual(provider, "OpenRouter Free")
            self.assertEqual(story["language"], "hi")
            self.assertEqual(story["handle"], "@testbrand")
            verify_story(story)

            # Verify partial LLM fact_checks (only 1 for 3-story digest) gets topped up cleanly
            partial_story = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
            partial_story["verification"]["fact_checks"] = partial_story["verification"]["fact_checks"][:1]
            three_cands = {
                "corroborated_stories": [
                    SAMPLE_CANDIDATES["corroborated_stories"][0],
                    {"headline": "Story Two Verified", "category": "India", "sources": [{"source": "The Hindu", "link": "https://thehindu.com/2"}, {"source": "BBC", "link": "https://bbc.co.uk/2"}]},
                    {"headline": "Story Three Verified", "category": "Geopolitics", "sources": [{"source": "Indian Express", "link": "https://indianexpress.com/3"}, {"source": "BBC", "link": "https://bbc.co.uk/3"}]},
                ]
            }
            sanitized = llm_brain._sanitize_story(partial_story, handle="@testbrand", chosen_candidates=three_cands["corroborated_stories"])
            self.assertGreaterEqual(len(sanitized["verification"]["fact_checks"]), 3)
            verify_story(sanitized)

            # Verify JSON trailing-comma repair + per-provider retry on first bad response
            calls = {"n": 0}

            def flaky_gemini(_prompt: str) -> str:
                calls["n"] += 1
                if calls["n"] == 1:
                    return "{bad json"
                return '{"title": "OK", "scenes": [],}'

            with patch.object(llm_brain, "PROVIDERS", [("Gemini Free", flaky_gemini)]):
                parsed, prov = llm_brain.call_free_llm_json("test")
                self.assertEqual(prov, "Gemini Free")
                self.assertEqual(parsed["title"], "OK")
                self.assertEqual(calls["n"], 2)

    def test_bot_chat_routing_and_digest_history_logging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            story_path = tmp_path / "story.json"
            video_path = tmp_path / "reel.mp4"
            history_path = tmp_path / "history.json"
            cand_path = tmp_path / "candidates.json"

            seven_cands = {
                "corroborated_count": 7,
                "corroborated_stories": [
                    {
                        "headline": f"Verified Headline {i}",
                        "category": "India" if i % 2 else "Cricket/IPL",
                        "source_count": 2,
                        "min_age_hours": 1.0,
                        "weight_score": 90.0 - i,
                        "sources": [
                            {"source": "ESPNcricinfo", "title": f"H{i}", "link": f"https://espncricinfo.com/{i}"},
                            {"source": "The Hindu", "title": f"H{i}", "link": f"https://thehindu.com/{i}"},
                        ],
                    }
                    for i in range(1, 8)
                ],
            }
            cand_path.write_text(json.dumps(seven_cands), encoding="utf-8")

            five_digest = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
            five_digest["story_titles"] = [f"Verified Headline {i}" for i in (1, 3, 5, 6, 7)]
            five_digest["verification"]["fact_checks"] = [
                {"claim": f"Claim {i}", "confirmed_by": "ESPNcricinfo & The Hindu"} for i in range(1, 6)
            ]

            notes: list[str] = []
            captured_selected: list[list[dict]] = []
            bot = BotController(tg=None, chat_id="")
            bot._notify = lambda text, reply_markup=None: notes.append(text)  # type: ignore[method-assign]

            def fake_pick(**kwargs):
                if kwargs.get("selected_candidates"):
                    captured_selected.append(kwargs["selected_candidates"])
                return five_digest, "Gemini Free"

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
                patch("telegram_bot.fetch_verified_candidates", return_value=seven_cands),
                patch("telegram_bot.pick_and_write_story", side_effect=fake_pick),
                patch("telegram_bot.revise_story", return_value=(five_digest, "Groq Free")),
                patch("telegram_bot.render_verified_story", side_effect=fake_render),
            ):
                # 1) /new opens multi-select checklist without rendering yet
                bot.handle_chat_command("/new")
                self.assertEqual(len(bot.pending_pool), 7)
                self.assertFalse(video_path.exists())

                # 2) Selecting fewer than 5 stories blocks generation and asks for more
                bot.handle_chat_command("1 2 3")
                self.assertFalse(video_path.exists())
                self.assertTrue(any("Pick at least 2 more" in n for n in notes))

                # 3) Selecting 5 stories triggers generation using those exact 5 items
                bot.handle_chat_command("1 3 5 6 7")
                self.assertTrue(video_path.exists())
                self.assertEqual([c["headline"] for c in captured_selected[0]], five_digest["story_titles"])

                # 4) Background chat rewrite works cleanly
                bot.run_in_background(bot.handle_chat_command, "translate to hindi")
                for _ in range(40):
                    if not bot.busy:
                        break
                    time.sleep(0.05)
                self.assertFalse(bot.busy)
                bot.handle_chat_command("post")

            hist = HistoryStore(history_path)
            self.assertEqual(len(hist.entries), 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
