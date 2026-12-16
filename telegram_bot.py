"""Telegram man-in-the-loop approval bot with 11 AM & 7 PM IST scheduler."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from audio_engine import build_audio_track
from fetch_news import fetch_verified_candidates
from history_store import HistoryStore
from llm_brain import pick_and_write_story, revise_story
from publishers.manager import publish_all
from renderer import render_video
from verify_story import VerificationError, verify_story, write_verification_report

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "output"
HISTORY_PATH = DATA_DIR / "history.json"
CANDIDATES_PATH = OUTPUT_DIR / "news_candidates.json"
STORY_PATH = BASE_DIR / "story.json"
VIDEO_PATH = OUTPUT_DIR / "reel.mp4"
REPORT_PATH = OUTPUT_DIR / "verification_report.txt"
CAPTION_PATH = OUTPUT_DIR / "caption.txt"
STATE_PATH = DATA_DIR / "bot_state.json"

IST = timezone(timedelta(hours=5, minutes=30))  # Always UTC+05:30; avoids Windows tzdata dependency
SCHEDULE_HOURS = (11, 19)  # 11:00 AM and 7:00 PM IST


def load_dotenv(env_path: Path) -> None:
    """Minimal zero-dependency .env loader."""
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


class TelegramClient:
    """Lightweight Telegram Bot API client using stdlib urllib."""

    def __init__(self, token: str) -> None:
        self.base_url = f"https://api.telegram.org/bot{token}"

    def call(self, method: str, payload: Optional[dict] = None, timeout: int = 40) -> dict:
        url = f"{self.base_url}/{method}"
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def send_message(self, chat_id: str, text: str, reply_markup: Optional[dict] = None) -> dict:
        payload: Dict[str, Any] = {"chat_id": chat_id, "text": text[:4000]}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self.call("sendMessage", payload)

    def send_video(
        self,
        chat_id: str,
        video_path: Path,
        caption: str,
        reply_markup: Optional[dict] = None,
    ) -> dict:
        boundary = f"----AntigravityBoundary{uuid.uuid4().hex}"
        parts: List[bytes] = []

        fields: Dict[str, str] = {
            "chat_id": chat_id,
            "caption": caption[:1000],
            "supports_streaming": "true",
        }
        if reply_markup:
            fields["reply_markup"] = json.dumps(reply_markup)

        for name, val in fields.items():
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                    f"{val}\r\n"
                ).encode("utf-8")
            )

        mime = mimetypes.guess_type(str(video_path))[0] or "video/mp4"
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="video"; filename="{video_path.name}"\r\n'
                f"Content-Type: {mime}\r\n\r\n"
            ).encode("utf-8")
        )
        parts.append(video_path.read_bytes())
        parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))

        body = b"".join(parts)
        req = urllib.request.Request(
            f"{self.base_url}/sendVideo",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))


APPROVAL_KEYBOARD = {
    "inline_keyboard": [
        [
            {"text": "Post All", "callback_data": "action:post"},
            {"text": "Next News", "callback_data": "action:next"},
        ],
        [
            {"text": "Make Funnier", "callback_data": "action:funny"},
            {"text": "Serious Mode", "callback_data": "action:serious"},
        ],
        [
            {"text": "IPL / Cricket", "callback_data": "action:cricket"},
            {"text": "Geopolitics", "callback_data": "action:geopolitics"},
        ],
    ]
}


def render_verified_story(story: dict) -> List[str]:
    """Enforce verification safety gate, then render MP4 and write outputs."""
    report_lines = verify_story(story)
    write_verification_report(report_lines, REPORT_PATH)
    STORY_PATH.write_text(json.dumps(story, indent=2, ensure_ascii=False), encoding="utf-8")

    work_dir = OUTPUT_DIR / "_work"
    wav_path, total_duration, scene_audios, voice_env = build_audio_track(
        scenes=story["scenes"],
        voice=story.get("voice", "en-IN-PrabhatNeural"),
        rate=story.get("rate", "+12%"),
        work_dir=work_dir,
    )
    render_video(
        story=story,
        scene_audios=scene_audios,
        total_duration=total_duration,
        mixed_wav=wav_path,
        out_mp4=VIDEO_PATH,
        voice_env=voice_env,
    )
    CAPTION_PATH.write_text(story.get("caption", ""), encoding="utf-8")
    return report_lines


class BotController:
    """Stateful controller connecting news fetching, Free LLM edits, rendering, and Telegram."""

    def __init__(self, tg: Optional[TelegramClient], chat_id: str) -> None:
        self.tg = tg
        self.chat_id = chat_id
        self.handle = os.getenv("REEL_HANDLE", "@dailyindiabrief")
        self.lock = threading.Lock()
        self.skipped_titles: List[str] = []

    def _notify(self, text: str) -> None:
        if self.tg and self.chat_id:
            self.tg.send_message(self.chat_id, text)
        else:
            print(f"[TG] {text}")

    def generate_and_send(self, category_hint: Optional[str] = None, style: str = "funny interactive") -> None:
        with self.lock:
            self._notify("Fetching & cross-verifying latest India, Geopolitics & IPL/Cricket news...")
            candidates = fetch_verified_candidates(CANDIDATES_PATH, HISTORY_PATH)
            if candidates.get("corroborated_count", 0) == 0:
                self._notify("No new 2+ source corroborated stories found right now (or all recent ones already covered).")
                return

            story, provider = pick_and_write_story(
                candidates_payload=candidates,
                style=style,
                handle=self.handle,
                category_hint=category_hint,
                skip_titles=self.skipped_titles,
            )
            self._notify(f"Selected story via {provider}: {story.get('title')}\nRendering animated Reel...")
            report_lines = render_verified_story(story)
            self._deliver_preview(story, report_lines, provider)

    def handle_chat_command(self, text: str) -> None:
        cmd = text.strip()
        low = cmd.lower()

        if low in ("/start", "/help", "help"):
            self._notify(
                "Daily Reel Bot Ready!\n"
                "- /new (or /new ipl, /new geopolitics): Generate a verified Reel\n"
                "- Reply with any edit (e.g. 'make it funnier', 'shorter hook', 'serious tone')\n"
                "- Reply 'next news' to skip to the next highest-weight story\n"
                "- Reply 'post' (or tap Post All) to approve & log/publish"
            )
            return

        if low.startswith("/new"):
            hint = cmd[4:].strip() or None
            self.generate_and_send(category_hint=hint)
            return

        if low == "/status":
            exists = VIDEO_PATH.exists()
            title = ""
            if STORY_PATH.exists():
                title = json.loads(STORY_PATH.read_text(encoding="utf-8")).get("title", "")
            self._notify(f"Current draft: {title or 'None'}\nVideo ready: {exists}")
            return

        if low in ("post", "ok post", "approve", "publish", "ok"):
            self.approve_and_post()
            return

        if low in ("next", "next news", "change news", "another news"):
            with self.lock:
                if STORY_PATH.exists():
                    cur = json.loads(STORY_PATH.read_text(encoding="utf-8"))
                    self.skipped_titles.append(cur.get("title", ""))
            self.generate_and_send()
            return

        # Free-form chat edit via Free LLM
        with self.lock:
            if not STORY_PATH.exists():
                self._notify("No active draft yet. Send /new to generate today's top story.")
                return
            current_story = json.loads(STORY_PATH.read_text(encoding="utf-8"))
            candidates = (
                json.loads(CANDIDATES_PATH.read_text(encoding="utf-8"))
                if CANDIDATES_PATH.exists()
                else fetch_verified_candidates(CANDIDATES_PATH, HISTORY_PATH)
            )
            self._notify(f"Updating Reel based on: \"{cmd}\"...")
            revised, provider = revise_story(current_story, cmd, candidates, handle=self.handle)
            report_lines = render_verified_story(revised)
            self._deliver_preview(revised, report_lines, provider)

    def approve_and_post(self) -> None:
        with self.lock:
            if not STORY_PATH.exists() or not VIDEO_PATH.exists():
                self._notify("No rendered video found to post. Send /new first.")
                return
            story = json.loads(STORY_PATH.read_text(encoding="utf-8"))
            results = publish_all(VIDEO_PATH, story)

            sources = [s.get("name", "") for s in story.get("verification", {}).get("sources", [])]
            HistoryStore(HISTORY_PATH).record_story(
                title=story.get("title", ""),
                category=story.get("category", "India"),
                sources=sources,
                platforms=[k for k, v in results.items() if not v.startswith("NOT_CONNECTED")],
            )
            summary = "\n".join(f"- {k}: {v}" for k, v in results.items())
            self._notify(f"Approved & logged to no-repeat history!\n\nPlatform Status:\n{summary}")

    def _deliver_preview(self, story: dict, report_lines: List[str], provider: str) -> None:
        sources_short = ", ".join(s.get("name", "") for s in story.get("verification", {}).get("sources", []))
        tg_caption = (
            f"{story.get('title', 'Draft Reel')}\n"
            f"Category: {story.get('category', 'News')} | LLM: {provider}\n"
            f"Verified by: {sources_short}\n\n"
            f"Reply with any edit (e.g. 'make it serious', 'change hook', 'next news') or tap Post All."
        )
        if self.tg and self.chat_id:
            self.tg.send_video(self.chat_id, VIDEO_PATH, tg_caption, reply_markup=APPROVAL_KEYBOARD)
            self.tg.send_message(self.chat_id, "Verification & Caption Preview:\n" + "\n".join(report_lines[:10]))
        else:
            print(tg_caption)


def _scheduler_loop(controller: BotController, stop_event: threading.Event) -> None:
    """Trigger automated runs at 11:00 AM and 7:00 PM IST without duplicate firing."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    while not stop_event.is_set():
        now_ist = datetime.now(IST)
        slot_key = now_ist.strftime("%Y-%m-%d-%H")
        if now_ist.hour in SCHEDULE_HOURS and now_ist.minute < 5:
            state = {}
            if STATE_PATH.exists():
                try:
                    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                except Exception:
                    state = {}
            if state.get("last_slot") != slot_key:
                state["last_slot"] = slot_key
                STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
                try:
                    controller.generate_and_send()
                except Exception as exc:
                    controller._notify(f"Scheduled run failed: {exc}")
        stop_event.wait(20.0)


def run_polling(controller: BotController, tg: TelegramClient) -> None:
    """Long-poll Telegram updates and start background 11 AM / 7 PM IST scheduler."""
    stop_event = threading.Event()
    sched = threading.Thread(target=_scheduler_loop, args=(controller, stop_event), daemon=True)
    sched.start()

    offset = 0
    controller._notify("Bot online! Scheduled for 11:00 AM & 7:00 PM IST. Send /new anytime to test.")
    try:
        while True:
            try:
                resp = tg.call("getUpdates", {"offset": offset, "timeout": 30}, timeout=40)
                for upd in resp.get("result", []):
                    offset = upd["update_id"] + 1
                    msg = upd.get("message")
                    cb = upd.get("callback_query")
                    if cb:
                        cb_chat = str(cb.get("message", {}).get("chat", {}).get("id", ""))
                        if cb_chat != controller.chat_id:
                            continue
                        tg.call("answerCallbackQuery", {"callback_query_id": cb["id"]})
                        action = cb.get("data", "")
                        if action == "action:post":
                            controller.approve_and_post()
                        elif action == "action:next":
                            controller.handle_chat_command("next news")
                        elif action == "action:funny":
                            controller.handle_chat_command("make it funnier with punchy comedy reactions")
                        elif action == "action:serious":
                            controller.handle_chat_command("rewrite in a crisp serious news tone")
                        elif action == "action:cricket":
                            controller.generate_and_send(category_hint="Cricket/IPL")
                        elif action == "action:geopolitics":
                            controller.generate_and_send(category_hint="Geopolitics")
                    elif msg:
                        msg_chat = str(msg.get("chat", {}).get("id", ""))
                        if msg_chat != controller.chat_id:
                            continue
                        text = msg.get("text", "").strip()
                        if text:
                            try:
                                controller.handle_chat_command(text)
                            except (VerificationError, Exception) as exc:
                                controller._notify(f"Error: {exc}")
            except urllib.error.URLError:
                time.sleep(5)
            except Exception as exc:
                print(f"Polling loop error: {exc}")
                time.sleep(5)
    finally:
        stop_event.set()


def main() -> None:
    load_dotenv(BASE_DIR / ".env")
    parser = argparse.ArgumentParser(description="Daily Reel Telegram Bot & Scheduler")
    parser.add_argument("--run-once", action="store_true", help="Run one news selection + render cycle and exit")
    parser.add_argument("--category", default=None, help="Optional category filter (India, Geopolitics, Cricket/IPL)")
    args = parser.parse_args()

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    tg = TelegramClient(token) if token and chat_id else None
    controller = BotController(tg=tg, chat_id=chat_id)

    if args.run_once:
        controller.generate_and_send(category_hint=args.category)
        return

    if not tg:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env before starting Telegram bot.")
    run_polling(controller, tg)


if __name__ == "__main__":
    main()
