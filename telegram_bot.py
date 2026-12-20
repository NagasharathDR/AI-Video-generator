"""Telegram man-in-the-loop approval bot with 11 AM & 7 PM IST scheduler."""

from __future__ import annotations

import argparse
import http.server
import json
import mimetypes
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from audio_engine import JobCancelled, build_audio_track, normalize_language
from fetch_news import (
    DEFAULT_NEWS_TOPICS,
    fetch_topic_context,
    fetch_verified_candidates,
    load_configured_topics,
    parse_topics_text,
)
from history_store import HistoryStore
from llm_brain import (
    detect_language_from_text,
    filter_quality_news_with_llm,
    format_ad_from_freeform,
    pick_and_write_story,
    revise_story,
    select_diverse_pool,
)
from publishers.manager import SUPPORTED_PLATFORMS, get_connection_status, normalize_platforms, publish_all
from renderer import render_video
from verify_story import VerificationError, verify_story, write_verification_report

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data"))).resolve()
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", str(BASE_DIR / "output"))).resolve()
HISTORY_PATH = DATA_DIR / "history.json"
CANDIDATES_PATH = OUTPUT_DIR / "news_candidates.json"
STORY_PATH = BASE_DIR / "story.json"
VIDEO_PATH = OUTPUT_DIR / "reel.mp4"
REPORT_PATH = OUTPUT_DIR / "verification_report.txt"
CAPTION_PATH = OUTPUT_DIR / "caption.txt"
STATE_PATH = DATA_DIR / "bot_state.json"
AD_CONFIG_PATH = DATA_DIR / "ad_config.json"
AD_BANNER_PATH = DATA_DIR / "ad_banner.jpg"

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
        self.token = token
        self.base_url = f"https://api.telegram.org/bot{token}"

    def download_photo(self, file_id: str, dest: Path) -> Optional[Path]:
        """Download a Telegram photo file via getFile to a local path."""
        try:
            info = self.call("getFile", {"file_id": file_id}, timeout=15)
            file_path = str(info.get("result", {}).get("file_path", "")).strip()
            if not file_path:
                return None
            url = f"https://api.telegram.org/file/bot{self.token}/{file_path}"
            req = urllib.request.Request(url, headers={"User-Agent": "VibePettigeBot/5.0"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read()
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            return dest
        except Exception:
            return None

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
        return self.call("sendMessage", payload, timeout=15)

    def edit_message(self, chat_id: str, message_id: int, text: str) -> None:
        try:
            self.call("editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text[:4000]}, timeout=8)
        except Exception:
            pass

    def edit_reply_markup(self, chat_id: str, message_id: int, reply_markup: dict) -> None:
        try:
            self.call(
                "editMessageReplyMarkup",
                {"chat_id": chat_id, "message_id": message_id, "reply_markup": reply_markup},
                timeout=8,
            )
        except Exception:
            pass

    def send_chat_action(self, chat_id: str, action: str = "upload_video") -> None:
        try:
            self.call("sendChatAction", {"chat_id": chat_id, "action": action}, timeout=8)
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


_PLATFORM_BUTTON_ROWS = [
    [
        {"text": "Only YT", "callback_data": "post:youtube"},
        {"text": "Only FB", "callback_data": "post:facebook"},
        {"text": "Only IG", "callback_data": "post:instagram"},
    ],
    [
        {"text": "YT + FB", "callback_data": "post:youtube,facebook"},
        {"text": "IG + FB", "callback_data": "post:instagram,facebook"},
        {"text": "YT + IG", "callback_data": "post:youtube,instagram"},
    ],
]

APPROVAL_KEYBOARD = {
    "inline_keyboard": [
        [
            {"text": "Post All (IG+FB+YT)", "callback_data": "post:all"},
            {"text": "Next Digest", "callback_data": "action:next"},
        ],
        *_PLATFORM_BUTTON_ROWS,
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


_ACTIVE_CANCEL_EVENT: Optional[threading.Event] = None


def render_verified_story(
    story: dict,
    progress_cb: Optional[Any] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[str]:
    """Enforce verification safety gate, then render MP4 and write outputs."""
    ev = cancel_event or _ACTIVE_CANCEL_EVENT
    if ev and ev.is_set():
        raise JobCancelled("Stopped by user (/stop)")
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
        cancel_event=ev,
    )
    if ev and ev.is_set():
        raise JobCancelled("Stopped by user (/stop)")
    if progress_cb:
        progress_cb("Resolving scene visuals...")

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
        cancel_event=ev,
    )
    CAPTION_PATH.write_text(story.get("caption", ""), encoding="utf-8")
    return report_lines


class _ProgressTracker:
    """Non-blocking progress tracker: pushes Telegram status edits on a background thread."""

    def __init__(self, controller: "BotController", initial_text: str) -> None:
        self.controller = controller
        self.stage = initial_text
        self.started_at = time.monotonic()
        self.msg_id: Optional[int] = None
        self.msg_ids: Dict[str, Optional[int]] = {}
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self._dirty = False
        self.thread: Optional[threading.Thread] = None

    def __enter__(self) -> "_ProgressTracker":
        self.controller.current_stage = self.stage
        self.controller._active_tracker = self
        print(f"[BACKEND] {self.stage}", flush=True)
        try:
            self.msg_ids = self.controller._notify_all(f"[Backend] {self.stage}")
            self.msg_id = next((m for m in self.msg_ids.values() if m is not None), None)
        except Exception:
            self.msg_ids = {}
            self.msg_id = None
        if self.controller.tg and self.controller.chat_ids:
            self.thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
            self.thread.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop_heartbeat()
        if getattr(self.controller, "_active_tracker", None) is self:
            self.controller._active_tracker = None

    def stop_heartbeat(self) -> None:
        self.stop_event.set()
        self.wake_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=2.0)

    def _push_status_edit(self, text: str, action: Optional[str] = "upload_video") -> None:
        if not (self.controller.tg and self.controller.chat_ids):
            return
        for cid in self.controller.chat_ids:
            mid = self.msg_ids.get(cid)
            if mid is not None and hasattr(self.controller.tg, "edit_message"):
                self.controller.tg.edit_message(cid, mid, text)
            if action and hasattr(self.controller.tg, "send_chat_action"):
                self.controller.tg.send_chat_action(cid, action)

    def update(self, stage: str) -> None:
        self.stage = stage
        self.controller.current_stage = stage
        self._dirty = True
        print(f"[BACKEND] {stage}", flush=True)
        self.wake_event.set()

    def begin_upload(self, stage: str) -> None:
        """Stop periodic timer pings before video upload so no stale status message fires after delivery."""
        self.stage = stage
        self.controller.current_stage = stage
        self.stop_heartbeat()
        print(f"[BACKEND] {stage}", flush=True)
        elapsed = int(time.monotonic() - self.started_at)
        self._push_status_edit(f"[Backend] {stage} ({elapsed}s)", action="upload_video")

    def finish(self, stage: str = "Done! Review your video below.") -> None:
        """Finalize the single progress message in place once delivery completes."""
        self.stage = stage
        self.controller.current_stage = stage
        self.stop_heartbeat()
        print(f"[BACKEND] {stage}", flush=True)
        elapsed = int(time.monotonic() - self.started_at)
        mins, secs = elapsed // 60, elapsed % 60
        dur_str = f"{mins}m {secs}s" if mins else f"{secs}s"
        self._push_status_edit(f"[Backend] {stage} ({dur_str})", action=None)

    def _heartbeat_loop(self) -> None:
        last_ui_push = 0.0
        while not self.stop_event.is_set():
            wait_sec = 15.0
            if self._dirty:
                since_push = time.monotonic() - last_ui_push
                wait_sec = max(0.25, 2.5 - since_push) if since_push < 2.5 else 0.01
            triggered = self.wake_event.wait(timeout=wait_sec)
            self.wake_event.clear()
            if self.stop_event.is_set():
                break
            now = time.monotonic()
            elapsed = int(now - self.started_at)
            mins, secs = elapsed // 60, elapsed % 60
            dur_str = f"{mins}m {secs}s" if mins else f"{secs}s"
            stage_snapshot = self.stage
            is_dirty = self._dirty
            if self.controller.tg and self.controller.chat_ids:
                if is_dirty and (now - last_ui_push >= 2.5):
                    self._dirty = False
                    last_ui_push = now
                    self._push_status_edit(f"[Backend] {stage_snapshot} ({dur_str})")
                elif not triggered:
                    self._push_status_edit(f"[Backend] Still working ({dur_str}): {stage_snapshot}")


def _parse_chat_ids(raw_chat_id: str) -> List[str]:
    out: List[str] = []
    for part in str(raw_chat_id or "").replace(";", ",").split(","):
        cid = part.strip()
        if cid and cid not in out:
            out.append(cid)
    return out


def _parse_ad_details(raw_text: str, existing: Optional[dict] = None, language: str = "en") -> dict:
    """Parse casual ad text ('20% off at Vibe Store') OR 'Brand | Headline | Pitch | CTA' into ad config."""
    cfg = dict(existing or {})
    cleaned = raw_text.strip()
    if not cleaned:
        return {**cfg, "enabled": True}
    if "|" in cleaned or "\n" in cleaned:
        parts = [p.strip() for p in (cleaned.split("|") if "|" in cleaned else cleaned.splitlines()) if p.strip()]
        if len(parts) >= 4:
            brand, headline, narration, cta = parts[0], parts[1], parts[2], parts[3]
        elif len(parts) == 3:
            brand, headline, cta = parts[0], parts[1], parts[2]
            narration = f"Quick promo from {brand}: {headline}. {cta}."
        elif len(parts) == 2:
            brand, headline = parts[0], parts[1]
            cta = "LINK IN BIO"
            narration = f"Quick promo from {brand}: {headline}. Link in bio."
        else:
            parsed = format_ad_from_freeform(cleaned, language=language)
            cfg.update(parsed)
            return cfg
        cfg.update(
            {
                "enabled": True,
                "brand": brand,
                "headline": headline,
                "narration": narration,
                "cta": cta,
                "tag": cfg.get("tag") or "SPONSORED",
            }
        )
        return cfg

    # Single casual line: auto-structure via Free LLM (with instant offline fallback)
    parsed = format_ad_from_freeform(cleaned, language=language)
    cfg.update(parsed)
    return cfg


class BotController:
    """Stateful controller connecting news fetching, Free LLM edits, rendering, and Telegram."""

    def __init__(self, tg: Optional[TelegramClient], chat_id: str) -> None:
        self.tg = tg
        self.chat_ids: List[str] = _parse_chat_ids(chat_id)
        self.chat_id = self.chat_ids[0] if self.chat_ids else ""
        self.handle = os.getenv("REEL_HANDLE", "@dailyindiabrief")
        self.lock = threading.Lock()
        self.skipped_titles: List[str] = []
        self.busy = False
        self.current_stage = "Idle"
        self.default_language = normalize_language(os.getenv("REEL_LANGUAGE", "en"))
        self.default_story_count = int(os.getenv("REEL_STORY_COUNT", "5"))
        self.min_stories = int(os.getenv("REEL_MIN_STORIES", "5"))
        self.max_stories = int(os.getenv("REEL_MAX_STORIES", "7"))
        self.pending_pool: List[dict] = []
        self.selected_indices: set[int] = set()
        self.pending_language: str = self.default_language
        self.pending_category_hint: Optional[str] = None
        self.menu_msg_id: Optional[int] = None
        self.custom_topics: List[str] = load_configured_topics(STATE_PATH)
        self.topic_choices: List[str] = self._merged_topic_choices()
        self.input_stage: str = ""  # "", "topics", "news", or "ad"
        self.selection_timeout_sec = max(0, int(float(os.getenv("SELECTION_TIMEOUT_MINUTES", "30")) * 60))
        self._menu_token: int = 0
        self._menu_handled: bool = False
        self._selection_timer: Optional[threading.Timer] = None
        self.stop_job_event = threading.Event()
        self._active_tracker: Optional[_ProgressTracker] = None
        self.last_failed_platforms: List[str] = []
        self.last_publish_results: Dict[str, str] = {}
        state = self._read_state()
        self.voice_mode: str = str(state.get("voice_mode") or os.getenv("VOICE_MODE", "dual_host")).strip()
        self.template_mode: str = str(state.get("template_mode") or os.getenv("REEL_TEMPLATE", "auto")).strip()
        self.ad_config: dict = self._load_ad_config()

    def _read_state(self) -> dict:
        if STATE_PATH.exists():
            try:
                return json.loads(STATE_PATH.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _write_state(self, updates: dict) -> dict:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        state = self._read_state()
        state.update(updates)
        STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
        push_state_to_gist_async()
        return state

    def _load_ad_config(self) -> dict:
        if AD_CONFIG_PATH.exists():
            try:
                data = json.loads(AD_CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {"enabled": False}

    def _save_ad_config(self, cfg: dict) -> dict:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.ad_config = dict(cfg)
        AD_CONFIG_PATH.write_text(json.dumps(self.ad_config, indent=2), encoding="utf-8")
        push_state_to_gist_async()
        return self.ad_config

    def _merged_topic_choices(self) -> List[str]:
        out: List[str] = []
        seen = set()
        for t in list(self.custom_topics) + list(DEFAULT_NEWS_TOPICS):
            clean = str(t).strip()
            if clean and clean.lower() not in seen:
                out.append(clean)
                seen.add(clean.lower())
        return out

    def _cancel_selection_timer(self) -> None:
        if self._selection_timer is not None:
            self._selection_timer.cancel()
            self._selection_timer = None

    def _schedule_selection_timer(self, token: int) -> None:
        self._cancel_selection_timer()
        if self.selection_timeout_sec > 0:
            timer = threading.Timer(self.selection_timeout_sec, self._on_selection_timeout, args=(token,))
            timer.daemon = True
            self._selection_timer = timer
            timer.start()

    def _on_selection_timeout(self, token: int) -> None:
        if token != self._menu_token or self._menu_handled:
            return
        if not self.pending_pool and self.input_stage != "topics":
            return
        self.run_in_background(self._auto_generate_from_pending, token)

    def _auto_generate_from_pending(self, token: int) -> None:
        if token != self._menu_token or self._menu_handled:
            return
        if not self.pending_pool and self.input_stage != "topics":
            return
        self._menu_handled = True
        self._cancel_selection_timer()
        mins = max(1, self.selection_timeout_sec // 60)
        if self.input_stage == "topics" or not self.pending_pool:
            self.input_stage = ""
            self._notify(
                f"No update for {mins} min — auto-picking top {self.min_stories} stories using default topics..."
            )
            self.generate_and_send(category_hint=self.pending_category_hint, language=self.pending_language, story_count=self.min_stories)
            return
        self.input_stage = ""
        self.selected_indices = set(range(min(self.min_stories, len(self.pending_pool))))
        self._notify(
            f"No update for {mins} min — auto-picking top {len(self.selected_indices)} stories and generating your default Reel..."
        )
        self.generate_from_selection()

    def _save_custom_topics(self, topics: Optional[List[str]]) -> List[str]:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        state = {}
        if STATE_PATH.exists():
            try:
                state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            except Exception:
                state = {}
        if topics:
            state["custom_topics"] = topics
            self.custom_topics = list(topics)
        else:
            state.pop("custom_topics", None)
            self.custom_topics = load_configured_topics(None)
        STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
        return list(self.custom_topics)

    def _notify_all(self, text: str, reply_markup: Optional[dict] = None) -> Dict[str, Optional[int]]:
        if self.tg and self.chat_ids:
            msg_ids: Dict[str, Optional[int]] = {}
            for cid in self.chat_ids:
                try:
                    resp = self.tg.send_message(cid, text, reply_markup=reply_markup)
                    msg_ids[cid] = resp.get("result", {}).get("message_id")
                except Exception as exc:
                    print(f"[TG] send_message failed for chat_id={cid}: {exc}", flush=True)
            return msg_ids
        print(f"[TG] {text}", flush=True)
        return {}

    def _notify(self, text: str, reply_markup: Optional[dict] = None) -> Optional[int]:
        msg_ids = self._notify_all(text, reply_markup=reply_markup)
        return next((m for m in msg_ids.values() if m is not None), None)

    def _build_topic_keyboard(self) -> dict:
        return {
            "inline_keyboard": [
                [
                    {"text": "All Topics -> Fetch News", "callback_data": "topic:all"},
                    {"text": f"Auto Top {self.min_stories} Video", "callback_data": "topic:auto5"},
                ]
            ]
        }

    def _build_selection_keyboard(self) -> dict:
        ad_on = bool(self.ad_config.get("enabled"))
        ad_brand = str(self.ad_config.get("brand") or "").strip()[:12]
        ad_lbl = f"End AD: ON ({ad_brand})" if (ad_on and ad_brand) else ("End AD: ON" if ad_on else "End AD: OFF")
        return {
            "inline_keyboard": [
                [
                    {"text": f"Auto Top {self.min_stories} Video", "callback_data": "sel:auto5"},
                    {"text": "Change Topics", "callback_data": "sel:topics"},
                    {"text": "Refresh", "callback_data": "sel:refresh"},
                ],
                [
                    {"text": ad_lbl, "callback_data": "sel:toggle_ad"},
                    {"text": "Set / Edit AD", "callback_data": "sel:set_ad"},
                ],
            ]
        }

    def present_topic_menu(self, category_hint: Optional[str] = None, language: Optional[str] = None) -> None:
        """Step 1 after /new: let user select topic numbers (comma-separated) or enter custom topics."""
        lang = normalize_language(language or self.default_language)
        with self.lock:
            self._cancel_selection_timer()
            self._menu_handled = False
            self.pending_language = lang
            self.pending_category_hint = category_hint
            self.topic_choices = self._merged_topic_choices()
            self.input_stage = "topics"
            self._menu_token += 1
            token = self._menu_token
            timeout_note = (
                f"\n(Auto-sends top {self.min_stories} default video if no update in {self.selection_timeout_sec // 60} min.)"
                if self.selection_timeout_sec >= 60
                else ""
            )
            lines = [f"Step 1/2 — Choose news topics for your {lang.upper()} video:\n"]
            for idx, topic in enumerate(self.topic_choices):
                lines.append(f"{idx + 1}. {topic}")
            lines.append(
                "\nReply with comma-separated numbers (e.g. '1, 3, 5'),\n"
                "or type custom topics (e.g. 'gold, share market, olympics'),\n"
                "or reply '0' / 'all' for all topics."
            )
            if timeout_note:
                lines.append(timeout_note)
            self.menu_msg_id = self._notify("\n".join(lines), reply_markup=self._build_topic_keyboard())
            if self.tg and self.chat_id:
                self._schedule_selection_timer(token)

    def present_news_menu(
        self,
        category_hint: Optional[str] = None,
        language: Optional[str] = None,
        topics_override: Optional[List[str]] = None,
    ) -> None:
        """Step 2: Fetch top verified stories and present a clean numbered list for comma-separated picks."""
        lang = normalize_language(language or self.default_language)
        active_topics = topics_override if topics_override else self.custom_topics
        with self.lock:
            self._cancel_selection_timer()
            self._menu_handled = False
            self.pending_language = lang
            self.pending_category_hint = category_hint
            topics_str = ", ".join(active_topics[:8])
            self.current_stage = f"Fetching verified news ({lang.upper()})..."
            self._notify(f"Fetching latest verified news ({lang.upper()}) for topics: {topics_str}...")
            candidates = fetch_verified_candidates(
                CANDIDATES_PATH,
                HISTORY_PATH,
                custom_topics=active_topics,
                state_path=STATE_PATH,
            )
            raw_pool = select_diverse_pool(
                candidates,
                skip_titles=self.skipped_titles,
                category_hint=category_hint,
                limit=36,
                preferred_topics=active_topics,
            )
            self.current_stage = "Reviewing headlines via Free LLM..."
            pool = filter_quality_news_with_llm(raw_pool, min_keep=20)[:24]
            if not pool:
                self._notify("No new 2+ source same-day/12h high-signal stories found right now.")
                return
            self.pending_pool = pool
            self.selected_indices.clear()
            self.input_stage = "news"
            self._menu_token += 1
            token = self._menu_token
            timeout_note = (
                f"\n(Auto-sends top {self.min_stories} default video if no update in {self.selection_timeout_sec // 60} min.)"
                if self.selection_timeout_sec >= 60
                else ""
            )
            lines = [f"Step 2/2 — Pick {self.min_stories} to {self.max_stories} stories ({len(pool)} LLM-verified) for your {lang.upper()} video:\n"]
            for idx, item in enumerate(pool):
                age_tag = item.get("freshness_label") or (f"{item['min_age_hours']}h ago" if "min_age_hours" in item else "fresh")
                lines.append(f"{idx + 1}. [{item.get('category', 'News')}] {item['headline']} ({item.get('source_count', 2)} sources, {age_tag})")
            ad_note = (
                f"\nEnd AD: ON ({self.ad_config.get('brand') or 'Custom'})"
                if self.ad_config.get("enabled")
                else "\nEnd AD: OFF (tap Set AD or send /ad anytime)"
            )
            lines.append(f"\nReply with {self.min_stories}-{self.max_stories} comma-separated numbers (e.g. '1, 2, 4, 6, 8'), or tap Auto Top {self.min_stories}.{ad_note}")
            if timeout_note:
                lines.append(timeout_note)
            self.menu_msg_id = self._send_menu_lines(lines, reply_markup=self._build_selection_keyboard())
            if self.tg and self.chat_id:
                self._schedule_selection_timer(token)

    def _send_menu_lines(self, lines: List[str], reply_markup: Optional[dict] = None) -> Optional[int]:
        full = "\n".join(lines)
        if len(full) <= 3600:
            return self._notify(full, reply_markup=reply_markup)
        # Split cleanly across 2 Telegram messages when 20+ headlines exceed 3600 chars
        chunk: List[str] = []
        mid_sent = False
        for ln in lines:
            candidate = "\n".join(chunk + [ln])
            if chunk and len(candidate) > 3500 and not mid_sent:
                self._notify("\n".join(chunk))
                chunk = [ln]
                mid_sent = True
            else:
                chunk.append(ln)
        return self._notify("\n".join(chunk), reply_markup=reply_markup)

    def toggle_selection(self, idx: int) -> str:
        if idx < 0 or idx >= len(self.pending_pool):
            return "Invalid story number."
        if idx in self.selected_indices:
            self.selected_indices.remove(idx)
        else:
            self.selected_indices.add(idx)
        if self.tg and self.chat_id and self.menu_msg_id is not None:
            self.tg.edit_reply_markup(self.chat_id, self.menu_msg_id, self._build_selection_keyboard())
        return f"Selected {len(self.selected_indices)}/{self.min_stories} min"

    def generate_from_selection(self, style: str = "lively conversational broadcast") -> None:
        """Render video strictly from the user's >=5 selected stories."""
        if len(self.selected_indices) < self.min_stories:
            self._notify(f"Please select at least {self.min_stories} stories first (currently {len(self.selected_indices)}/{self.min_stories}).")
            return
        self._menu_handled = True
        self.input_stage = ""
        self._cancel_selection_timer()
        chosen = [self.pending_pool[i] for i in sorted(self.selected_indices) if 0 <= i < len(self.pending_pool)][: self.max_stories]
        lang = self.pending_language
        with self.lock:
            with _ProgressTracker(self, f"1/4 Scripting your {len(chosen)} selected stories via Free LLM ({lang.upper()})...") as tracker:
                candidates = (
                    json.loads(CANDIDATES_PATH.read_text(encoding="utf-8"))
                    if CANDIDATES_PATH.exists()
                    else {"corroborated_stories": chosen}
                )
                story, provider = pick_and_write_story(
                    candidates_payload=candidates,
                    style=style,
                    handle=self.handle,
                    language=lang,
                    story_count=len(chosen),
                    voice_mode=self.voice_mode,
                    selected_candidates=chosen,
                    ad_config=self.ad_config,
                    template=self.template_mode,
                )
                self._check_stopped()
                tracker.update(f"2/4 Picked '{story.get('title')}' ({provider}). Preparing audio...")
                report_lines = self._render_with_stop(story, lambda s: tracker.update(f"3/4 {s}"))
                self._check_stopped()
                tracker.begin_upload("4/4 Uploading finished Reel to Telegram...")
                self._deliver_preview(story, report_lines, provider)
                tracker.finish("Done! Review your video below.")

    def _render_with_stop(self, story: dict, progress_cb: Optional[Any] = None) -> List[str]:
        global _ACTIVE_CANCEL_EVENT
        prev = _ACTIVE_CANCEL_EVENT
        _ACTIVE_CANCEL_EVENT = self.stop_job_event
        self.last_failed_platforms.clear()
        self.last_publish_results.clear()
        try:
            return render_verified_story(story, progress_cb=progress_cb)
        finally:
            _ACTIVE_CANCEL_EVENT = prev

    def _check_stopped(self) -> None:
        if self.stop_job_event.is_set():
            raise JobCancelled("Stopped by user (/stop)")

    def request_stop(self) -> None:
        """Cancel any active background task and any pending selection timer immediately."""
        self.stop_job_event.set()
        self._menu_handled = True
        self.input_stage = ""
        self._cancel_selection_timer()
        if self.busy:
            stage = self.current_stage
            self._notify(f"Stopping active task in between ({stage})...")
        else:
            self._notify("Stopped. Idle and ready — send /new anytime.")

    def run_in_background(self, fn: Any, *args: Any, **kwargs: Any) -> None:
        """Execute slow tasks on a worker thread so Telegram polling stays responsive."""
        if self.busy:
            stage = self.current_stage
            low_stage = stage.lower()
            if "fetch" in low_stage or "topic" in low_stage:
                self._notify(f"Please wait — {stage}\nYour news list will appear in a moment. (Send /stop to cancel)")
            elif any(k in low_stage for k in ("scripting", "audio", "voiceover", "render", "visual", "upload", "rewrit")):
                self._notify(f"Please wait — {stage}\nI'll send the video as soon as it's ready! (Send /stop to cancel)")
            else:
                self._notify(f"Please wait — {stage}\nI'll reply as soon as it's done. (Send /stop to cancel)")
            return

        self.stop_job_event.clear()
        self.busy = True
        self.current_stage = "Processing your request..."

        def _worker() -> None:
            try:
                fn(*args, **kwargs)
            except JobCancelled:
                if self._active_tracker is not None:
                    self._active_tracker.finish("Stopped by user (/stop).")
                else:
                    self._notify("Stopped by user (/stop).")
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
            self._menu_handled = True
            self._cancel_selection_timer()
            with _ProgressTracker(self, f"1/5 Fetching & cross-verifying news ({count}-story {lang.upper()} digest)...") as tracker:
                candidates = fetch_verified_candidates(
                    CANDIDATES_PATH,
                    HISTORY_PATH,
                    custom_topics=self.custom_topics,
                    state_path=STATE_PATH,
                )
                self._check_stopped()
                if candidates.get("corroborated_count", 0) == 0:
                    tracker.update("No new 2+ source corroborated stories found right now (or all recent ones already covered).")
                    return

                clean_stories = filter_quality_news_with_llm(candidates.get("corroborated_stories", []), min_keep=15)
                if clean_stories:
                    candidates = {**candidates, "corroborated_stories": clean_stories, "corroborated_count": len(clean_stories)}

                tracker.update(f"2/5 Picking top {count} non-repeating stories via Free LLM ({lang.upper()})...")
                story, provider = pick_and_write_story(
                    candidates_payload=candidates,
                    style=style,
                    handle=self.handle,
                    category_hint=category_hint,
                    skip_titles=self.skipped_titles,
                    language=lang,
                    story_count=min(self.max_stories, count),
                    voice_mode=self.voice_mode,
                    ad_config=self.ad_config,
                    template=self.template_mode,
                )
                self._check_stopped()
                tracker.update(f"3/5 Picked '{story.get('title')}' ({provider}). Preparing audio...")
                report_lines = self._render_with_stop(story, lambda s: tracker.update(f"4/5 {s}"))
                self._check_stopped()
                tracker.begin_upload("5/5 Uploading finished Reel to Telegram...")
                self._deliver_preview(story, report_lines, provider)
                tracker.finish("Done! Review your video below.")

    def handle_chat_command(self, text: str) -> None:
        cmd = text.strip()
        low = cmd.lower()

        if low in ("/stop", "stop", "abort", "/abort"):
            self.request_stop()
            return

        if low in ("/start", "/help", "help"):
            self._notify(
                "Vibe Pettige Bot V5 Ready!\n"
                "- /new: Step 1 pick topic numbers -> Step 2 pick 5 to 7 news numbers (same-day or <=12h fresh!)\n"
                "- /stop: Stop active video generation/rendering in between anytime\n"
                "- /menu: Jump straight to the latest 20+-story LLM-screened news list\n"
                "- /topics gold, share market, ipl, olympics (view or set search topics)\n"
                "- /ad: Add/edit optional End AD (send Brand | Offer | Pitch | CTA or a photo+caption; /ad on|off|clear)\n"
                "- /voice bunty | dual | dual_bunty | gemini (switch between Edge TTS & Gemini TTS voices)\n"
                "- /template auto | cyber | breaking | gold | slate | magazine (daily theme)\n"
                "- /channels: Check Instagram, Facebook & YouTube publishing connection status\n"
                "- /new hindi | /new kannada | /new tamil | /new telugu | /new auto\n"
                "- /status: Check draft, voice, template, AD & background progress\n"
                "- Reply 'post', '/post yt,fb', '/retry', or tap platform buttons to publish"
            )
            return

        if low.startswith("/voice"):
            arg = cmd[6:].strip().lower()
            if arg in ("bunty", "dual", "dual_host", "dual_bunty", "single", "single_host", "gemini", "gemini_tts"):
                mode = "dual_host" if arg == "dual" else ("single_host" if arg == "single" else ("gemini" if arg == "gemini_tts" else arg))
                self.voice_mode = mode
                self._write_state({"voice_mode": mode})
                self._notify(f"Voice preset set to: {mode}")
            else:
                self._notify(
                    f"Current voice preset: {self.voice_mode}\n"
                    "Switch anytime:\n"
                    "- /voice bunty (Free punchy Indian male Edge TTS)\n"
                    "- /voice dual (Default alternating Male + Female Edge TTS)\n"
                    "- /voice dual_bunty (Bunty male + Expressive female banter)\n"
                    "- /voice gemini (Gemini 3.8 Flash TTS for EN with <=2 LLM-picked voices; Edge TTS for regional)"
                )
            return

        if low.startswith("/template"):
            arg = cmd[9:].strip().lower()
            valid_tmpls = ("auto", "cyber", "cyber_midnight", "breaking", "breaking_red", "gold", "stadium", "stadium_gold", "slate", "editorial", "clean_slate", "magazine", "sunset", "sunset_magazine")
            if arg in valid_tmpls:
                self.template_mode = arg
                self._write_state({"template_mode": arg})
                self._notify(f"Video template set to: {arg}")
            else:
                self._notify(
                    f"Current template: {self.template_mode}\n"
                    "Options: /template auto | cyber | breaking | gold | slate | magazine"
                )
            return

        if low.startswith("/ad"):
            arg = cmd[3:].strip()
            arg_low = arg.lower()
            if not arg:
                self.input_stage = "ad"
                cur = self.ad_config
                status_line = f"Current AD: {'ON' if cur.get('enabled') else 'OFF'} ({cur.get('brand') or 'Not set'})"
                self._notify(
                    f"{status_line}\n\n"
                    "Just reply with ONE simple sentence for your AD — no special format needed!\n"
                    "Example: Vibe Store 20% off cricket shirts, link in bio\n"
                    "Or send a photo (with or without caption)!\n\n"
                    "Shortcuts: /ad on | /ad off | /ad clear"
                )
                return
            if arg_low == "on":
                if not (self.ad_config.get("headline") or self.ad_config.get("brand") or self.ad_config.get("image_path")):
                    self._notify("No AD saved yet. Just send `/ad your promo sentence` first.")
                    return
                self._save_ad_config({**self.ad_config, "enabled": True})
                self._notify(f"End AD enabled: {self.ad_config.get('brand') or self.ad_config.get('headline')}")
                return
            if arg_low == "off":
                self._save_ad_config({**self.ad_config, "enabled": False})
                self._notify("End AD disabled for upcoming videos.")
                return
            if arg_low == "clear":
                if AD_BANNER_PATH.exists():
                    AD_BANNER_PATH.unlink(missing_ok=True)
                self._save_ad_config({"enabled": False})
                self._notify("Cleared saved AD details & banner image.")
                return
            if arg_low == "status":
                self._notify(f"End AD Status:\n{json.dumps(self.ad_config, indent=2)}")
                return
            target_lang = detect_language_from_text(arg) or self.pending_language or self.default_language
            saved_ad = self._save_ad_config(_parse_ad_details(arg, self.ad_config, language=target_lang))
            self.input_stage = ""
            self._notify(
                f"Saved & enabled End AD!\n"
                f"Brand: {saved_ad['brand']}\nHeadline: {saved_ad['headline']}\n"
                f"Voice line: {saved_ad['narration']}\nCTA: {saved_ad['cta']}\n"
                "(Will be added at the end of your next video — tap End AD: OFF or send /ad off anytime.)"
            )
            return

        if low in ("/channels", "channels"):
            conn = get_connection_status()
            lines = ["Publishing Channels Status:"] + [f"- {k.title()}: {v}" for k, v in conn.items()]
            self._notify("\n".join(lines))
            return

        if low.startswith("/topics") or low.startswith("topics:") or low.startswith("set topics"):
            if low.startswith("/topics"):
                arg = cmd[7:].strip()
            elif low.startswith("topics:"):
                arg = cmd[7:].strip()
            else:
                arg = cmd[10:].strip(" :")
            if not arg:
                self._notify(
                    f"Active news topics:\n{', '.join(self.custom_topics)}\n\n"
                    f"To update, send:\n/topics gold, share market, ipl, cricket, olympics, india, geopolitics\n"
                    f"Or reset to default: /topics reset"
                )
                return
            if arg.lower() == "reset":
                active = self._save_custom_topics(None)
                self._notify(f"Reset topics to default: {', '.join(active)}")
                return
            parsed = parse_topics_text(arg)
            if not parsed:
                self._notify("Could not read any topics. Example: /topics gold, share market, ipl, cricket, olympics")
                return
            active = self._save_custom_topics(parsed)
            self._notify(f"Saved news search topics:\n{', '.join(active)}\nFetching fresh news checklist now...")
            self.present_news_menu()
            return

        if low in ("cancel", "/cancel"):
            self._menu_handled = True
            self.input_stage = ""
            self._cancel_selection_timer()
            self._notify("Cancelled pending selection / auto-default timer.")
            return

        if low in ("change topics", "pick topics", "choose topics"):
            self.present_topic_menu(language=self.pending_language)
            return

        if low == "/status":
            exists = VIDEO_PATH.exists()
            title = ""
            if STORY_PATH.exists():
                title = json.loads(STORY_PATH.read_text(encoding="utf-8")).get("title", "")
            busy_line = f"\nBackground job: {self.current_stage}" if self.busy else "\nBackground job: Idle"
            ad_str = f"ON ({self.ad_config.get('brand') or 'Custom'})" if self.ad_config.get("enabled") else "OFF"
            self._notify(
                f"Current draft: {title or 'None'}\nVideo ready: {exists}"
                f"\nVoice: {self.voice_mode} | Template: {self.template_mode} | End AD: {ad_str}"
                f"\nActive topics: {', '.join(self.custom_topics)}{busy_line}"
            )
            return

        if low.startswith("/new"):
            arg = cmd[4:].strip()
            lang = detect_language_from_text(arg)
            arg_low = arg.lower()
            is_auto = "auto" in arg_low or "single" in arg_low
            count = 1 if "single" in arg_low else (self.min_stories if "auto" in arg_low else None)
            cleaned_hint = arg
            for token in ("hindi", "kannada", "tamil", "telugu", "english", "single", "auto"):
                cleaned_hint = re.sub(rf"\b{token}\b", "", cleaned_hint, flags=re.IGNORECASE)
            hint = cleaned_hint.strip() or None
            if is_auto:
                self.generate_and_send(category_hint=hint, language=lang, story_count=count)
            else:
                self.present_topic_menu(category_hint=hint, language=lang)
            return

        if low in ("post", "ok post", "approve", "publish", "ok"):
            self.input_stage = ""
            self.approve_and_post()
            return

        if low.startswith("/post"):
            arg = cmd[5:].strip()
            self.input_stage = ""
            targets = normalize_platforms(arg) if arg else list(SUPPORTED_PLATFORMS)
            self.approve_and_post(platforms=targets)
            return

        if low in ("retry", "/retry", "retry failed"):
            self.input_stage = ""
            self.retry_failed_post()
            return

        if low in ("/menu", "menu", "news list", "list", "show news", "next", "next news", "change news", "another news"):
            if low in ("next", "next news", "change news", "another news"):
                with self.lock:
                    if STORY_PATH.exists():
                        cur = json.loads(STORY_PATH.read_text(encoding="utf-8"))
                        for st_title in cur.get("story_titles") or [cur.get("title", "")]:
                            if st_title:
                                self.skipped_titles.append(st_title)
            self.present_news_menu()
            return

        # Guided AD text input handler
        if self.input_stage == "ad":
            target_lang = detect_language_from_text(cmd) or self.pending_language or self.default_language
            saved_ad = self._save_ad_config(_parse_ad_details(cmd, self.ad_config, language=target_lang))
            self.input_stage = ""
            self._notify(
                f"Saved & enabled End AD!\n"
                f"Brand: {saved_ad['brand']}\nHeadline: {saved_ad['headline']}\n"
                f"Voice line: {saved_ad['narration']}\nCTA: {saved_ad['cta']}\n"
                "Now send story numbers from your list or /new to generate!"
            )
            return

        # Step 1 handler: user is choosing news topics via comma-separated numbers or custom text
        if self.input_stage == "topics" and self.topic_choices:
            if low in ("0", "all", "skip", "default"):
                self.present_news_menu(
                    category_hint=self.pending_category_hint,
                    language=self.pending_language,
                    topics_override=self.topic_choices,
                )
                return
            if re.fullmatch(r"[\d\s,]+", cmd):
                nums = [int(n) - 1 for n in re.findall(r"\d+", cmd)]
                valid = [n for n in dict.fromkeys(nums) if 0 <= n < len(self.topic_choices)]
                if not valid:
                    self._notify(f"Please reply with valid numbers between 1 and {len(self.topic_choices)} (e.g. '1, 3, 5'), or '0' for all.")
                    return
                picked_topics = [self.topic_choices[n] for n in valid]
                self.present_news_menu(
                    category_hint=self.pending_category_hint,
                    language=self.pending_language,
                    topics_override=picked_topics,
                )
                return
            custom = parse_topics_text(cmd)
            if custom:
                self.present_news_menu(
                    category_hint=self.pending_category_hint,
                    language=self.pending_language,
                    topics_override=custom,
                )
                return

        # Step 2 handler: user is picking news stories via comma-separated numbers (e.g. '1, 2, 4, 6, 8')
        if self.pending_pool and re.fullmatch(r"[\d\s,]+", cmd):
            nums = [int(n) - 1 for n in re.findall(r"\d+", cmd)]
            valid = [n for n in dict.fromkeys(nums) if 0 <= n < len(self.pending_pool)]
            if valid:
                if len(valid) > self.max_stories:
                    self._notify(
                        f"You picked {len(valid)} stories — maximum is {self.max_stories} to stay inside Facebook's 90s Reel limit. "
                        f"Trimming to your first {self.max_stories} picks..."
                    )
                    valid = valid[: self.max_stories]
                self.selected_indices = set(valid)
                if len(self.selected_indices) >= self.min_stories:
                    self.generate_from_selection()
                else:
                    picked_str = ", ".join(str(n + 1) for n in valid)
                    self._notify(
                        f"You picked {len(self.selected_indices)}/{self.min_stories} stories ({picked_str}). "
                        f"Please reply with {self.min_stories} to {self.max_stories} comma-separated numbers (e.g. '1, 2, 3, 4, 5')."
                    )
                return
            self._notify(f"Please reply with comma-separated numbers between 1 and {len(self.pending_pool)} ({self.min_stories}-{self.max_stories} stories).")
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
                revised, provider = revise_story(current_story, cmd, candidates, handle=self.handle, ad_config=self.ad_config)
                self._check_stopped()
                tracker.update(f"2/4 Updated script via {provider}. Preparing audio...")
                report_lines = self._render_with_stop(revised, lambda s: tracker.update(f"3/4 {s}"))
                self._check_stopped()
                tracker.begin_upload("4/4 Uploading updated Reel to Telegram...")
                self._deliver_preview(revised, report_lines, provider)
                tracker.finish("Done! Review your updated video below.")

    @staticmethod
    def _build_retry_keyboard(failed_platforms: List[str]) -> dict:
        short = {"youtube": "YT", "facebook": "FB", "instagram": "IG"}
        top_row = []
        if failed_platforms:
            failed_lbl = "+".join(short.get(p, p.upper()) for p in failed_platforms)
            top_row.append({"text": f"Retry Failed ({failed_lbl})", "callback_data": "retry:failed"})
        top_row.append({"text": "Post All (IG+FB+YT)", "callback_data": "post:all"})
        return {
            "inline_keyboard": [
                top_row,
                *_PLATFORM_BUTTON_ROWS,
                [
                    {"text": "Make Funnier", "callback_data": "action:funny"},
                    {"text": "Serious Mode", "callback_data": "action:serious"},
                    {"text": "Next Digest", "callback_data": "action:next"},
                ],
            ]
        }

    def retry_failed_post(self) -> None:
        if not self.last_failed_platforms:
            self._notify("No failed platform upload pending retry. Tap Post All or use /post yt|fb|ig anytime.")
            return
        self.approve_and_post(platforms=list(self.last_failed_platforms))

    def approve_and_post(self, platforms: Optional[List[str]] = None) -> None:
        with self.lock:
            if not STORY_PATH.exists() or not VIDEO_PATH.exists():
                self._notify("No rendered video found to post. Send /new first.")
                return
            story = json.loads(STORY_PATH.read_text(encoding="utf-8"))
            target_list = normalize_platforms(platforms)
            target_lbl = ", ".join(p.title() for p in target_list)
            self.current_stage = f"Uploading approved Reel ({target_lbl})..."
            self._notify(f"Publishing approved Reel to: {target_lbl}...")
            results = publish_all(VIDEO_PATH, story, platforms=target_list)

            for plat, res in results.items():
                self.last_publish_results[plat] = res
                if res.startswith("FAILED"):
                    if plat not in self.last_failed_platforms:
                        self.last_failed_platforms.append(plat)
                elif plat in self.last_failed_platforms:
                    self.last_failed_platforms.remove(plat)

            sources = [s.get("name", "") for s in story.get("verification", {}).get("sources", [])]
            published_platforms = [k for k, v in results.items() if v.startswith("PUBLISHED")]
            if published_platforms:
                hist = HistoryStore(HISTORY_PATH)
                covered_titles = story.get("story_titles") or [story.get("title", "")]
                for st_title in covered_titles:
                    if st_title:
                        hist.record_story(
                            title=st_title,
                            category=story.get("category", "Digest"),
                            sources=sources,
                            platforms=published_platforms,
                        )
            push_state_to_gist_async()
            summary = "\n".join(f"- {k}: {v}" for k, v in results.items())
            header = "Approved & logged to no-repeat history!" if published_platforms else "Publish finished with errors (not logged to history):"
            all_published = all(
                self.last_publish_results.get(p, "").startswith("PUBLISHED") for p in SUPPORTED_PLATFORMS
            )
            reply_kb = (
                self._build_retry_keyboard(self.last_failed_platforms)
                if (self.last_failed_platforms or not all_published)
                else None
            )
            self._notify(f"{header}\n\nPlatform Status:\n{summary}", reply_markup=reply_kb)

    def _deliver_preview(self, story: dict, report_lines: List[str], provider: str) -> None:
        sources_short = ", ".join(s.get("name", "") for s in story.get("verification", {}).get("sources", []))
        scenes = story.get("scenes", [])
        hook_line = str(scenes[0].get("narration", "")).strip() if scenes else ""
        beat_line = str(scenes[1].get("narration", "")).strip() if len(scenes) > 1 else ""
        preview_bits = ""
        if hook_line:
            preview_bits += f"\nHook: {hook_line[:90]}"
        if beat_line:
            preview_bits += f"\nStory 1: {beat_line[:110]}"
        tg_caption = (
            f"{story.get('title', 'Draft Reel')}\n"
            f"Category: {story.get('category', 'News')} | LLM: {provider} | Rate: {story.get('rate', '+5%')}\n"
            f"Verified by: {sources_short}{preview_bits}\n\n"
            f"Pick platforms below (All / Only YT / FB / IG) or reply with an edit ('make it funnier', 'next news')."
        )
        if self.tg and self.chat_ids:
            for cid in self.chat_ids:
                try:
                    self.tg.send_video(cid, VIDEO_PATH, tg_caption, reply_markup=APPROVAL_KEYBOARD)
                    self.tg.send_message(cid, "Verification & Caption Preview:\n" + "\n".join(report_lines[:10]))
                except Exception as exc:
                    print(f"[TG] preview delivery failed for chat_id={cid}: {exc}", flush=True)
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
                    controller.present_topic_menu()
                except Exception as exc:
                    controller._notify(f"Scheduled run failed: {exc}")
        stop_event.wait(20.0)


def run_polling(controller: BotController, tg: TelegramClient) -> None:
    """Long-poll Telegram updates and start background 11 AM / 7 PM IST scheduler."""
    stop_event = threading.Event()
    sched = threading.Thread(target=_scheduler_loop, args=(controller, stop_event), daemon=True)
    sched.start()

    offset = 0
    controller._notify("Vibe Pettige Bot V5 online! Scheduled for 11:00 AM & 7:00 PM IST. Send /new anytime for the news checklist.")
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
                        if cb_chat not in controller.chat_ids:
                            continue
                        action = cb.get("data", "")
                        if action == "topic:all":
                            tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Fetching news for all topics..."})
                            controller.run_in_background(
                                controller.present_news_menu,
                                category_hint=controller.pending_category_hint,
                                language=controller.pending_language,
                                topics_override=controller.topic_choices,
                            )
                        elif action == "topic:auto5":
                            tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Generating default Top 5 video..."})
                            controller.run_in_background(
                                controller.generate_and_send,
                                category_hint=controller.pending_category_hint,
                                language=controller.pending_language,
                                story_count=controller.min_stories,
                            )
                        elif action == "sel:topics":
                            tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Opening topic picker..."})
                            controller.run_in_background(controller.present_topic_menu, language=controller.pending_language)
                        elif action == "sel:auto5":
                            controller.selected_indices = set(range(min(controller.min_stories, len(controller.pending_pool))))
                            if len(controller.selected_indices) >= controller.min_stories:
                                tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Auto-picking top 5 & generating video..."})
                                controller.run_in_background(controller.generate_from_selection)
                            else:
                                tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Not enough stories in list."})
                        elif action == "sel:refresh":
                            tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Refreshing news..."})
                            controller.run_in_background(controller.present_news_menu, language=controller.pending_language)
                        elif action == "sel:toggle_ad":
                            has_ad = bool(controller.ad_config.get("headline") or controller.ad_config.get("brand") or controller.ad_config.get("image_path"))
                            if not has_ad:
                                tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Send AD details first..."})
                                controller.handle_chat_command("/ad")
                            else:
                                new_on = not bool(controller.ad_config.get("enabled"))
                                controller._save_ad_config({**controller.ad_config, "enabled": new_on})
                                tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": f"End AD: {'ON' if new_on else 'OFF'}"})
                                if controller.menu_msg_id is not None:
                                    for cid in controller.chat_ids:
                                        tg.edit_reply_markup(cid, controller.menu_msg_id, controller._build_selection_keyboard())
                        elif action == "sel:set_ad":
                            tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Reply with your AD details!"})
                            controller.handle_chat_command("/ad")
                        else:
                            tg.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Got it! Working in background..."})
                            if action == "action:post" or action == "post:all":
                                controller.run_in_background(controller.approve_and_post)
                            elif action.startswith("post:"):
                                sel_plats = normalize_platforms(action.split(":", 1)[1])
                                controller.run_in_background(controller.approve_and_post, sel_plats)
                            elif action == "retry:failed":
                                controller.run_in_background(controller.retry_failed_post)
                            elif action == "action:next":
                                controller.run_in_background(controller.handle_chat_command, "next news")
                            elif action == "action:funny":
                                controller.run_in_background(
                                    controller.handle_chat_command,
                                    "make every scene funnier with punchy comedy reactions and witty headlines",
                                )
                            elif action == "action:serious":
                                controller.run_in_background(controller.handle_chat_command, "rewrite in a crisp serious news tone")
                            elif action == "action:cricket":
                                controller.run_in_background(controller.present_news_menu, category_hint="Cricket/IPL")
                            elif action == "action:single":
                                controller.run_in_background(controller.generate_and_send, story_count=1)
                            elif action.startswith("lang:"):
                                target_code = action.split(":", 1)[1]
                                lang_name = {"en": "English", "hi": "Hindi", "kn": "Kannada", "ta": "Tamil", "te": "Telugu"}.get(target_code, "English")
                                controller.run_in_background(controller.handle_chat_command, f"translate the whole video into {lang_name}")
                    elif msg:
                        msg_chat = str(msg.get("chat", {}).get("id", ""))
                        if msg_chat not in controller.chat_ids:
                            if msg_chat:
                                print(f"[TG] Unauthorized chat_id={msg_chat} messaged bot (add to TELEGRAM_CHAT_ID in .env)", flush=True)
                            continue
                        photos = msg.get("photo")
                        caption_txt = str(msg.get("caption") or "").strip()
                        if photos and (controller.input_stage == "ad" or caption_txt.lower().startswith("/ad")):
                            best_photo = photos[-1]
                            saved_p = tg.download_photo(str(best_photo.get("file_id", "")), AD_BANNER_PATH)
                            clean_cap = caption_txt[3:].strip() if caption_txt.lower().startswith("/ad") else caption_txt
                            target_lang = controller.pending_language or controller.default_language
                            base_cfg = _parse_ad_details(clean_cap, controller.ad_config, language=target_lang) if clean_cap else {**controller.ad_config, "enabled": True}
                            if saved_p:
                                base_cfg["image_path"] = str(saved_p)
                            saved_ad = controller._save_ad_config(base_cfg)
                            controller.input_stage = ""
                            controller._notify(
                                f"Saved AD photo & details! End AD is now ON.\n"
                                f"Brand: {saved_ad.get('brand') or 'Promo'} | CTA: {saved_ad.get('cta') or 'LINK IN BIO'}"
                            )
                            continue
                        text = msg.get("text", "").strip()
                        if text:
                            tlow = text.lower().strip()
                            if (
                                tlow in ("/start", "/help", "help", "/status", "/channels", "channels", "cancel", "/cancel", "/stop", "stop", "/abort", "abort", "/topics")
                                or tlow.startswith("/voice")
                                or tlow.startswith("/template")
                                or tlow in ("/ad", "/ad on", "/ad off", "/ad clear", "/ad status")
                            ):
                                controller.handle_chat_command(text)
                            else:
                                controller.run_in_background(controller.handle_chat_command, text)
            except urllib.error.HTTPError as exc:
                if exc.code == 409:
                    print("[TG] HTTP 409 Conflict: another telegram_bot instance is running; retrying in 8s...", flush=True)
                    time.sleep(8)
                else:
                    print(f"[TG] HTTP {exc.code} in polling loop: {exc}", flush=True)
                    time.sleep(5)
            except urllib.error.URLError:
                time.sleep(5)
            except Exception as exc:
                print(f"Polling loop error: {exc}")
                time.sleep(5)
    finally:
        stop_event.set()


_GIST_STATE_FILES = ("history.json", "bot_state.json", "ad_config.json")


def _gist_creds() -> Optional[tuple[str, str]]:
    gist_id = os.getenv("STATE_GIST_ID", "").strip()
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if gist_id and token:
        return gist_id, token
    return None


def sync_state_from_gist(data_dir: Optional[Path] = None) -> bool:
    """Restore persistent bot JSON files from a private GitHub Gist if configured."""
    creds = _gist_creds()
    if not creds:
        return False
    gist_id, token = creds
    target_dir = data_dir or DATA_DIR
    req = urllib.request.Request(
        f"https://api.github.com/gists/{gist_id}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "VibePettigeBot/5",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        files = payload.get("files") or {}
        restored = 0
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in _GIST_STATE_FILES:
            entry = files.get(name)
            if isinstance(entry, dict) and entry.get("content"):
                (target_dir / name).write_text(str(entry["content"]), encoding="utf-8")
                restored += 1
        print(f"[STATE] Synced {restored} file(s) from GitHub Gist {gist_id}", flush=True)
        return restored > 0
    except Exception as exc:
        print(f"[STATE] Gist restore skipped/failed: {exc}", flush=True)
        return False


def push_state_to_gist(data_dir: Optional[Path] = None) -> bool:
    """Persist bot JSON state files back to a private GitHub Gist if configured."""
    creds = _gist_creds()
    if not creds:
        return False
    gist_id, token = creds
    target_dir = data_dir or DATA_DIR
    files_payload: Dict[str, dict] = {}
    for name in _GIST_STATE_FILES:
        fp = target_dir / name
        if fp.exists():
            content = fp.read_text(encoding="utf-8").strip()
            if content:
                files_payload[name] = {"content": content}
    if not files_payload:
        return False
    body = json.dumps({"files": files_payload}).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.github.com/gists/{gist_id}",
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "VibePettigeBot/5",
        },
        method="PATCH",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return 200 <= getattr(resp, "status", 200) < 300
    except Exception as exc:
        print(f"[STATE] Gist push failed: {exc}", flush=True)
        return False


def push_state_to_gist_async() -> None:
    if _gist_creds():
        threading.Thread(target=push_state_to_gist, daemon=True).start()


def _start_health_server(controller: BotController, port: int) -> http.server.ThreadingHTTPServer:
    """Start lightweight /health HTTP server for cloud platform readiness probes."""

    class _HealthHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path not in ("/", "/health"):
                self.send_response(404)
                self.end_headers()
                return
            payload = json.dumps(
                {
                    "status": "ok",
                    "stage": controller.current_stage,
                    "voice": controller.voice_mode,
                    "template": controller.template_mode,
                    "busy": controller.busy,
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("0.0.0.0", port), _HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"[HEALTH] Listening on :{port}/health", flush=True)
    return server


def create_controller() -> tuple[BotController, Optional[TelegramClient]]:
    """Load .env, restore optional Gist state, and return (controller, tg_client)."""
    load_dotenv(BASE_DIR / ".env")
    sync_state_from_gist()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    tg = TelegramClient(token) if token and chat_id else None
    controller = BotController(tg=tg, chat_id=chat_id)
    return controller, tg


def main() -> None:
    parser = argparse.ArgumentParser(description="Daily Reel Telegram Bot & Scheduler")
    parser.add_argument("--run-once", action="store_true", help="Run one news selection + render cycle and exit")
    parser.add_argument("--category", default=None, help="Optional category filter (India, Geopolitics, Cricket/IPL)")
    args = parser.parse_args()

    controller, tg = create_controller()

    if args.run_once:
        controller.generate_and_send(category_hint=args.category)
        return

    if not tg:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env before starting Telegram bot.")

    health_port_raw = (os.getenv("PORT") or os.getenv("HEALTH_PORT") or "").strip()
    if health_port_raw.isdigit() and int(health_port_raw) > 0:
        _start_health_server(controller, int(health_port_raw))

    run_polling(controller, tg)


if __name__ == "__main__":
    main()
