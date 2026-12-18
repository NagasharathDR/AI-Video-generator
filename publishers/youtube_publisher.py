"""YouTube Shorts uploader using pure stdlib OAuth2 + Data API v3 resumable upload."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, Optional, Tuple


TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_INIT_URL = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"


def _load_client_creds(secrets_path: Path) -> Tuple[str, str]:
    raw = json.loads(secrets_path.read_text(encoding="utf-8"))
    block = raw.get("installed") or raw.get("web") or raw
    client_id = str(block.get("client_id", "")).strip()
    client_secret = str(block.get("client_secret", "")).strip()
    if not client_id or not client_secret:
        raise RuntimeError(f"Invalid YouTube OAuth client secrets file: {secrets_path}")
    return client_id, client_secret


def load_youtube_oauth(
    secrets_path: Path | None = None,
    token_path: Path | None = None,
) -> Optional[Tuple[str, str, str]]:
    """Return (client_id, client_secret, refresh_token) if YouTube OAuth is configured, else None."""
    env_refresh = os.getenv("YT_REFRESH_TOKEN", "").strip()
    env_cid = os.getenv("YT_CLIENT_ID", "").strip()
    env_csec = os.getenv("YT_CLIENT_SECRET", "").strip()

    sec_file = secrets_path or Path(os.getenv("YT_CLIENT_SECRETS", "client_secrets.json"))
    tok_file = token_path or Path(os.getenv("YT_TOKEN_FILE", "data/youtube_token.json"))

    if env_refresh and env_cid and env_csec:
        return env_cid, env_csec, env_refresh

    if not tok_file.exists():
        return None
    tok_data = json.loads(tok_file.read_text(encoding="utf-8"))
    refresh_token = str(tok_data.get("refresh_token") or env_refresh).strip()
    if not refresh_token:
        return None

    cid = str(tok_data.get("client_id") or env_cid).strip()
    csec = str(tok_data.get("client_secret") or env_csec).strip()
    if (not cid or not csec) and sec_file.exists():
        cid, csec = _load_client_creds(sec_file)
    if not cid or not csec:
        return None
    return cid, csec, refresh_token


def _exchange_refresh_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="ignore")[:300]
        raise RuntimeError(f"YouTube OAuth refresh failed HTTP {exc.code}: {detail}") from exc
    access = str(data.get("access_token", "")).strip()
    if not access:
        raise RuntimeError(f"YouTube OAuth refresh did not return access_token: {data}")
    return access


def _build_youtube_metadata(story: dict) -> Dict[str, object]:
    raw_title = str(story.get("title", "Daily News Brief")).replace("\n", " ").strip()
    if "#shorts" not in raw_title.lower():
        base = raw_title[:88].rstrip()
        title = f"{base} #Shorts"
    else:
        title = raw_title[:100]

    caption = str(story.get("caption", raw_title)).strip()
    sources = ", ".join(
        s.get("name", "") for s in story.get("verification", {}).get("sources", []) if s.get("name")
    )
    desc_parts = [caption]
    if sources:
        desc_parts.append(f"Sources: {sources}")
    if "#shorts" not in caption.lower():
        desc_parts.append("#Shorts #DailyNews #IndiaNews")
    description = "\n\n".join(p for p in desc_parts if p)[:4900]

    privacy = os.getenv("YT_PRIVACY_STATUS", "public").strip().lower()
    if privacy not in ("public", "unlisted", "private"):
        privacy = "public"

    return {
        "snippet": {
            "title": title,
            "description": description,
            "tags": ["Shorts", "India News", "Daily News", str(story.get("category", "News"))],
            "categoryId": "25",  # News & Politics
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }


def publish_youtube_short(
    video_path: Path,
    story: dict,
    secrets_path: Path | None = None,
    token_path: Path | None = None,
) -> str:
    """Upload MP4 to YouTube Shorts via Data API v3 resumable upload."""
    creds = load_youtube_oauth(secrets_path=secrets_path, token_path=token_path)
    if not creds:
        sec_file = secrets_path or Path(os.getenv("YT_CLIENT_SECRETS", "client_secrets.json"))
        if sec_file.exists():
            return "NOT_CONNECTED (Run `python auth_youtube.py` once to authorize YouTube upload)"
        return "NOT_CONNECTED (Add client_secrets.json + run `python auth_youtube.py`, or set YT_REFRESH_TOKEN)"

    client_id, client_secret, refresh_token = creds
    access_token = _exchange_refresh_token(client_id, client_secret, refresh_token)
    meta = _build_youtube_metadata(story)
    video_bytes = video_path.read_bytes()
    file_size = len(video_bytes)

    init_req = urllib.request.Request(
        UPLOAD_INIT_URL,
        data=json.dumps(meta).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": "video/mp4",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(init_req, timeout=30) as resp:
            upload_url = resp.headers.get("Location") or ""
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="ignore")[:300]
        raise RuntimeError(f"YouTube upload init failed HTTP {exc.code}: {detail}") from exc

    if not upload_url:
        raise RuntimeError("YouTube did not return a resumable upload Location header.")

    put_req = urllib.request.Request(
        upload_url,
        data=video_bytes,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Length": str(file_size),
            "Content-Type": "video/mp4",
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(put_req, timeout=300) as resp:
            res_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="ignore")[:300]
        raise RuntimeError(f"YouTube video upload failed HTTP {exc.code}: {detail}") from exc

    vid = str(res_data.get("id", "")).strip()
    actual_privacy = res_data.get("status", {}).get("privacyStatus", meta["status"]["privacyStatus"])
    return f"PUBLISHED (https://youtube.com/shorts/{vid} | privacy={actual_privacy})"
