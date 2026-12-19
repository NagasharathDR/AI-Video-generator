"""Instagram Reels & Facebook Page Reels publishers via Meta Graph API Resumable Upload."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def _graph_version() -> str:
    return os.getenv("META_GRAPH_VERSION", "v21.0").strip() or "v21.0"


def _post_form(url: str, params: dict, bearer: str | None = None, timeout: int = 30) -> dict:
    body = urllib.parse.urlencode(params).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="ignore")[:350]
        raise RuntimeError(f"Meta Graph API HTTP {exc.code}: {detail}") from exc


def _get_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="ignore")[:350]
        raise RuntimeError(f"Meta Graph API HTTP {exc.code}: {detail}") from exc


def _query_rupload_offset(upload_uri: str, access_token: str) -> int | None:
    try:
        req = urllib.request.Request(
            upload_uri,
            headers={"Authorization": f"OAuth {access_token}"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if "offset" in data:
                return int(data["offset"])
    except Exception:
        pass
    return None


def _upload_binary_rupload(
    upload_uri: str,
    video_bytes: bytes,
    access_token: str,
    content_type: str = "application/octet-stream",
    chunk_size: int | None = 524_288,
) -> dict:
    """Upload MP4 bytes (single POST when chunk_size is None, else chunked) with retry/resume."""
    total_size = len(video_bytes)
    effective_chunk = total_size if (chunk_size is None or chunk_size <= 0) else chunk_size
    offset = 0
    last_resp: dict = {"success": True}
    while offset < total_size or total_size == 0:
        chunk = video_bytes[offset : offset + effective_chunk]
        req = urllib.request.Request(
            upload_uri,
            data=chunk,
            headers={
                "Authorization": f"OAuth {access_token}",
                "offset": str(offset),
                "file_size": str(total_size),
                "Content-Type": content_type,
            },
            method="POST",
        )
        resumed_at_srv = False
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    last_resp = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="ignore")[:350]
                if exc.code >= 500 and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise RuntimeError(f"Meta rupload binary failed HTTP {exc.code}: {detail}") from exc
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
                if attempt >= 2:
                    raise RuntimeError(f"Meta rupload network failed at offset={offset}: {exc}") from exc
                time.sleep(1.5 * (attempt + 1))
                srv_off = _query_rupload_offset(upload_uri, access_token)
                if srv_off is not None and srv_off > offset:
                    offset = srv_off
                    resumed_at_srv = True
                    break

        if total_size == 0:
            break
        if not resumed_at_srv:
            offset += len(chunk)
    return last_resp


def publish_instagram_reel(
    video_path: Path,
    caption: str,
    ig_user_id: str,
    access_token: str,
    poll_interval: float = 4.0,
    max_polls: int = 45,
) -> str:
    """Publish local MP4 to Instagram Reels via single-POST resumable container upload + publish."""
    ver = _graph_version()
    base = f"https://graph.facebook.com/{ver}"

    # 1) Create resumable REELS container
    init_res = _post_form(
        f"{base}/{ig_user_id}/media",
        {
            "media_type": "REELS",
            "upload_type": "resumable",
            "share_to_feed": "true",
            "caption": caption[:2200],
            "access_token": access_token,
        },
    )
    container_id = str(init_res.get("id", "")).strip()
    upload_uri = str(init_res.get("uri", "")).strip()
    if not container_id or not upload_uri:
        raise RuntimeError(f"Instagram container init failed: {init_res}")

    # 2) Upload full local video bytes in one POST (ig-api-upload expects octet-stream offset=0)
    rupload_err = ""
    try:
        up_res = _upload_binary_rupload(
            upload_uri,
            video_path.read_bytes(),
            access_token,
            content_type="application/octet-stream",
            chunk_size=None,
        )
        if not up_res.get("success", True):
            raise RuntimeError(f"Instagram binary upload rejected: {up_res}")
    except RuntimeError as exc:
        if "ProcessingFailedError" not in str(exc):
            raise
        rupload_err = str(exc)

    # 3) Poll container status until FINISHED (fail fast after 4 checks if rupload returned ProcessingFailedError)
    status_code = ""
    effective_polls = min(max_polls, 4) if rupload_err else max_polls
    for _ in range(effective_polls):
        q = urllib.parse.urlencode({"fields": "status_code,status", "access_token": access_token})
        st = _get_json(f"{base}/{container_id}?{q}")
        status_code = str(st.get("status_code", "")).upper()
        if status_code == "FINISHED":
            break
        if status_code in ("ERROR", "EXPIRED"):
            extra = f" | rupload_err={rupload_err}" if rupload_err else ""
            raise RuntimeError(f"Instagram processing failed ({status_code}): {st}{extra}")
        time.sleep(poll_interval)
    else:
        extra = f" | rupload_err={rupload_err}" if rupload_err else ""
        raise RuntimeError(f"Instagram container processing timed out (last status={status_code}){extra}")

    # 4) Publish Reel
    pub_res = _post_form(
        f"{base}/{ig_user_id}/media_publish",
        {"creation_id": container_id, "access_token": access_token},
    )
    media_id = str(pub_res.get("id", "")).strip()
    return f"PUBLISHED (ig_media_id={media_id or container_id})"


def _resolve_fb_page_token(page_id: str, fallback_token: str) -> str:
    explicit_page_tok = os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip()
    if explicit_page_tok:
        return explicit_page_tok
    # If META_ACCESS_TOKEN is a User token, attempt to fetch the Page token seamlessly
    ver = _graph_version()
    try:
        q = urllib.parse.urlencode({"fields": "access_token", "access_token": fallback_token})
        res = _get_json(f"https://graph.facebook.com/{ver}/{page_id}?{q}", timeout=12)
        if res.get("access_token"):
            return str(res["access_token"])
    except Exception:
        pass
    return fallback_token


def publish_facebook_reel(
    video_path: Path,
    caption: str,
    page_id: str,
    access_token: str,
) -> str:
    """Publish local MP4 to Facebook Page Reels via start -> rupload -> finish."""
    ver = _graph_version()
    page_token = _resolve_fb_page_token(page_id, access_token)
    endpoint = f"https://graph.facebook.com/{ver}/{page_id}/video_reels"

    # 1) Start session
    start_res = _post_form(endpoint, {"upload_phase": "start"}, bearer=page_token)
    video_id = str(start_res.get("video_id", "")).strip()
    upload_url = str(start_res.get("upload_url", "")).strip()
    if not video_id or not upload_url:
        raise RuntimeError(f"Facebook Reel start failed: {start_res}")

    # 2) Upload local video bytes to rupload.facebook.com
    up_res = _upload_binary_rupload(upload_url, video_path.read_bytes(), page_token)
    if not up_res.get("success", True):
        raise RuntimeError(f"Facebook binary upload rejected: {up_res}")

    # 3) Finish & publish Reel
    fin_res = _post_form(
        endpoint,
        {
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption[:2200],
        },
        bearer=page_token,
    )
    if not fin_res.get("success", True):
        raise RuntimeError(f"Facebook Reel finish failed: {fin_res}")
    return f"PUBLISHED (fb_video_id={video_id})"
