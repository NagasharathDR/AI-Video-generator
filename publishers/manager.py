"""Phase 2 multi-platform publishing orchestrator (Instagram, Facebook, YouTube)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict

from publishers.meta_publisher import publish_facebook_reel, publish_instagram_reel
from publishers.youtube_publisher import publish_youtube_short


def get_connection_status() -> Dict[str, str]:
    """Return human-readable readiness for Instagram, Facebook, and YouTube."""
    meta_tok = os.getenv("META_ACCESS_TOKEN", "").strip()
    ig_id = os.getenv("IG_USER_ID", "").strip()
    fb_id = os.getenv("FB_PAGE_ID", "").strip()
    fb_tok = os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip() or meta_tok

    yt_tok_file = Path(os.getenv("YT_TOKEN_FILE", "data/youtube_token.json"))
    yt_sec_file = Path(os.getenv("YT_CLIENT_SECRETS", "client_secrets.json"))
    has_yt_env = bool(os.getenv("YT_REFRESH_TOKEN", "").strip() and os.getenv("YT_CLIENT_ID", "").strip() and os.getenv("YT_CLIENT_SECRET", "").strip())

    status = {
        "instagram": "CONNECTED" if (meta_tok and ig_id) else "NOT_CONNECTED (set META_ACCESS_TOKEN + IG_USER_ID)",
        "facebook": "CONNECTED" if (fb_tok and fb_id) else "NOT_CONNECTED (set META_ACCESS_TOKEN or FB_PAGE_ACCESS_TOKEN + FB_PAGE_ID)",
    }
    if has_yt_env or yt_tok_file.exists():
        status["youtube"] = "CONNECTED"
    elif yt_sec_file.exists():
        status["youtube"] = "NEEDS_AUTH (run: .\\.venv\\Scripts\\python.exe auth_youtube.py)"
    else:
        status["youtube"] = "NOT_CONNECTED (add client_secrets.json + run auth_youtube.py)"
    return status


def publish_all(video_path: Path, story: dict) -> Dict[str, str]:
    """Publish an approved Reel to all configured platforms cleanly and independently."""
    results: Dict[str, str] = {}
    caption = str(story.get("caption") or story.get("title") or "").strip()

    meta_tok = os.getenv("META_ACCESS_TOKEN", "").strip()
    ig_id = os.getenv("IG_USER_ID", "").strip()
    fb_id = os.getenv("FB_PAGE_ID", "").strip()
    fb_tok = os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip() or meta_tok

    if meta_tok and ig_id:
        try:
            results["instagram"] = publish_instagram_reel(video_path, caption, ig_id, meta_tok)
        except Exception as exc:
            results["instagram"] = f"FAILED ({exc})"
    else:
        results["instagram"] = "NOT_CONNECTED (Phase 2: set META_ACCESS_TOKEN + IG_USER_ID)"

    if fb_tok and fb_id:
        try:
            results["facebook"] = publish_facebook_reel(video_path, caption, fb_id, fb_tok)
        except Exception as exc:
            results["facebook"] = f"FAILED ({exc})"
    else:
        results["facebook"] = "NOT_CONNECTED (Phase 2: set META_ACCESS_TOKEN + FB_PAGE_ID)"

    try:
        results["youtube"] = publish_youtube_short(video_path, story)
    except Exception as exc:
        results["youtube"] = f"FAILED ({exc})"

    return results
