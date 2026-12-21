"""Automated unit tests for V2 pipeline (digest, safety gate, multi-language, ASS captions, studio render)."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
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

from PIL import Image

import llm_brain  # noqa: E402
from ass_captions import FONT_BY_LANG, build_ass_file  # noqa: E402
from audio_engine import SAMPLE_RATE, SceneAudio, WordTiming, _synthesize_scene, resolve_scene_voice  # noqa: E402
from fetch_news import load_configured_topics, parse_topics_text  # noqa: E402
from history_store import HistoryStore  # noqa: E402
from media_fetcher import (  # noqa: E402
    _build_safe_ai_prompt,
    is_video_asset,
    pick_best_image_with_vision,
    resolve_scene_image,
    resolve_unique_scene_image,
)
from publishers.manager import publish_all  # noqa: E402
from publishers.meta_publisher import publish_facebook_reel, publish_instagram_reel  # noqa: E402
from publishers.youtube_publisher import publish_youtube_short  # noqa: E402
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
            self.assertIn(FONT_BY_LANG["hi"], ass_txt)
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

    def test_v4_llm_media_mode_and_vision_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 1) media_mode="studio_prop" skips external stock calls completely and loads exact LLM prop
            with patch("media_fetcher._fetch_openverse_cc0") as mock_ov:
                img_path, credit = resolve_scene_image(
                    {
                        "visual": "alert_plane",
                        "media_mode": "studio_prop",
                        "prop": "aviation_flight.png",
                        "headline": "DGCA NEW FLIGHT RULES",
                    },
                    tmp_path,
                )
                mock_ov.assert_not_called()
                self.assertIsNotNone(img_path)
                self.assertEqual(img_path.name, "aviation_flight.png")
                self.assertEqual(credit, "")

            # 2) Vision gate selects Gemini-approved index (2) cleanly and rejects mismatches (-1)
            buf = io.BytesIO()
            Image.new("RGB", (64, 64), (10, 80, 160)).save(buf, format="JPEG")
            fake_jpeg = buf.getvalue()
            cands = [
                {"thumb_url": "https://ex/0.jpg", "full_url": "https://ex/0f.jpg", "title": "Bad 0", "license": "cc0"},
                {"thumb_url": "https://ex/1.jpg", "full_url": "https://ex/1f.jpg", "title": "Bad 1", "license": "cc0"},
                {"thumb_url": "https://ex/2.jpg", "full_url": "https://ex/2f.jpg", "title": "Match 2", "license": "cc0"},
            ]
            with (
                patch("media_fetcher._download_thumb_jpeg", return_value=fake_jpeg),
                patch("media_fetcher._call_gemini_vision_pick", return_value=2),
            ):
                picked = pick_best_image_with_vision({"headline": "ROCKET LAUNCH"}, cands)
                self.assertIsNotNone(picked)
                self.assertEqual(picked["title"], "Match 2")

            with (
                patch("media_fetcher._download_thumb_jpeg", return_value=fake_jpeg),
                patch("media_fetcher._call_gemini_vision_pick", return_value=-1),
            ):
                rejected = pick_best_image_with_vision({"headline": "ROCKET LAUNCH"}, cands)
                self.assertIsNone(rejected)

            # 3) _sanitize_story normalizes interactive visuals & preserves explicit studio_prop + prop
            st = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
            st["scenes"][0]["media_mode"] = "studio_prop"
            st["scenes"][0]["prop"] = "cricket_ipl.png"
            st["scenes"][1]["visual"] = "counter"
            st["scenes"][1]["media_mode"] = "openverse_cc0"
            san = llm_brain._sanitize_story(st, handle="@testbrand")
            self.assertEqual(san["scenes"][0]["media_mode"], "studio_prop")
            self.assertEqual(san["scenes"][0]["prop"], "cricket_ipl.png")
            self.assertEqual(san["scenes"][1]["media_mode"], "interactive")

    def test_v4_generic_ai_images_and_multi_llm_vision_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 1) Prompt sanitizer strips person/brand terms & enforces anti-face/anti-logo constraints
            safe_p = _build_safe_ai_prompt(
                {
                    "tag": "CRICKET",
                    "headline": "STADIUM UPDATE",
                    "ai_image_prompt": "Virat Kohli portrait with BCCI logo at cricket stadium night",
                }
            )
            low_p = safe_p.lower()
            self.assertNotIn("kohli", low_p)
            self.assertNotIn("bcci", low_p)
            self.assertIn("cricket stadium night", low_p)
            self.assertIn("no people, no human faces, no logos, no text", low_p)

            # 2) Multi-LLM Vision fallback: Gemini None (429/outage) -> OpenRouter Vision picks index 1
            buf = io.BytesIO()
            Image.new("RGB", (64, 64), (20, 40, 90)).save(buf, format="JPEG")
            fake_jpeg = buf.getvalue()
            cands = [
                {"thumb_url": "https://ex/0.jpg", "full_url": "https://ex/0f.jpg", "title": "Off-topic", "license": "cc0"},
                {"thumb_url": "https://ex/1.jpg", "full_url": "https://ex/1f.jpg", "title": "Rocket Orbit", "license": "cc0"},
            ]
            with (
                patch("media_fetcher._download_thumb_jpeg", return_value=fake_jpeg),
                patch("media_fetcher._call_gemini_vision_pick", return_value=None),
                patch("media_fetcher._call_openrouter_vision_pick", return_value=1),
            ):
                picked = pick_best_image_with_vision({"headline": "ISRO SATELLITE"}, cands)
                self.assertIsNotNone(picked)
                self.assertEqual(picked["title"], "Rocket Orbit")

            # 3) ai_generic chain: Pollinations fail -> Cloudflare FLUX -> Vision approve -> "Visual: AI Studio"
            def fake_cf(_prompt: str, dest: Path) -> Path:
                dest.parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (512, 512), (18, 34, 68)).save(dest, format="JPEG")
                return dest

            with (
                patch("media_fetcher._generate_pollinations_image", return_value=None),
                patch("media_fetcher._generate_cloudflare_flux_image", side_effect=fake_cf),
                patch("media_fetcher._call_vision_pick", return_value=0),
            ):
                ai_path, label = resolve_scene_image(
                    {
                        "visual": "geo_globe",
                        "media_mode": "ai_generic",
                        "prop": "science_space.png",
                        "headline": "NEW ORBITAL SATELLITE",
                        "ai_image_prompt": "orbital weather satellite above blue earth",
                    },
                    tmp_path / "run_ok",
                )
                self.assertIsNotNone(ai_path)
                self.assertTrue(ai_path.name.startswith("ai_gen_"))
                self.assertEqual(label, "Visual: AI Studio")

            # 4) Vision rejecting AI image (-1) drops it and falls back cleanly to matched 3D studio prop
            with (
                patch("media_fetcher._generate_pollinations_image", side_effect=fake_cf),
                patch("media_fetcher._call_vision_pick", return_value=-1),
            ):
                prop_path, label2 = resolve_scene_image(
                    {
                        "visual": "geo_globe",
                        "media_mode": "ai_generic",
                        "prop": "science_space.png",
                        "headline": "ORBITAL LAUNCH DELAYED",
                        "ai_image_prompt": "rocket launch pad evening sky",
                    },
                    tmp_path / "run_rej",
                )
                self.assertIsNotNone(prop_path)
                self.assertEqual(prop_path.name, "science_space.png")
                self.assertEqual(label2, "")

    def test_tts_timeout_falls_back_cleanly(self) -> None:
        async def stalled_stream(*_args, **_kwargs):
            await asyncio.sleep(5.0)
            return b"", []

        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "scene_00.mp3"
            with (
                patch("audio_engine._stream_edge_tts", side_effect=stalled_stream),
                patch("audio_engine.platform.system", return_value="Windows"),
                patch("audio_engine._sapi_fallback_wav", return_value=[WordTiming("hi", 0.0, 0.2)]) as mock_sapi,
            ):
                words = asyncio.run(
                    _synthesize_scene("Hello world", "en-IN-NeerjaNeural", "+5%", out_file, attempt_timeout=0.05)
                )
                mock_sapi.assert_called_once()
                self.assertEqual(len(words), 1)
            with (
                patch("audio_engine._stream_edge_tts", side_effect=stalled_stream),
                patch("audio_engine.platform.system", return_value="Linux"),
            ):
                with self.assertRaises(RuntimeError):
                    asyncio.run(
                        _synthesize_scene("Hello world", "en-IN-NeerjaNeural", "+5%", out_file, attempt_timeout=0.02)
                    )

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

            state_path = tmp_path / "bot_state.json"
            with (
                patch("telegram_bot.STATE_PATH", state_path),
                patch("telegram_bot.STORY_PATH", story_path),
                patch("telegram_bot.VIDEO_PATH", video_path),
                patch("telegram_bot.HISTORY_PATH", history_path),
                patch("telegram_bot.CANDIDATES_PATH", cand_path),
                patch("telegram_bot.fetch_verified_candidates", return_value=seven_cands),
                patch("telegram_bot.pick_and_write_story", side_effect=fake_pick),
                patch("telegram_bot.revise_story", return_value=(five_digest, "Groq Free")),
                patch("telegram_bot.render_verified_story", side_effect=fake_render),
                patch("telegram_bot.publish_all", return_value={"youtube": "PUBLISHED (https://youtube.com/shorts/mock1)"}),
            ):
                # 1) /new opens Step 1 topic picker first (no video yet)
                bot.handle_chat_command("/new")
                self.assertEqual(bot.input_stage, "topics")
                self.assertGreaterEqual(len(bot.topic_choices), 5)
                self.assertFalse(video_path.exists())

                # 2) Comma-separated topic numbers (e.g. '1, 3, 5') advance to Step 2 news list
                bot.handle_chat_command("1, 3, 5")
                self.assertEqual(bot.input_stage, "news")
                self.assertEqual(len(bot.pending_pool), 7)
                self.assertFalse(video_path.exists())

                # 3) Selecting fewer than 5 stories blocks generation and asks for 5 comma-separated numbers
                bot.handle_chat_command("1, 2, 3")
                self.assertFalse(video_path.exists())
                self.assertTrue(any("You picked 3/5 stories" in n for n in notes))

                # 4) Selecting 5 comma-separated stories triggers generation using those exact 5 items
                bot.handle_chat_command("1, 3, 5, 6, 7")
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

    def test_custom_topics_timeout_fallback_and_unique_visuals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_path = tmp_path / "bot_state.json"
            story_path = tmp_path / "story.json"
            video_path = tmp_path / "reel.mp4"
            history_path = tmp_path / "history.json"
            cand_path = tmp_path / "candidates.json"

            # 1) Unique visuals per video: two cricket scenes must NOT return the same file twice
            used_paths: set[str] = set()
            sc1 = {"visual": "cricket_ipl", "media_mode": "studio_prop", "prop": "cricket_ipl.png", "headline": "IPL AUCTION RECORD"}
            sc2 = {"visual": "cricket_ipl", "media_mode": "studio_prop", "prop": "cricket_ipl.png", "headline": "LIVINGSTONE RETIRES"}
            with patch("media_fetcher._fetch_openverse_cc0", return_value=None):
                p1, _ = resolve_unique_scene_image(sc1, tmp_path, used_paths)
                p2, _ = resolve_unique_scene_image(sc2, tmp_path, used_paths)
                self.assertIsNotNone(p1)
                self.assertEqual(p1.name, "cricket_ipl.png")
                self.assertTrue(p2 is None or p2.resolve() != p1.resolve())

            # 2) Topic parsing & /topics command persistence + 30-min auto-default timer callback
            self.assertEqual(parse_topics_text("gold, share market, ipl, olympics"), ["gold", "share market", "ipl", "olympics"])

            six_cands = {
                "corroborated_count": 6,
                "corroborated_stories": [
                    {
                        "headline": f"Gold & Market Story {i}",
                        "category": "Tech/Business",
                        "matched_topics": ["gold", "share market"],
                        "source_count": 2,
                        "min_age_hours": 1.0,
                        "weight_score": 95.0 - i,
                        "sources": [
                            {"source": "ET Markets", "title": f"M{i}", "link": f"https://economictimes.indiatimes.com/{i}"},
                            {"source": "LiveMint", "title": f"L{i}", "link": f"https://livemint.com/{i}"},
                        ],
                    }
                    for i in range(1, 7)
                ],
            }
            five_digest = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
            five_digest["story_titles"] = [f"Gold & Market Story {i}" for i in range(1, 6)]
            five_digest["verification"]["fact_checks"] = [
                {"claim": f"Fact {i}", "confirmed_by": "ET Markets & LiveMint"} for i in range(1, 6)
            ]

            notes: list[str] = []
            with (
                patch("telegram_bot.STATE_PATH", state_path),
                patch("telegram_bot.STORY_PATH", story_path),
                patch("telegram_bot.VIDEO_PATH", video_path),
                patch("telegram_bot.HISTORY_PATH", history_path),
                patch("telegram_bot.CANDIDATES_PATH", cand_path),
                patch("telegram_bot.fetch_verified_candidates", return_value=six_cands),
                patch("telegram_bot.pick_and_write_story", return_value=(five_digest, "Gemini Free")),
                patch("telegram_bot.render_verified_story", side_effect=lambda st, progress_cb=None: (video_path.write_bytes(b"mp4"), ["OK"])[1]),
            ):
                bot = BotController(tg=None, chat_id="")
                bot._notify = lambda text, reply_markup=None: notes.append(text)  # type: ignore[method-assign]
                bot.handle_chat_command("/topics gold, share market, ipl, olympics")
                self.assertEqual(load_configured_topics(state_path), ["gold", "share market", "ipl", "olympics"])
                self.assertEqual(len(bot.pending_pool), 6)
                self.assertFalse(video_path.exists())

                # Simulate 30-min selection timeout firing without manual user pick
                token = bot._menu_token
                bot._auto_generate_from_pending(token)
                self.assertTrue(video_path.exists())
                self.assertTrue(any("auto-picking top 5 stories" in n for n in notes))

    def test_phase2_publishers_youtube_instagram_facebook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mp4 = tmp_path / "reel.mp4"
            mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
            tok_file = tmp_path / "youtube_token.json"
            tok_file.write_text(
                json.dumps({"client_id": "cid", "client_secret": "csec", "refresh_token": "rtok"}),
                encoding="utf-8",
            )

            class _FakeResp:
                def __init__(self, body: dict, headers: dict | None = None) -> None:
                    self._body = json.dumps(body).encode("utf-8")
                    self.headers = headers or {}

                def read(self) -> bytes:
                    return self._body

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            # 1) YouTube Shorts OAuth refresh + resumable init + PUT upload
            def fake_yt_urlopen(req, timeout=20):
                url = req.full_url if hasattr(req, "full_url") else str(req)
                if "oauth2.googleapis.com" in url:
                    return _FakeResp({"access_token": "yt_acc_123"})
                if "upload/youtube/v3/videos" in url:
                    return _FakeResp({}, headers={"Location": "https://upload.yt.example/session1"})
                if "upload.yt.example" in url:
                    return _FakeResp({"id": "ytShort99", "status": {"privacyStatus": "public"}})
                raise AssertionError(f"Unexpected YT URL: {url}")

            with patch("urllib.request.urlopen", side_effect=fake_yt_urlopen):
                yt_res = publish_youtube_short(mp4, SAMPLE_DIGEST_STORY, token_path=tok_file)
                self.assertEqual(yt_res, "PUBLISHED (https://youtube.com/shorts/ytShort99 | privacy=public)")

            # 2) Instagram Reels resumable flow
            with (
                patch(
                    "publishers.meta_publisher._post_form",
                    side_effect=[
                        {"id": "cont_1", "uri": "https://rupload.facebook.com/ig/1"},
                        {"id": "ig_pub_1"},
                    ],
                ),
                patch("publishers.meta_publisher._upload_binary_rupload", return_value={"success": True}),
                patch("publishers.meta_publisher._get_json", return_value={"status_code": "FINISHED"}),
            ):
                ig_res = publish_instagram_reel(mp4, "Test caption", "17841400", "tok", poll_interval=0.0)
                self.assertEqual(ig_res, "PUBLISHED (ig_media_id=ig_pub_1)")

            # 2b) Instagram Reels survives rupload HTTP 400 ProcessingFailedError timeout when container finishes async
            with (
                patch(
                    "publishers.meta_publisher._post_form",
                    side_effect=[
                        {"id": "cont_2", "uri": "https://rupload.facebook.com/ig/2"},
                        {"id": "ig_pub_2"},
                    ],
                ),
                patch(
                    "publishers.meta_publisher._upload_binary_rupload",
                    side_effect=RuntimeError('Meta rupload binary failed HTTP 400: {"debug_info":{"type":"ProcessingFailedError"}}'),
                ),
                patch(
                    "publishers.meta_publisher._get_json",
                    side_effect=[{"status_code": "IN_PROGRESS"}, {"status_code": "FINISHED"}],
                ),
            ):
                ig_res2 = publish_instagram_reel(mp4, "Test caption", "17841400", "tok", poll_interval=0.0)
                self.assertEqual(ig_res2, "PUBLISHED (ig_media_id=ig_pub_2)")

            # 2c) _upload_binary_rupload sends sequential offset chunks cleanly
            from publishers.meta_publisher import _upload_binary_rupload

            offsets: List[str] = []

            def fake_chunk_open(req, timeout=120):
                offsets.append(req.headers.get("Offset") or req.headers.get("offset"))
                if len(offsets) == 1:
                    return _FakeResp({"debug_info": {"retriable": True, "type": "PartialRequestError"}})
                return _FakeResp({"success": True})

            with patch("urllib.request.urlopen", side_effect=fake_chunk_open):
                chunk_res = _upload_binary_rupload("https://rupload.facebook.com/ig/3", b"x" * 10, "tok", chunk_size=6)
                self.assertEqual(offsets, ["0", "6"])
                self.assertTrue(chunk_res["success"])

            # 3) Facebook Page Reels resumable flow
            with (
                patch("publishers.meta_publisher._resolve_fb_page_token", return_value="page_tok"),
                patch(
                    "publishers.meta_publisher._post_form",
                    side_effect=[
                        {"video_id": "fb_vid_1", "upload_url": "https://rupload.facebook.com/fb/1"},
                        {"success": True},
                    ],
                ),
                patch("publishers.meta_publisher._upload_binary_rupload", return_value={"success": True}),
            ):
                fb_res = publish_facebook_reel(mp4, "Test caption", "998877", "user_tok")
                self.assertEqual(fb_res, "PUBLISHED (fb_video_id=fb_vid_1)")

            # 4) Manager isolates failures cleanly (IG error must not stop FB/YT)
            with (
                patch.dict(os.environ, {"META_ACCESS_TOKEN": "tok", "IG_USER_ID": "11", "FB_PAGE_ID": "22"}),
                patch("publishers.manager.publish_instagram_reel", side_effect=RuntimeError("token expired")),
                patch("publishers.manager.publish_facebook_reel", return_value="PUBLISHED (fb_video_id=fb_vid_1)"),
                patch("publishers.manager.publish_youtube_short", return_value="PUBLISHED (https://youtube.com/shorts/ytShort99 | privacy=public)"),
            ):
                all_res = publish_all(mp4, SAMPLE_DIGEST_STORY)
                self.assertTrue(all_res["instagram"].startswith("FAILED"))
                self.assertTrue(all_res["facebook"].startswith("PUBLISHED"))
                self.assertTrue(all_res["youtube"].startswith("PUBLISHED"))

    def test_option_a_video_clips_and_kinetic_motion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_vid = tmp_path / "nasa_demo.mp4"
            fake_vid.write_bytes(b"\x00" * 12000)
            self.assertTrue(is_video_asset(fake_vid))
            self.assertFalse(is_video_asset(Path("assets/props/cricket_ipl.png")))

            # Verify media_mode="video_clip" prioritizes public-domain video clip before fallback props
            with patch("media_fetcher._fetch_public_video_clip", return_value=(fake_vid, "Video: NASA")):
                p, c = resolve_scene_image(
                    {"visual": "geo_globe", "media_mode": "video_clip", "prop": "science_space.png", "headline": "ISRO SATELLITE"},
                    tmp_path,
                )
                self.assertEqual(p, fake_vid)
                self.assertEqual(c, "Video: NASA")

            # Verify kinetic renderer works cleanly with decoded B-roll frames list
            wav_path = tmp_path / "a.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(SAMPLE_RATE)
                wf.writeframes(np.zeros(SAMPLE_RATE, dtype=np.int16).tobytes())
            broll_frames = [Image.new("RGB", (800, 380), (10 + i * 20, 60, 140)) for i in range(4)]
            st = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
            st["scenes"] = st["scenes"][:2]
            sas = [SceneAudio(0, 0.0, 0.5, [WordTiming("one", 0.05, 0.3)]), SceneAudio(1, 0.5, 0.5, [WordTiming("two", 0.55, 0.8)])]
            out_mp4 = tmp_path / "kinetic.mp4"
            with (
                patch("renderer.resolve_scene_image", return_value=(fake_vid, "Video: NASA")),
                patch("renderer._load_video_clip_frames", return_value=broll_frames),
            ):
                render_video(st, sas, 1.0, wav_path, out_mp4, voice_env=[0.6] * 35)
            self.assertTrue(out_mp4.exists() and out_mp4.stat().st_size > 10_000)

    def test_poll_includes_all_stories_and_renders_5_plus(self) -> None:
        from llm_brain import _sanitize_story
        from renderer import _draw_visual, _load_font
        from PIL import ImageDraw

        # Simulate a 5-story digest where LLM mistakenly output only 3 poll_options
        raw_story = {
            "title": "Top 5 Today",
            "story_titles": [
                "Gold Drops 3%",
                "India AI Boom",
                "UK Trade Talks",
                "IPL Auction Fever",
                "ISRO Launch Set",
            ],
            "scenes": [
                {"tag": "HOOK", "headline": "5 BIG UPDATES", "narration": "Five stories.", "visual": "question_cta"},
                {"tag": "MARKETS", "headline": "GOLD FALLS 3%", "narration": "Gold dipped.", "visual": "economy_chart"},
                {"tag": "TECH", "headline": "INDIA AI BOOM", "narration": "AI grew.", "visual": "cloud_error"},
                {"tag": "WORLD", "headline": "UK TRADE DEALS", "narration": "Talks open.", "visual": "geo_globe"},
                {"tag": "IPL", "headline": "AUCTION RECORDS", "narration": "IPL teams bid.", "visual": "cricket_ipl"},
                {"tag": "SPACE", "headline": "ISRO ROCKET SET", "narration": "Rocket ready.", "visual": "india_hubs"},
                {
                    "tag": "POLL",
                    "headline": "COMMENT YOUR PICK!",
                    "subtext": "Like & Subscribe",
                    "narration": "Comment 1 to 5 and hit like and subscribe.",
                    "visual": "interactive_poll",
                    "poll_options": [
                        {"key": "1", "label": "Gold Fall", "pct": 40},
                        {"key": "2", "label": "AI Boom", "pct": 35},
                        {"key": "3", "label": "Trade Deals", "pct": 25},
                    ],
                },
            ],
        }
        cleaned = _sanitize_story(raw_story, handle="@test")
        poll_scene = cleaned["scenes"][-1]
        self.assertEqual(len(poll_scene["poll_options"]), 5)
        self.assertEqual([o["key"] for o in poll_scene["poll_options"]], ["1", "2", "3", "4", "5"])
        self.assertEqual(sum(o["pct"] for o in poll_scene["poll_options"]), 100)

        # Smoke-draw both 5-option (1-col) and 7-option (2-col) interactive_poll layouts
        fonts = {
            "poll": _load_font("segoeuib.ttf", 29),
            "small_bold": _load_font("segoeuib.ttf", 24),
            "stat": _load_font("segoeuib.ttf", 90),
            "badge": _load_font("segoeuib.ttf", 34),
        }
        for count in (5, 7):
            img = Image.new("RGBA", (1080, 900), (12, 18, 34, 255))
            draw = ImageDraw.Draw(img)
            opts = [{"key": str(i + 1), "label": f"News Story {i + 1}", "pct": 14} for i in range(count)]
            _draw_visual(draw, "interactive_poll", 540, 250, 2.2, 4.0, (255, 69, 58), {"poll_options": opts}, fonts)

        # Verify Hindi (Indic) poll options emit PollOption ASS events and render cleanly
        from ass_captions import build_ass_file

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            hi_story = {
                "title": "आज की 5 खबरें",
                "language": "hi",
                "presenter": "fox",
                "scenes": [
                    {
                        "tag": "आपकी राय",
                        "headline": "कमेंट में बताएं!",
                        "subtext": "लाइक और सब्सक्राइब करें",
                        "narration": "अपनी पसंद कमेंट करें।",
                        "visual": "interactive_poll",
                        "media_mode": "interactive",
                        "accent": "#FF453A",
                        "poll_options": [
                            {"key": "1", "label": "सोने के दाम गिरे", "pct": 28},
                            {"key": "2", "label": "भारत AI प्रगति", "pct": 24},
                            {"key": "3", "label": "ब्रिटेन व्यापार", "pct": 19},
                            {"key": "4", "label": "आईपीएल नीलामी", "pct": 16},
                            {"key": "5", "label": "इसरो मिशन", "pct": 13},
                        ],
                    }
                ],
            }
            hi_ass = build_ass_file(
                hi_story,
                [SceneAudio(0, 0.0, 2.5, [WordTiming("कमेंट", 0.2, 0.6), WordTiming("करें", 0.7, 1.1)])],
                tmp_path / "poll_hi.ass",
                use_ass_headlines=True,
                has_presenter=True,
            )
            ass_content = hi_ass.read_text(encoding="utf-8-sig")
            self.assertIn(f"Style: PollOption,{FONT_BY_LANG['hi']}", ass_content)
            self.assertIn("सोने के दाम गिरे", ass_content)
            self.assertIn("इसरो मिशन", ass_content)

        # Verify multi-mobile comma-separated TELEGRAM_CHAT_ID broadcast
        from telegram_bot import BotController, _parse_chat_ids

        self.assertEqual(_parse_chat_ids("11111, 22222;11111"), ["11111", "22222"])
        sent_to: List[str] = []

        class _MultiTg:
            def send_message(self, cid: str, _txt: str, reply_markup=None):
                sent_to.append(cid)
                return {"result": {"message_id": 1}}

        mc = BotController(tg=_MultiTg(), chat_id="11111,22222")
        mc._notify("test multi mobile")
        self.assertEqual(sent_to, ["11111", "22222"])

        # Verify single in-place ProgressTracker message & no duplicate background spam after upload
        from telegram_bot import _ProgressTracker

        edits: List[tuple] = []
        sent_msgs: List[str] = []

        class _EditTg:
            def send_message(self, cid: str, txt: str, reply_markup=None):
                sent_msgs.append(f"{cid}:{txt}")
                return {"result": {"message_id": 99}}

            def edit_message(self, cid: str, mid: int, txt: str):
                edits.append((cid, mid, txt))

            def send_chat_action(self, _cid: str, _act: str = "upload_video"):
                return None

        ec = BotController(tg=_EditTg(), chat_id="11111,22222")
        with _ProgressTracker(ec, "1/4 Working...") as tr:
            tr.begin_upload("4/4 Uploading...")
            tr.finish("Done! Review your video below.")
        # Initial 1 message per chat, no extra "Still working in background" sends, final edit has Done!
        self.assertEqual(len(sent_msgs), 2)
        self.assertTrue(any("Done! Review your video below." in e[2] for e in edits))

    def test_v5_freshness_bunty_tech_templates_and_end_ad(self) -> None:
        from datetime import datetime, timedelta
        from fetch_news import IST, is_within_freshness_window
        from llm_brain import append_sponsor_ad_scene
        from media_fetcher import _extract_topic_query
        from renderer import DAILY_TEMPLATES, _draw_visual, _load_font, resolve_daily_template
        from PIL import ImageDraw
        import telegram_bot

        # 1) Strict freshness gate: same IST day OR day-1 <= 12h old allowed; >12h yesterday & 48h blocked
        now_ist = datetime(2026, 12, 18, 10, 0, tzinfo=IST)  # 10:00 AM Dec 18
        same_day = datetime(2026, 12, 18, 1, 0, tzinfo=IST)   # 9h ago, same day -> PASS
        prev_10h = datetime(2026, 12, 17, 23, 55, tzinfo=IST) # ~10.1h ago, day-1 <=12h -> PASS
        prev_16h = datetime(2026, 12, 17, 18, 0, tzinfo=IST)  # 16h ago, day-1 >12h -> REJECT
        self.assertTrue(is_within_freshness_window(same_day, 9.0, now_ist=now_ist))
        self.assertTrue(is_within_freshness_window(prev_10h, 10.1, now_ist=now_ist))
        self.assertFalse(is_within_freshness_window(prev_16h, 16.0, now_ist=now_ist))
        self.assertFalse(is_within_freshness_window(None, 999.0, now_ist=now_ist))

        # 2) Free Bunty voice preset resolves Indian male Edge TTS at +12%/+5Hz (+14%/+6Hz on hook)
        bunty_story = {"language": "en", "voice_mode": "bunty"}
        self.assertEqual(resolve_scene_voice(bunty_story, {}, 0), ("en-IN-PrabhatNeural", "+14%", "+6Hz"))
        self.assertEqual(resolve_scene_voice(bunty_story, {}, 1), ("en-IN-PrabhatNeural", "+12%", "+5Hz"))
        bunty_hi = {"language": "hi", "voice_mode": "bunty"}
        self.assertEqual(resolve_scene_voice(bunty_hi, {}, 1), ("hi-IN-MadhurNeural", "+12%", "+5Hz"))

        # 3) AI/Tech query variety & ai_generic fallback without Pollinations/Cloudflare tries B-roll/Openverse before props
        q_robot = _extract_topic_query({"tag": "AI", "headline": "HUMANOD ROBOT BUILT", "narration": "A humanoid robot walks."})
        self.assertEqual(q_robot, "humanoid robot technology")
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            fake_photo = tp / "tech_photo.jpg"
            Image.new("RGB", (120, 120), (30, 90, 180)).save(fake_photo, format="JPEG")
            with (
                patch("media_fetcher._fetch_ai_generic_image", return_value=None),
                patch("media_fetcher._fetch_public_video_clip", return_value=(None, "")),
                patch("media_fetcher._fetch_openverse_cc0", return_value=fake_photo),
            ):
                resolved, credit = resolve_scene_image(
                    {"visual": "cloud_error", "media_mode": "ai_generic", "prop": "tech_cloud.png", "headline": "CLOUD AI LAUNCH"},
                    tp,
                )
                self.assertEqual(resolved, fake_photo)
                self.assertEqual(credit, "Photo: Openverse CC0")

        # 4) Daily template rotation & sponsor_ad deterministic append + render smoke
        k0, _ = resolve_daily_template({}, day_index=0)
        k1, _ = resolve_daily_template({}, day_index=1)
        self.assertNotEqual(k0, k1)
        ko, _ = resolve_daily_template({"template": "gold"}, day_index=0)
        self.assertEqual(ko, "stadium_gold")
        self.assertEqual(len(DAILY_TEMPLATES), 5)

        st_ad = append_sponsor_ad_scene(
            json.loads(json.dumps(SAMPLE_DIGEST_STORY)),
            {"enabled": True, "brand": "Vibe Merch", "headline": "20% OFF TEES", "cta": "LINK IN BIO"},
        )
        self.assertEqual(st_ad["scenes"][-1]["visual"], "sponsor_ad")
        self.assertTrue(st_ad["ad_enabled"])
        fonts = {
            "badge": _load_font("segoeuib.ttf", 34),
            "poll": _load_font("segoeuib.ttf", 29),
            "small_bold": _load_font("segoeuib.ttf", 24),
            "stat": _load_font("segoeuib.ttf", 90),
        }
        img = Image.new("RGBA", (1080, 900), (14, 21, 38, 255))
        _draw_visual(ImageDraw.Draw(img), "sponsor_ad", 540, 260, 1.5, 4.0, (255, 214, 10), st_ad["scenes"][-1], fonts)

        # 5) Telegram /voice, /template, /ad input & 7-max story cap
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            with (
                patch.object(telegram_bot, "DATA_DIR", tp),
                patch.object(telegram_bot, "STATE_PATH", tp / "bot_state.json"),
                patch.object(telegram_bot, "AD_CONFIG_PATH", tp / "ad_config.json"),
                patch.object(telegram_bot, "AD_BANNER_PATH", tp / "ad_banner.jpg"),
            ):
                bot = telegram_bot.BotController(tg=None, chat_id="")
                self.assertEqual(bot.max_stories, 7)
                bot.handle_chat_command("/voice bunty")
                self.assertEqual(bot.voice_mode, "bunty")
                bot.handle_chat_command("/template gold")
                self.assertEqual(bot.template_mode, "gold")
                bot.handle_chat_command("/ad Vibe Merch | 20% OFF | Check Vibe Merch now | LINK IN BIO")
                self.assertTrue(bot.ad_config["enabled"])
                self.assertEqual(bot.ad_config["brand"], "Vibe Merch")
                bot.handle_chat_command("/ad off")
                self.assertFalse(bot.ad_config["enabled"])

                # Casual free-form ad without '|' auto-structures cleanly via LLM (or fallback)
                with patch(
                    "llm_brain.call_free_llm_json",
                    return_value=(
                        {
                            "brand": "Vibe Store",
                            "headline": "20% OFF TEES",
                            "narration": "ನಮ್ಮ Vibe Store ನಲ್ಲಿ 20% ಆಫರ್ ಪಡೆಯಿರಿ!",
                            "cta": "LINK IN BIO",
                        },
                        "Gemini Free",
                    ),
                ):
                    bot.handle_chat_command("/ad 20% off Vibe Store shirts in Kannada")
                    self.assertTrue(bot.ad_config["enabled"])
                    self.assertEqual(bot.ad_config["brand"], "Vibe Store")
                    self.assertIn("Vibe Store", bot.ad_config["narration"])

        # 6) /stop cooperative cancellation aborts render_video & background job cleanly
        import threading
        from audio_engine import JobCancelled
        from renderer import render_video

        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            wav = tp / "a.wav"
            with wave.open(str(wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(SAMPLE_RATE)
                wf.writeframes(np.zeros(SAMPLE_RATE, dtype=np.int16).tobytes())
            ev = threading.Event()
            ev.set()
            st_short = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
            st_short["scenes"] = st_short["scenes"][:1]
            out_cancelled = tp / "cancelled.mp4"
            with self.assertRaises(JobCancelled):
                render_video(
                    st_short,
                    [SceneAudio(0, 0.0, 1.0, [WordTiming("hi", 0.1, 0.4)])],
                    1.0,
                    wav,
                    out_cancelled,
                    cancel_event=ev,
                )
            self.assertFalse(out_cancelled.exists())

            stop_bot = telegram_bot.BotController(tg=None, chat_id="")
            started = threading.Event()
            unblock = threading.Event()

            def slow_job():
                started.set()
                unblock.wait(timeout=2.0)
                stop_bot._check_stopped()

            stop_bot.run_in_background(slow_job)
            self.assertTrue(started.wait(timeout=2.0))
            stop_bot.handle_chat_command("/stop")
            self.assertTrue(stop_bot.stop_job_event.is_set())
            unblock.set()

        # 7) Off-topic LLM prop guard: Mercedes/car story must never show aviation_flight.png
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            merc_scene = {
                "tag": "AUTO",
                "headline": "MERCEDES CUTS PRICES 65 LAKH",
                "subtext": "Following India-EU FTA",
                "narration": "Mercedes-Benz cut car prices following the trade deal.",
                "visual": "economy_chart",
                "media_mode": "studio_prop",
                "prop": "aviation_flight.png",
            }
            with patch("media_fetcher._fetch_openverse_cc0", return_value=None):
                picked_p, _ = resolve_scene_image(merc_scene, tp)
                self.assertIsNotNone(picked_p)
                self.assertNotEqual(picked_p.name, "aviation_flight.png")

    def test_cloud_deployment_helpers(self):
        import io
        import urllib.request
        import telegram_bot
        import app as space_app
        from publishers.youtube_publisher import load_youtube_oauth

        # 1) /health server responds 200 JSON on /health and 404 elsewhere
        ctrl = telegram_bot.BotController(tg=None, chat_id="")
        ctrl.voice_mode = "bunty"
        srv = telegram_bot._start_health_server(ctrl, 0)
        try:
            port = srv.server_address[1]
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["status"], "ok")
                self.assertEqual(data["voice"], "bunty")
        finally:
            srv.shutdown()
            srv.server_close()

        # 2) Gist sync cleanly no-ops without env vars and round-trips mocked JSON when configured
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STATE_GIST_ID", None)
            os.environ.pop("GITHUB_TOKEN", None)
            self.assertFalse(telegram_bot.sync_state_from_gist())
            self.assertFalse(telegram_bot.push_state_to_gist())

        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            mock_gist_resp = io.BytesIO(
                json.dumps(
                    {
                        "files": {
                            "bot_state.json": {"content": json.dumps({"voice_mode": "bunty"})},
                            "ad_config.json": {"content": json.dumps({"enabled": True, "brand": "TestBrand"})},
                        }
                    }
                ).encode("utf-8")
            )

            class _MockResp:
                status = 200
                def __init__(self, bio):
                    self._bio = bio
                def read(self):
                    return self._bio.read()
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    return False

            with patch.dict(os.environ, {"STATE_GIST_ID": "abc123", "GITHUB_TOKEN": "ghp_test"}):
                with patch("urllib.request.urlopen", return_value=_MockResp(mock_gist_resp)):
                    self.assertTrue(telegram_bot.sync_state_from_gist(data_dir=tp))
                self.assertEqual(json.loads((tp / "bot_state.json").read_text(encoding="utf-8"))["voice_mode"], "bunty")

                pushed_bodies = []

                def _capture_patch(req, timeout=15):
                    pushed_bodies.append(json.loads(req.data.decode("utf-8")))
                    return _MockResp(io.BytesIO(b"{}"))

                with patch("urllib.request.urlopen", side_effect=_capture_patch):
                    self.assertTrue(telegram_bot.push_state_to_gist(data_dir=tp))
                self.assertIn("bot_state.json", pushed_bodies[0]["files"])
                self.assertIn("ad_config.json", pushed_bodies[0]["files"])

        # 3) YouTube OAuth loads purely from env secrets without disk JSON files
        with tempfile.TemporaryDirectory() as tmp:
            missing_sec = Path(tmp) / "no_secrets.json"
            missing_tok = Path(tmp) / "no_token.json"
            with patch.dict(
                os.environ,
                {
                    "YT_CLIENT_ID": "cid_env",
                    "YT_CLIENT_SECRET": "csec_env",
                    "YT_REFRESH_TOKEN": "rtok_env",
                },
            ):
                creds = load_youtube_oauth(secrets_path=missing_sec, token_path=missing_tok)
                self.assertEqual(creds, ("cid_env", "csec_env", "rtok_env"))

        # 4) Gradio status markdown never leaks secret tokens & ZeroGPU hook callable
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123456:SECRET_SHOULD_NOT_APPEAR"}):
            md = space_app.build_status_markdown()
            self.assertIn("Publishing Channels", md)
            self.assertNotIn("SECRET_SHOULD_NOT_APPEAR", md)
            self.assertIn("ZeroGPU ready", space_app.gpu_probe())

    def test_step1_ig_single_rupload_selective_retry_and_funnier_rewrite(self) -> None:
        import telegram_bot
        from publishers.manager import normalize_platforms, publish_all
        from publishers.meta_publisher import publish_instagram_reel

        # 1) Instagram uses single-POST octet-stream rupload (not 512KB chunking)
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            mp4 = tp / "big_reel.mp4"
            payload_bytes = b"M" * 700_000  # > 512KB old chunk size
            mp4.write_bytes(payload_bytes)
            rupload_calls = []

            def fake_post_form(url, params, bearer=None, timeout=30):
                if url.endswith("/media"):
                    return {"id": "c_1", "uri": "https://rupload.facebook.com/ig-api-upload/c_1"}
                return {"id": "ig_999"}

            def fake_rupload(upload_uri, video_bytes, access_token, content_type="application/octet-stream", chunk_size=524_288):
                rupload_calls.append((content_type, chunk_size, len(video_bytes)))
                return {"success": True}

            with (
                patch("publishers.meta_publisher._post_form", side_effect=fake_post_form),
                patch("publishers.meta_publisher._upload_binary_rupload", side_effect=fake_rupload),
                patch("publishers.meta_publisher._get_json", return_value={"status_code": "FINISHED"}),
            ):
                res = publish_instagram_reel(mp4, "cap", "ig123", "tok123", poll_interval=0.0)
                self.assertIn("PUBLISHED (ig_media_id=ig_999)", res)
                self.assertEqual(rupload_calls, [("application/octet-stream", None, 700_000)])

            # Fast-fail when container reports ERROR after rupload ProcessingFailedError
            poll_count = 0

            def fake_get_error(_url):
                nonlocal poll_count
                poll_count += 1
                return {"status_code": "IN_PROGRESS" if poll_count == 1 else "ERROR"}

            with (
                patch("publishers.meta_publisher._post_form", side_effect=fake_post_form),
                patch("publishers.meta_publisher._upload_binary_rupload", side_effect=RuntimeError("HTTP 400 ProcessingFailedError")),
                patch("publishers.meta_publisher._get_json", side_effect=fake_get_error),
            ):
                with self.assertRaises(RuntimeError):
                    publish_instagram_reel(mp4, "cap", "ig123", "tok123", poll_interval=0.0, max_polls=35)
                self.assertEqual(poll_count, 2)

        # 2) Selective 1 / 2 / all platform publishing + Retry Failed tracking
        self.assertEqual(normalize_platforms("yt, fb"), ["youtube", "facebook"])
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            fake_vid = tp / "reel.mp4"
            fake_vid.write_bytes(b"mp4")
            with (
                patch.dict(os.environ, {"META_ACCESS_TOKEN": "m", "IG_USER_ID": "1", "FB_PAGE_ID": "2"}),
                patch("publishers.manager.publish_instagram_reel", return_value="PUBLISHED (ig_media_id=1)") as mock_ig,
                patch("publishers.manager.publish_facebook_reel", return_value="PUBLISHED (fb_video_id=2)") as mock_fb,
                patch("publishers.manager.publish_youtube_short", return_value="PUBLISHED (https://youtube.com/shorts/3)") as mock_yt,
            ):
                only_yt = publish_all(fake_vid, SAMPLE_DIGEST_STORY, platforms=["yt"])
                self.assertEqual(list(only_yt.keys()), ["youtube"])
                mock_yt.assert_called_once()
                mock_fb.assert_not_called()
                mock_ig.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            fake_story_p = tp / "story.json"
            fake_vid_p = tp / "reel.mp4"
            fake_hist_p = tp / "history.json"
            fake_story_p.write_text(json.dumps(SAMPLE_DIGEST_STORY), encoding="utf-8")
            fake_vid_p.write_bytes(b"mp4")

            sent_markups = []

            class _RetryTg:
                def send_message(self, _cid, _txt, reply_markup=None):
                    sent_markups.append(reply_markup)
                    return {"result": {"message_id": 1}}

            bot = telegram_bot.BotController(tg=_RetryTg(), chat_id="12345")
            with (
                patch.object(telegram_bot, "STORY_PATH", fake_story_p),
                patch.object(telegram_bot, "VIDEO_PATH", fake_vid_p),
                patch.object(telegram_bot, "HISTORY_PATH", fake_hist_p),
                patch("telegram_bot.publish_all") as mock_pub,
            ):
                mock_pub.return_value = {
                    "instagram": "FAILED (timeout)",
                    "facebook": "PUBLISHED (fb_video_id=11)",
                    "youtube": "PUBLISHED (yt=22)",
                }
                bot.approve_and_post()
                self.assertEqual(bot.last_failed_platforms, ["instagram"])
                self.assertIsNotNone(sent_markups[-1])
                retry_json = json.dumps(sent_markups[-1])
                self.assertIn("Retry Failed (IG)", retry_json)
                self.assertIn("Post All (IG+FB+YT)", retry_json)
                self.assertIn("YT + FB", retry_json)
                self.assertIn("Make Funnier", retry_json)

                mock_pub.return_value = {"instagram": "PUBLISHED (ig_media_id=33)"}
                bot.handle_chat_command("/retry")
                mock_pub.assert_called_with(fake_vid_p, SAMPLE_DIGEST_STORY, platforms=["instagram"])
                self.assertEqual(bot.last_failed_platforms, [])

        # 3) Make It Funnier enforces comedy rewrites and retries if LLM copies unchanged text
        unchanged = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
        funny_rewrite = json.loads(json.dumps(SAMPLE_DIGEST_STORY))
        for idx, sc in enumerate(funny_rewrite["scenes"]):
            sc["narration"] = f"Comedy roast line {idx}: wait till you hear this!"
            sc["headline"] = f"FUNNY BEAT {idx}"

        calls = []

        def fake_llm_funny(prompt: str):
            calls.append(prompt)
            if len(calls) == 1:
                return unchanged, "Gemini Free"
            return funny_rewrite, "Groq Free"

        with patch("llm_brain.call_free_llm_json", side_effect=fake_llm_funny):
            out_story, prov = llm_brain.revise_story(
                SAMPLE_DIGEST_STORY,
                "make every scene funnier with punchy comedy reactions",
                SAMPLE_CANDIDATES,
            )
            self.assertEqual(len(calls), 2)
            self.assertIn("CRITICAL REJECTION", calls[1])
            self.assertEqual(prov, "Groq Free")
            self.assertEqual(out_story["rate"], "+10%")
            self.assertIn(out_story["scenes"][0]["mood"], ("smirk", "shock"))
            self.assertIn(out_story["scenes"][0]["sfx"], ("boing", "pop"))

    def test_llm_news_quality_gate_and_min_20_selection(self) -> None:
        import telegram_bot
        from fetch_news import is_seo_boilerplate
        from llm_brain import filter_quality_news_with_llm

        # 1) Pre-filter blocks SEO boilerplate while preserving real breaking gold news
        self.assertTrue(is_seo_boilerplate("Today's Gold Rates Check Your City: 18, 22 & 24 carat prices updated"))
        self.assertTrue(is_seo_boilerplate("Gold & Silver 2026 Looking Ahead"))
        self.assertFalse(is_seo_boilerplate("Gold plunges Rs 2,500 per 10g after US Fed signals fewer rate cuts"))

        # 2) LLM reviewer rejects incomplete headlines like "check this below" and keeps 22 real stories
        mixed_pool = [
            {
                "headline": "Top stocks to watch today: check this below before market opens",
                "category": "Tech/Business",
                "source_count": 5,
                "min_age_hours": 1.0,
                "weight_score": 140.0,
                "sources": [{"source": "Mint", "title": "t", "summary": "Check full list below", "link": "https://a.com"}],
            }
        ] + [
            {
                "headline": f"ISRO & RBI announce concrete milestone #{i} with Rs {100 + i} crore outlay",
                "category": "India" if i % 2 == 0 else "Tech/Business",
                "source_count": 4,
                "min_age_hours": 2.0,
                "weight_score": 120.0 - i,
                "sources": [{"source": "The Hindu", "title": f"S{i}", "summary": f"Full policy details #{i}.", "link": f"https://b.com/{i}"}],
            }
            for i in range(1, 24)
        ]

        keep_all_real = list(range(1, len(mixed_pool)))
        with patch(
            "llm_brain.call_free_llm_json",
            return_value=({"keep_indices": keep_all_real, "rejected": [{"index": 0, "reason": "incomplete"}]}, "Gemini Free"),
        ):
            reviewed = filter_quality_news_with_llm(mixed_pool, min_keep=20)
            self.assertGreaterEqual(len(reviewed), 20)
            self.assertFalse(any("check this below" in s["headline"].lower() for s in reviewed))

        # 3) present_news_menu displays >= 20 LLM-reviewed stories cleanly (chunked safely if > 3600 chars)
        long_cands = {
            "corroborated_count": len(mixed_pool),
            "corroborated_stories": mixed_pool,
            "configured_topics": ["India", "Tech/Business"],
        }
        sent_msgs = []
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            bot = telegram_bot.BotController(tg=None, chat_id="")
            bot._notify = lambda text, reply_markup=None: (sent_msgs.append((text, reply_markup)), 1)[1]  # type: ignore[method-assign]
            with (
                patch.object(telegram_bot, "CANDIDATES_PATH", tp / "cands.json"),
                patch.object(telegram_bot, "HISTORY_PATH", tp / "hist.json"),
                patch.object(telegram_bot, "STATE_PATH", tp / "state.json"),
                patch("telegram_bot.fetch_verified_candidates", return_value=long_cands),
                patch("telegram_bot.filter_quality_news_with_llm", return_value=mixed_pool[1:23]),
            ):
                bot.present_news_menu(language="en")
                self.assertEqual(len(bot.pending_pool), 22)
                self.assertTrue(all(len(msg) <= 4096 for msg, _ in sent_msgs))
                self.assertIsNotNone(sent_msgs[-1][1])  # selection keyboard on final message

    def test_gemini_tts_max2_voices_and_regional_fallback(self) -> None:
        import telegram_bot
        from llm_brain import _sanitize_gemini_voices

        # 1) LLM voice choices capped strictly at <= 2 allowed Gemini voices
        self.assertEqual(_sanitize_gemini_voices(["puck", "kore", "elio", "invalid_voice"]), ["Puck", "Kore"])
        self.assertEqual(_sanitize_gemini_voices([]), ["Elio", "Cleo"])

        # 2) English uses Gemini pair; regional Kannada defaults to native Edge TTS
        en_story = {"language": "en", "voice_mode": "gemini", "gemini_voices": ["Elio", "Cleo"]}
        v0, _, _ = resolve_scene_voice(en_story, {"host": 0}, 0)
        v1, _, _ = resolve_scene_voice(en_story, {"host": 1}, 1)
        self.assertEqual(v0, "gemini:Elio")
        self.assertEqual(v1, "gemini:Cleo")

        kn_story = {"language": "kn", "voice_mode": "gemini", "gemini_voices": ["Elio", "Cleo"]}
        kv0, _, _ = resolve_scene_voice(kn_story, {"host": 0}, 0)
        kv1, _, _ = resolve_scene_voice(kn_story, {"host": 1}, 1)
        self.assertEqual(kv0, "kn-IN-GaganNeural")
        self.assertEqual(kv1, "kn-IN-SapnaNeural")

        # 3) Gemini TTS errors cleanly fall back to Edge TTS without breaking synthesis
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            out_p = tp / "g_fallback.mp3"
            with (
                patch("audio_engine._synthesize_gemini_tts_sync", side_effect=RuntimeError("429 quota")),
                patch("audio_engine._stream_edge_tts", return_value=(b"mp3data", [WordTiming("hi", 0.0, 0.2)])) as mock_edge,
            ):
                words = asyncio.run(_synthesize_scene("Hello news", "gemini:Elio", "+5%", out_p, language="en"))
                mock_edge.assert_called_once()
                self.assertEqual(len(words), 1)

            # 4) /voice gemini updates controller state cleanly
            bot = telegram_bot.BotController(tg=None, chat_id="")
            with patch.object(telegram_bot, "STATE_PATH", tp / "bot_state.json"):
                bot.handle_chat_command("/voice gemini")
                self.assertEqual(bot.voice_mode, "gemini")


if __name__ == "__main__":
    unittest.main(verbosity=2)
