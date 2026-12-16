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

from audio_engine import build_audio_track, normalize_language
from fetch_news import fetch_topic_context, fetch_verified_candidates
from history_store import HistoryStore
from llm_brain import detect_language_from_text, pick_and_write_story, revise_story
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

    def edit_message(self, chat_id: str, message_id: int, text: str) -> None:
        try:
            self.call("editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text[:4000]})
        except Exception:
            pass

    def send_chat_action(self, chat_id: str, action: str = "upload_video") -> None:
        try:
            self.call("sendChatAction", {"chat_id": chat_id, "action": action})
        except Exception:
            pass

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
            {"text": "Next Digest", "callback_data": "action:next"},
        ],
        [
            {"text": "Hindi", "callback_data": "lang:hi"},
            {"text": "Kannada", "callback_data": "lang:kn"},
            {"text": "English", "callback_data": "lang:en"},
        ],
        [
            {"text": "Make Funnier", "callback_data": "action:funny"},
            {"text": "Serious Mode", "callback_data": "action:serious"},
        ],
        [
            {"text": "IPL / Cricket", "callback_data": "action:cricket"},
            {"text": "Single Story", "callback_data": "action:single"},
        ],
    ]
}


def render_verified_story(story: dict, progress_cb: Optional[Any] = None) -> List[str]:
    """Enforce verification safety gate, then render MP4 and write outputs."""
    report_lines = verify_story(story)
    write_verification_report(report_lines, REPORT_PATH)
    STORY_PATH.write_text(json.dumps(story, indent=2, ensure_ascii=False), encoding="utf-8")

    work_dir = OUTPUT_DIR / "_work"
    if progress_cb:
        progress_cb("Generating voiceover (scene 1)...")
    wav_path, total_duration, scene_audios, voice_env = build_audio_track(
        scenes=story["scenes"],
        voice=story.get("voice", "en-IN-NeerjaExpressiveNeural"),
        rate=story.get("rate", "+5%"),
        work_dir=work_dir,
        progress_cb=(lambda idx, tot: progress_cb(f"Generating voiceover (scene {idx}/{tot})...")) if progress_cb else None,
        story=story,
    )
    if progress_cb:
        progress_cb("Rendering 1080x1920 video: 0%...")

    def _on_pct(pct: int) -> None:
        if progress_cb:
            progress_cb(f"Rendering 1080x1920 video: {pct}%...")

    render_video(
        story=story,
        scene_audios=scene_audios,
        total_duration=total_duration,
        mixed_wav=wav_path,
        out_mp4=VIDEO_PATH,
        voice_env=voice_env,
        progress_cb=_on_pct if progress_cb else None,
    )
    CAPTION_PATH.write_text(story.get("caption", ""), encoding="utf-8")
    return report_lines


class _ProgressTracker:
    """Context manager sending live edits every 15s and a chat ping every 55s."""

    def __init__(self, controller: "BotController", initial_text: str) -> None:
        self.controller = controller
        self.stage = initial_text
        self.started_at = time.monotonic()
        self.msg_id: Optional[int] = None
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None

    def __enter__(self) -> "_ProgressTracker":
        self.controller.current_stage = self.stage
        print(f"[BACKEND] {self.stage}", flush=True)
        self.msg_id = self.controller._notify(f"[Backend] {self.stage}")
        if self.controller.tg and self.controller.chat_id:
            self.thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
            self.thread.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=1.0)

    def update(self, stage: str) -> None:
        self.stage = stage
        self.controller.current_stage = stage
        print(f"[BACKEND] {stage}", flush=True)
        elapsed = int(time.monotonic() - self.started_at)
        if self.controller.tg and self.controller.chat_id:
            if self.msg_id is not None:
                self.controller.tg.edit_message(self.controller.chat_id, self.msg_id, f"[Backend] {stage} ({elapsed}s)")
            self.controller.tg.send_chat_action(self.controller.chat_id, "upload_video")

    def _heartbeat_loop(self) -> None:
        next_chat_ping = 55
        while not self.stop_event.wait(15.0):
            elapsed = int(time.monotonic() - self.started_at)
            if self.controller.tg and self.controller.chat_id:
                if self.msg_id is not None:
                    self.controller.tg.edit_message(
                        self.controller.chat_id,
                        self.msg_id,
                        f"[Backend] Still working ({elapsed}s): {self.stage}",
                    )
                self.controller.tg.send_chat_action(self.controller.chat_id, "upload_video")
                if elapsed >= next_chat_ping:
                    mins = elapsed // 60
                    secs = elapsed % 60
                    dur_str = f"{mins}m {secs}s" if mins else f"{secs}s"
                    self.controller._notify(f"Still working in background ({dur_str}): {self.stage}")
                    next_chat_ping += 55


class BotController:
    """Stateful controller connecting news fetching, Free LLM edits, rendering, and Telegram."""

    def __init__(self, tg: Optional[TelegramClient], chat_id: str) -> None:
        self.tg = tg
        self.chat_id = chat_id
        self.handle = os.getenv("REEL_HANDLE", "@dailyindiabrief")
        self.lock = threading.Lock()
        self.skipped_titles: List[str] = []
        self.busy = False
        self.current_stage = "Idle"
        self.default_language = normalize_language(os.getenv("REEL_LANGUAGE", "en"))
        self.default_story_count = int(os.getenv("REEL_STORY_COUNT", "3"))

    def _notify(self, text: str) -> Optional[int]:
        if self.tg and self.chat_id:
            resp = self.tg.send_message(self.chat_id, text)
            return resp.get("result", {}).get("message_id")
        print(f"[TG] {text}", flush=True)
        return None

    def run_in_background(self, fn: Any, *args: Any, **kwargs: Any) -> None:
        """Execute slow tasks on a worker thread so Telegram polling stays responsive."""
        if self.busy:
            self._notify(f"Still working in background: {self.current_stage}\nI'll send the video as soon as it's ready!")
            return

        self.busy = True
        self.current_stage = "Starting background task..."

        def _worker() -> None:
            try:
                fn(*args, **kwargs)
            except (VerificationError, Exception) as exc:
                self._notify(f"Background task failed: {exc}")
            finally:
                self.busy = False
                self.current_stage = "Idle"

        threading.Thread(target=_worker, daemon=True).start()

    def generate_and_send(
        self,
        category_hint: Optional[str] = None,
        style: str = "lively conversational broadcast",
        language: Optional[str] = None,
        story_count: Optional[int] = None,
    ) -> None:
        lang = normalize_language(language or self.default_language)
        count = story_count if story_count is not None else self.default_story_count
        with self.lock:
            with _ProgressTracker(self, f"1/5 Fetching & cross-verifying news ({count}-story {lang.upper()} digest)...") as tracker:
                candidates = fetch_verified_candidates(CANDIDATES_PATH, HISTORY_PATH)
                if candidates.get("corroborated_count", 0) == 0:
                    tracker.update("No new 2+ source corroborated stories found right now (or all recent ones already covered).")
                    return

                tracker.update(f"2/5 Picking top {count} non-repeating stories via Free LLM ({lang.upper()})...")
                story, provider = pick_and_write_story(
                    candidates_payload=candidates,
                    style=style,
                    handle=self.handle,
                    category_hint=category_hint,
                    skip_titles=self.skipped_titles,
                    language=lang,
                    story_count=count,
                )
                tracker.update(f"3/5 Picked '{story.get('title')}' ({provider}). Preparing audio...")
                report_lines = render_verified_story(story, progress_cb=lambda s: tracker.update(f"4/5 {s}"))
                tracker.update("5/5 Uploading finished Reel to Telegram...")
                self._deliver_preview(story, report_lines, provider)
                tracker.update("Done! Review your video below.")

    def handle_chat_command(self, text: str) -> None:
        cmd = text.strip()
        low = cmd.lower()

        if low in ("/start", "/help", "help"):
            self._notify(
                "Daily Reel Bot V2 Ready!\n"
                "- /new (3-story digest), /new 4 (4 stories), /new single (1 deep-dive)\n"
                "- /new hindi | /new kannada | /new tamil | /new telugu\n"
                "- /status: Check current draft or live background progress\n"
                "- Reply to edit ('make it funnier', 'translate to Hindi', 'single host')\n"
                "- Reply 'next news' to skip covered stories, or 'post' / tap Post All"
            )
            return

        if low == "/status":
            exists = VIDEO_PATH.exists()
            title = ""
            if STORY_PATH.exists():
                title = json.loads(STORY_PATH.read_text(encoding="utf-8")).get("title", "")
            busy_line = f"\nBackground job: {self.current_stage}" if self.busy else "\nBackground job: Idle"
            self._notify(f"Current draft: {title or 'None'}\nVideo ready: {exists}{busy_line}")
            return

        if low.startswith("/new"):
            arg = cmd[4:].strip()
            lang = detect_language_from_text(arg)
            count = 1 if "single" in arg.lower() else (4 if "4" in arg else None)
            cleaned_hint = arg
            for token in ("hindi", "kannada", "tamil", "telugu", "english", "single", "4"):
                cleaned_hint = cleaned_hint.replace(token, "").replace(token.title(), "")
            hint = cleaned_hint.strip() or None
            self.generate_and_send(category_hint=hint, language=lang, story_count=count)
            return

        if low in ("post", "ok post", "approve", "publish", "ok"):
            self.approve_and_post()
            return

        if low in ("next", "next news", "change news", "another news"):
            with self.lock:
                if STORY_PATH.exists():
                    cur = json.loads(STORY_PATH.read_text(encoding="utf-8"))
                    for st_title in cur.get("story_titles") or [cur.get("title", "")]:
                        if st_title:
                            self.skipped_titles.append(st_title)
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
            with _ProgressTracker(self, f"1/4 Re-checking news & rewriting based on: \"{cmd}\"...") as tracker:
                if any(k in low for k in ("re check", "recheck", "check", "update", "news", "latest", "highest", "price", "more")):
                    candidates = fetch_verified_candidates(CANDIDATES_PATH, HISTORY_PATH)
                    topic_q = f"{current_story.get('title', '')} {cmd}"
                    candidates["topic_recheck_results"] = fetch_topic_context(topic_q)
                revised, provider = revise_story(current_story, cmd, candidates, handle=self.handle)
                tracker.update(f"2/4 Updated script via {provider}. Preparing audio...")
                report_lines = render_verified_story(revised, progress_cb=lambda s: tracker.update(f"3/4 {s}"))
                tracker.update("4/4 Uploading updated Reel to Telegram...")
                self._deliver_preview(revised, report_lines, provider)
                tracker.update("Done! Review your updated video below.")

    def approve_and_post(self) -> None:
        with self.lock:
            if not STORY_PATH.exists() or not VIDEO_PATH.exists():
                self._notify("No rendered video found to post. Send /new first.")
                return
            story = json.loads(STORY_PATH.read_text(encoding="utf-8"))
            results = publish_all(VIDEO_PATH, story)

            sources = [s.get("name", "") for s in story.get("verification", {}).get("sources", [])]
            hist = HistoryStore(HISTORY_PATH)
            covered_titles = story.get("story_titles") or [story.get("title", "")]
            platforms = [k for k, v in results.items() if not v.startswith("NOT_CONNECTED")]
            for st_title in covered_titles:
                if st_title:
                    hist.record_story(
                        title=st_title,
                        category=story.get("category", "Digest"),
                        sources=sources,
                        platforms=platforms,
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
                        tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Got it! Working in background..."})
                        action = cb.get("data", "")
                        if action == "action:post":
                            controller.run_in_background(controller.approve_and_post)
                        elif action == "action:next":
                            controller.run_in_background(controller.handle_chat_command, "next news")
                        elif action == "action:funny":
                            controller.run_in_background(controller.handle_chat_command, "make it funnier with punchy comedy reactions")
                        elif action == "action:serious":
                            controller.run_in_background(controller.handle_chat_command, "rewrite in a crisp serious news tone")
                        elif action == "action:cricket":
                            controller.run_in_background(controller.generate_and_send, category_hint="Cricket/IPL")
                        elif action == "action:single":
                            controller.run_in_background(controller.generate_and_send, story_count=1)
                        elif action.startswith("lang:"):
                            target_code = action.split(":", 1)[1]
                            lang_name = {"en": "English", "hi": "Hindi", "kn": "Kannada", "ta": "Tamil", "te": "Telugu"}.get(target_code, "English")
                            controller.run_in_background(controller.handle_chat_command, f"translate the whole video into {lang_name}")
                    elif msg:
                        msg_chat = str(msg.get("chat", {}).get("id", ""))
                        if msg_chat != controller.chat_id:
                            continue
                        text = msg.get("text", "").strip()
                        if text:
                            if text.lower() in ("/start", "/help", "help", "/status"):
                                controller.handle_chat_command(text)
                            else:
                                controller.run_in_background(controller.handle_chat_command, text)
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
