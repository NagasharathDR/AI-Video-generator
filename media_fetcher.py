"""Legal-safe real photo & bundled realistic prop resolver (topic-first matching)."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

from PIL import Image

PROPS_DIR = Path(__file__).resolve().parent / "assets" / "props"
VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".m4v"}

# Interactive data/poll visuals keep their native animated vector cards rather than static photos
INTERACTIVE_ONLY_VISUALS = {"counter", "meme_pop", "interactive_poll"}

GENERAL_TECH_QUERIES = (
    "server room lights",
    "modern software developer screen",
    "abstract digital light waves",
    "futuristic city skyline night",
)


def is_video_asset(path: Optional[Path]) -> bool:
    return bool(path is not None and path.suffix.lower() in VIDEO_EXTENSIONS)

VISUAL_TO_PROP: Dict[str, str] = {
    "cricket_ipl": "cricket_ipl.png",
    "geo_globe": "geo_globe.png",
    "economy_chart": "economy_chart.png",
    "alert_plane": "aviation_flight.png",
    "india_hubs": "india_news.png",
    "cloud_error": "tech_cloud.png",
    "check_takeoff": "aviation_flight.png",
    "question_cta": "breaking_alert.png",
}

TOPIC_RULES: list[tuple[tuple[str, ...], str, str]] = [
    (
        ("schedule", "dates", "calendar", "march", "april", "may", "june", "season", "deadline", "fixture", "starts"),
        "calendar_schedule.png",
        "calendar schedule clock",
    ),
    (
        ("court", "supreme", "high court", "judge", "bail", "verdict", "legal", "case", "sc ", "hc ", "law", "petition"),
        "court_law.png",
        "judge gavel court justice",
    ),
    (
        ("ipl", "cricket", "bcci", "wicket", "auction", "bat", "bowler", "stadium", "kohli", "rohit", "stokes", "pathirana", "csk", "mi ", "rcb", "kkr", "test", "odi", "t20"),
        "cricket_ipl.png",
        "cricket stadium night",
    ),
    (
        ("flight", "airline", "airport", "dgca", "indigo", "air india", "aviation", "plane", "jet", "runway"),
        "aviation_flight.png",
        "commercial airplane airport runway",
    ),
    (
        ("isro", "rocket", "satellite", "space", "orbit", "nasa", "moon", "mars", "launch"),
        "science_space.png",
        "rocket space satellite orbit",
    ),
    (
        ("rescue", "flood", "earthquake", "cyclone", "disaster", "ndrf", "emergency", "mine", "evacuate", "fire", "accident"),
        "rescue_emergency.png",
        "emergency rescue responders",
    ),
    (
        ("oil", "crude", "petrol", "diesel", "fuel", "lpg", "opec", "hormuz", "pipeline", "energy", "solar", "gas", "tanker"),
        "energy_oil.png",
        "oil tanker ship energy",
    ),
    (
        ("olympics", "chess", "badminton", "football", "fifa", "hockey", "champion", "trophy", "tournament", "medal"),
        "sports_trophy.png",
        "sports stadium trophy",
    ),
    (
        ("robot", "robotics", "humanoid", "drone", "autonomous", "automation"),
        "science_space.png",
        "humanoid robot technology",
    ),
    (
        ("smartphone", "mobile", "whatsapp", "instagram", "iphone", "android", "app", "social media"),
        "india_news.png",
        "smartphone mobile application",
    ),
    (
        ("cyber", "hack", "hacker", "scam", "fraud", "ransomware", "password", "breach", "privacy"),
        "breaking_alert.png",
        "cybersecurity digital network",
    ),
    (
        ("chip", "chips", "semiconductor", "gpu", "nvidia", "processor", "silicon", "intel", "amd"),
        "tech_cloud.png",
        "computer processor microchip",
    ),
    (
        ("ai", "tech", "cloud", "microsoft", "azure", "server", "digital", "software", "upi", "google", "openai", "gemini", "chatgpt", "startup"),
        "tech_cloud.png",
        "server room lights",
    ),
    (
        ("parliament", "modi", "minister", "cabinet", "lok sabha", "rajya sabha", "election", "bill", "scheme", "yojana", "policy", "govt", "government"),
        "parliament_govt.png",
        "new delhi parliament building",
    ),
    (
        ("geopolitics", "g20", "summit", "trade", "trump", "putin", "xi", "ukraine", "russia", "china", "us ", "usa", "world", "foreign", "border", "war"),
        "geo_globe.png",
        "planet earth globe space",
    ),
    (
        ("car", "cars", "auto", "automobile", "ev", "electric vehicle", "mercedes", "bmw", "audi", "tesla", "maruti", "tata", "mahindra", "suv", "sedan", "vehicle"),
        "economy_chart.png",
        "luxury car showroom automobile",
    ),
    (
        ("sensex", "nifty", "stock", "market", "rbi", "rupee", "inflation", "gdp", "tax", "tariff", "fta", "trade", "import", "export", "economy", "bank", "gold", "crore", "billion", "lakh", "price", "prices"),
        "economy_chart.png",
        "stock market finance chart",
    ),
    (
        ("india", "delhi", "state"),
        "india_news.png",
        "new delhi india architecture",
    ),
]


def _has_term(text: str, terms: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(t.strip())}\b", text) for t in terms)


def _extract_topic_query(scene: dict) -> str:
    explicit = str(scene.get("image_query", "")).strip()
    if explicit:
        return explicit
    text = f"{scene.get('tag', '')} {scene.get('headline', '')} {scene.get('narration', '')}".lower()
    for terms, _prop, default_q in TOPIC_RULES:
        if _has_term(text, terms):
            if default_q == "server room lights":
                hl_sig = int(hashlib.sha1(str(scene.get("headline", "")).encode("utf-8")).hexdigest()[:6], 16)
                return GENERAL_TECH_QUERIES[hl_sig % len(GENERAL_TECH_QUERIES)]
            return default_q
    words = re.findall(r"[a-z]{4,}", f"{scene.get('tag', '')} {scene.get('headline', '')}".lower())
    return " ".join(words[:3]) or "breaking news studio"


def _match_topic_prop(scene: dict) -> Optional[str]:
    """Match the best bundled prop based on actual scene content BEFORE checking visual name."""
    text = f"{scene.get('tag', '')} {scene.get('headline', '')} {scene.get('narration', '')} {scene.get('image_query', '')}".lower()
    for terms, prop_name, _q in TOPIC_RULES:
        if _has_term(text, terms):
            return prop_name
    return VISUAL_TO_PROP.get(str(scene.get("visual", "")).strip())


_UNSAFE_IMAGE_TERMS = (
    "person", "people", "human", "face", "faces", "portrait", "selfie", "man", "woman",
    "men", "women", "boy", "girl", "politician", "minister", "cricketer", "player", "actor",
    "celebrity", "modi", "rahul", "trump", "putin", "biden", "xi", "kohli", "rohit", "dhoni",
    "stokes", "pathirana", "bcci", "ipl", "csk", "rcb", "kkr", "logo", "logos", "brand",
    "trademark", "watermark", "text", "words", "caption", "jersey",
)


def _save_validated_image_bytes(raw: bytes, dest: Path) -> Optional[Path]:
    """Write raw image bytes to `dest`, verify with Pillow, and normalize to RGB JPEG/PNG."""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        with Image.open(dest) as im:
            im.verify()
        return dest
    except Exception:
        if dest.exists():
            dest.unlink(missing_ok=True)
        return None


def _download_valid_image(img_url: str, dest: Path) -> Optional[Path]:
    try:
        req = urllib.request.Request(img_url, headers={"User-Agent": "DailyNewsReels/4.0 (https://github.com)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
        return _save_validated_image_bytes(raw, dest)
    except Exception:
        return None


def _build_safe_ai_prompt(scene: dict) -> str:
    """Sanitize LLM prompt into a strictly generic, person-free, logo-free 3D studio description."""
    raw = str(scene.get("ai_image_prompt") or scene.get("image_query") or "").strip()
    cleaned = raw
    for term in _UNSAFE_IMAGE_TERMS:
        cleaned = re.sub(rf"\b{re.escape(term)}\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,.-")
    if len(cleaned) < 8:
        cleaned = _extract_topic_query(scene)
    return (
        f"{cleaned}, 3D editorial newsroom illustration, dark navy broadcast studio lighting, "
        "sharp focus, no people, no human faces, no logos, no text, no watermarks"
    )


def _generate_pollinations_image(prompt: str, dest: Path) -> Optional[Path]:
    """Generate a generic scene image via Pollinations.ai (requires POLLINATIONS_API_KEY for watermark-free output)."""
    q = urllib.parse.quote(prompt)
    api_key = os.getenv("POLLINATIONS_API_KEY", "").strip()
    if api_key:
        url = f"https://gen.pollinations.ai/image/{q}?width=768&height=432&nologo=true&safe=true"
        headers = {"Authorization": f"Bearer {api_key}", "User-Agent": "DailyNewsReels/4.0"}
    elif os.getenv("ALLOW_ANON_POLLINATIONS", "").strip().lower() in ("1", "true", "yes"):
        url = f"https://image.pollinations.ai/prompt/{q}?width=768&height=432&nologo=true&safe=true"
        headers = {"User-Agent": "DailyNewsReels/4.0"}
    else:
        # Anonymous image.pollinations.ai stamps a corner watermark that Vision Gate rejects; skip wasted fetch
        return None
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = resp.read()
        return _save_validated_image_bytes(raw, dest)
    except Exception:
        return None


def _generate_cloudflare_flux_image(prompt: str, dest: Path) -> Optional[Path]:
    """Generate a generic scene image via Cloudflare Workers AI (@cf/black-forest-labs/flux-1-schnell)."""
    acct_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if not acct_id or not token:
        return None
    url = f"https://api.cloudflare.com/client/v4/accounts/{acct_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    body = json.dumps({"prompt": prompt, "steps": 4}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "DailyNewsReels/4.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            ctype = str(resp.headers.get("Content-Type", "")).lower()
            raw = resp.read()
        if "application/json" in ctype or raw.lstrip().startswith(b"{"):
            data = json.loads(raw.decode("utf-8"))
            b64 = data.get("result", {}).get("image") or data.get("image")
            if not b64:
                return None
            raw = base64.b64decode(b64)
        return _save_validated_image_bytes(raw, dest)
    except Exception:
        return None


def _fetch_pixabay_photo(query: str, cache_dir: Path) -> Optional[Path]:
    api_key = os.getenv("PIXABAY_API_KEY", "").strip()
    if not api_key or not query:
        return None
    slug = hashlib.sha1(query.encode("utf-8")).hexdigest()[:12]
    dest = cache_dir / f"pixabay_{slug}.jpg"
    if dest.exists() and dest.stat().st_size > 2000:
        return dest
    try:
        q = urllib.parse.quote_plus(query)
        url = f"https://pixabay.com/api/?key={api_key}&q={q}&image_type=photo&orientation=horizontal&safesearch=true&per_page=3"
        req = urllib.request.Request(url, headers={"User-Agent": "DailyNewsReels/2.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        hits = data.get("hits", [])
        if not hits:
            return None
        img_url = hits[0].get("webformatURL") or hits[0].get("largeImageURL")
        return _download_valid_image(img_url, dest) if img_url else None
    except Exception:
        return None


def _fetch_pexels_photo(query: str, cache_dir: Path) -> Optional[Path]:
    api_key = os.getenv("PEXELS_API_KEY", "").strip()
    if not api_key or not query:
        return None
    slug = hashlib.sha1(query.encode("utf-8")).hexdigest()[:12]
    dest = cache_dir / f"pexels_{slug}.jpg"
    if dest.exists() and dest.stat().st_size > 2000:
        return dest
    try:
        q = urllib.parse.quote_plus(query)
        url = f"https://api.pexels.com/v1/search?query={q}&per_page=3&orientation=landscape"
        req = urllib.request.Request(
            url,
            headers={"Authorization": api_key, "User-Agent": "DailyNewsReels/2.0"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        photos = data.get("photos", [])
        if not photos:
            return None
        img_url = photos[0].get("src", {}).get("large") or photos[0].get("src", {}).get("medium")
        return _download_valid_image(img_url, dest) if img_url else None
    except Exception:
        return None


def _fetch_openverse_candidates(query: str, limit: int = 5) -> List[dict]:
    """Return up to `limit` strictly CC0 / PDM candidates from Openverse (no API key required)."""
    if not query or os.getenv("ENABLE_OPENVERSE_CC0", "true").strip().lower() in ("0", "false", "no"):
        return []
    try:
        q = urllib.parse.quote_plus(query)
        url = f"https://api.openverse.org/v1/images/?q={q}&license=cc0,pdm&page_size={max(limit, 6)}"
        req = urllib.request.Request(url, headers={"User-Agent": "DailyNewsReels/4.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        out: List[dict] = []
        for item in data.get("results", []):
            lic = str(item.get("license", "")).lower()
            if lic not in ("cc0", "pdm"):
                continue
            thumb = item.get("thumbnail") or item.get("url")
            full = item.get("url") or thumb
            if not thumb:
                continue
            out.append(
                {
                    "thumb_url": thumb,
                    "full_url": full,
                    "title": str(item.get("title", "")).strip(),
                    "license": lic,
                }
            )
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def _download_thumb_jpeg(img_url: str, max_side: int = 384) -> Optional[bytes]:
    """Download an image URL in-memory and resize to compact JPEG bytes for Vision inspection."""
    try:
        req = urllib.request.Request(img_url, headers={"User-Agent": "DailyNewsReels/4.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
        with Image.open(io.BytesIO(raw)) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=80)
            return buf.getvalue()
    except Exception:
        return None


def _parse_vision_index(txt: str, count: int) -> Optional[int]:
    match = re.search(r"\{.*\}", txt.strip(), flags=re.DOTALL)
    if not match:
        return None
    parsed = json.loads(match.group(0))
    idx = int(parsed.get("index", -1))
    return idx if 0 <= idx < count else -1


def _build_vision_prompt(scene: dict, count: int) -> str:
    headline = str(scene.get("headline", "")).replace("\n", " ").strip()
    tag = str(scene.get("tag", "")).strip()
    narration = str(scene.get("narration", "")).strip()
    query = str(scene.get("ai_image_prompt") or scene.get("image_query") or "").strip()
    return (
        f"You are verifying candidate visual(s) for a vertical news Reel scene.\n"
        f"Tag: {tag}\n"
        f"Headline: {headline}\n"
        f"Narration: {narration}\n"
        f"Intended visual description: {query}\n\n"
        f"Below are {count} numbered candidate image(s) (0 to {count - 1}).\n"
        f"Pick the SINGLE best candidate index that cleanly illustrates this news scene, "
        f"with NO recognizable real people or faces, NO brand logos, NO watermarks, and NO garbled or dense text.\n"
        f"If NONE cleanly fit or any rule is violated, return -1.\n"
        f"Respond ONLY with JSON: {{\"index\": <integer from -1 to {count - 1}>, \"reason\": \"short reason\"}}"
    )


def _call_gemini_vision_pick(scene: dict, candidates: List[dict], thumbs: List[bytes]) -> Optional[int]:
    """Ask Gemini Flash Vision to pick index 0..N-1, -1 to reject, or None on provider failure."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    parts: List[dict] = [{"text": _build_vision_prompt(scene, len(thumbs))}]
    for idx, img_bytes in enumerate(thumbs):
        title = candidates[idx].get("title", "")
        parts.append({"text": f"Candidate {idx} ({title[:60]}):"})
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(img_bytes).decode("ascii")}})

    primary = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite").strip()
    models: List[str] = []
    for m in (primary, "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-flash-latest"):
        if m and m not in models:
            models.append(m)

    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 256, "responseMimeType": "application/json"},
        }
        try:
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            txt = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = _parse_vision_index(txt, len(thumbs))
            if parsed is not None:
                return parsed
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 429, 500, 502, 503, 504):
                continue
            return None
        except Exception:
            continue
    return None


def _call_openrouter_vision_pick(scene: dict, candidates: List[dict], thumbs: List[bytes]) -> Optional[int]:
    """OpenRouter multimodal free Vision fallback when Gemini Vision hits quota or outage."""
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        return None

    content: List[dict] = [{"type": "text", "text": _build_vision_prompt(scene, len(thumbs))}]
    for idx, img_bytes in enumerate(thumbs):
        title = candidates[idx].get("title", "")
        b64 = base64.b64encode(img_bytes).decode("ascii")
        content.append({"type": "text", "text": f"Candidate {idx} ({title[:60]}):"})
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    primary = os.getenv("OPENROUTER_VISION_MODEL", "google/gemma-4-31b-it:free").strip()
    models: List[str] = []
    for m in (primary, "google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free"):
        if m and m not in models:
            models.append(m)

    for model in models:
        payload = {
            "model": model,
            "temperature": 0.1,
            "max_tokens": 200,
            "messages": [{"role": "user", "content": content}],
        }
        try:
            req = urllib.request.Request(
                "https://openrouter.ai/api/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://localhost",
                    "X-Title": "DailyIndiaReels",
                },
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            txt = data["choices"][0]["message"]["content"]
            parsed = _parse_vision_index(txt, len(thumbs))
            if parsed is not None:
                return parsed
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 429, 500, 502, 503, 504):
                continue
            return None
        except Exception:
            continue
    return None


def _call_vision_pick(scene: dict, candidates: List[dict], thumbs: List[bytes]) -> int:
    """Multi-LLM Vision chain: try Gemini Flash Vision first, then OpenRouter Vision on outage."""
    gem_res = _call_gemini_vision_pick(scene, candidates, thumbs)
    if gem_res is not None:
        return gem_res
    or_res = _call_openrouter_vision_pick(scene, candidates, thumbs)
    return or_res if or_res is not None else -1


def pick_best_image_with_vision(scene: dict, candidates: List[dict]) -> Optional[dict]:
    """Download up to 5 thumbnails and filter with Multi-LLM Vision; return None if none fit."""
    if not candidates:
        return None
    valid_cands: List[dict] = []
    thumbs: List[bytes] = []
    for cand in candidates[:5]:
        url = cand.get("thumb_url") or cand.get("full_url")
        if not url:
            continue
        tb = _download_thumb_jpeg(url)
        if tb:
            valid_cands.append(cand)
            thumbs.append(tb)
    if not valid_cands:
        return None

    vision_enabled = os.getenv("ENABLE_VISION_IMAGE_CHECK", "true").strip().lower() not in ("0", "false", "no")
    if not vision_enabled:
        return valid_cands[0]

    chosen_idx = _call_vision_pick(scene, valid_cands, thumbs)
    if 0 <= chosen_idx < len(valid_cands):
        return valid_cands[chosen_idx]
    return None


def _verify_generated_image_with_vision(scene: dict, img_path: Path) -> bool:
    """Check an AI-generated image via Multi-LLM Vision to block faces, logos, text, or mismatches."""
    if os.getenv("ENABLE_VISION_IMAGE_CHECK", "true").strip().lower() in ("0", "false", "no"):
        return True
    try:
        with Image.open(img_path) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((384, 384), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=82)
            thumb = buf.getvalue()
    except Exception:
        return False
    idx = _call_vision_pick(scene, [{"title": _build_safe_ai_prompt(scene)}], [thumb])
    return idx == 0


def _fetch_ai_generic_image(scene: dict, cache_dir: Path) -> Optional[Path]:
    """Generate a person-free, logo-free generic visual via free AI providers + Vision gate."""
    if os.getenv("ENABLE_AI_IMAGE_GEN", "true").strip().lower() in ("0", "false", "no"):
        return None
    prompt = _build_safe_ai_prompt(scene)
    headline_key = str(scene.get("headline", "")).strip()
    slug = hashlib.sha1(f"{prompt}|{headline_key}".encode("utf-8")).hexdigest()[:12]
    dest = cache_dir / f"ai_gen_{slug}.jpg"
    rej_marker = cache_dir / f"ai_gen_{slug}.rejected"
    if rej_marker.exists():
        return None
    if dest.exists() and dest.stat().st_size > 2000:
        return dest

    generated = _generate_pollinations_image(prompt, dest)
    if generated is None:
        generated = _generate_cloudflare_flux_image(prompt, dest)
    if generated is None:
        return None

    if not _verify_generated_image_with_vision(scene, generated):
        generated.unlink(missing_ok=True)
        cache_dir.mkdir(parents=True, exist_ok=True)
        rej_marker.write_text("rejected_by_vision", encoding="utf-8")
        return None
    return generated


def _fetch_openverse_cc0(query: str, cache_dir: Path, scene: Optional[dict] = None) -> Optional[Path]:
    """Fetch strictly CC0 / Public Domain images from Openverse, gated by Gemini Vision."""
    if not query or os.getenv("ENABLE_OPENVERSE_CC0", "true").strip().lower() in ("0", "false", "no"):
        return None
    headline_key = str((scene or {}).get("headline", "")).strip()
    slug = hashlib.sha1(f"{query}|{headline_key}".encode("utf-8")).hexdigest()[:12]
    dest = cache_dir / f"openverse_v4_{slug}.jpg"
    if dest.exists() and dest.stat().st_size > 2000:
        return dest
    candidates = _fetch_openverse_candidates(query, limit=5)
    if not candidates:
        return None
    chosen = pick_best_image_with_vision(scene or {"image_query": query}, candidates)
    if not chosen:
        return None
    for candidate_url in (chosen.get("full_url"), chosen.get("thumb_url")):
        if candidate_url:
            saved = _download_valid_image(candidate_url, dest)
            if saved is not None:
                return saved
    return None


def _download_valid_video(video_url: str, dest: Path, max_bytes: int = 20_000_000) -> Optional[Path]:
    try:
        req = urllib.request.Request(video_url, headers={"User-Agent": "DailyNewsReels/4.0 (https://github.com)"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            chunks: List[bytes] = []
            total = 0
            while True:
                buf = resp.read(256 * 1024)
                if not buf:
                    break
                total += len(buf)
                if total > max_bytes:
                    return None
                chunks.append(buf)
        raw = b"".join(chunks)
        if len(raw) < 10_000:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        return dest
    except Exception:
        if dest.exists():
            dest.unlink(missing_ok=True)
        return None


def _fetch_nasa_video(query: str, cache_dir: Path, scene: Optional[dict] = None) -> Optional[Path]:
    """Fetch Public Domain MP4 video clips from NASA Image & Video Library (zero API key)."""
    if not query or os.getenv("ENABLE_FREE_VIDEO_CLIPS", "true").strip().lower() in ("0", "false", "no"):
        return None
    slug = hashlib.sha1(f"nasa|{query}".encode("utf-8")).hexdigest()[:12]
    dest = cache_dir / f"nasa_{slug}.mp4"
    if dest.exists() and dest.stat().st_size > 10_000:
        return dest
    try:
        q = urllib.parse.quote_plus(query)
        url = f"https://images-api.nasa.gov/search?q={q}&media_type=video"
        req = urllib.request.Request(url, headers={"User-Agent": "DailyNewsReels/4.0"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        items = data.get("collection", {}).get("items", [])[:6]
        candidates: List[dict] = []
        for it in items:
            meta = (it.get("data") or [{}])[0]
            manifest_url = str(it.get("href", "")).strip()
            thumbs = [lnk.get("href") for lnk in it.get("links", []) if lnk.get("rel") == "preview" and lnk.get("href")]
            if not manifest_url or not thumbs:
                continue
            candidates.append(
                {
                    "thumb_url": thumbs[0],
                    "manifest_url": manifest_url,
                    "title": str(meta.get("title", "")).strip(),
                }
            )
        if not candidates:
            return None
        chosen = pick_best_image_with_vision(scene or {"image_query": query}, candidates)
        if not chosen:
            return None
        m_req = urllib.request.Request(chosen["manifest_url"], headers={"User-Agent": "DailyNewsReels/4.0"})
        with urllib.request.urlopen(m_req, timeout=12) as m_resp:
            asset_urls = json.loads(m_resp.read().decode("utf-8"))
        # Prefer medium/mobile MP4 (~1-8 MB) over huge 4K ~orig.mp4
        mp4s = [str(u) for u in asset_urls if str(u).lower().endswith(".mp4")]
        mp4s.sort(key=lambda u: (0 if "~medium" in u or "~mobile" in u or "~small" in u else 1, len(u)))
        for mp4_url in mp4s[:2]:
            saved = _download_valid_video(mp4_url, dest)
            if saved is not None:
                return saved
        return None
    except Exception:
        return None


def _fetch_wikimedia_video(query: str, cache_dir: Path, scene: Optional[dict] = None) -> Optional[Path]:
    """Fetch CC0 / Public Domain WebM video clips from Wikimedia Commons (zero API key)."""
    if not query or os.getenv("ENABLE_FREE_VIDEO_CLIPS", "true").strip().lower() in ("0", "false", "no"):
        return None
    slug = hashlib.sha1(f"wiki|{query}".encode("utf-8")).hexdigest()[:12]
    dest = cache_dir / f"wiki_{slug}.webm"
    if dest.exists() and dest.stat().st_size > 10_000:
        return dest
    try:
        q = urllib.parse.quote_plus(f"{query} filetype:webm")
        search_url = f"https://commons.wikimedia.org/w/api.php?action=query&list=search&srsearch={q}&srnamespace=6&srlimit=6&format=json"
        req = urllib.request.Request(search_url, headers={"User-Agent": "DailyNewsReels/4.0 (educational)"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            sdata = json.loads(resp.read().decode("utf-8"))
        titles = [it.get("title", "") for it in sdata.get("query", {}).get("search", []) if it.get("title")]
        if not titles:
            return None

        info_q = urllib.parse.urlencode(
            {
                "action": "query",
                "titles": "|".join(titles[:5]),
                "prop": "imageinfo",
                "iiprop": "url|extmetadata|mime|size",
                "iiurlwidth": "384",
                "format": "json",
            }
        )
        ireq = urllib.request.Request(
            f"https://commons.wikimedia.org/w/api.php?{info_q}",
            headers={"User-Agent": "DailyNewsReels/4.0 (educational)"},
        )
        with urllib.request.urlopen(ireq, timeout=12) as iresp:
            idata = json.loads(iresp.read().decode("utf-8"))

        candidates: List[dict] = []
        for page in idata.get("query", {}).get("pages", {}).values():
            ii = (page.get("imageinfo") or [{}])[0]
            lic = str(ii.get("extmetadata", {}).get("LicenseShortName", {}).get("value", "")).lower()
            if not any(tag in lic for tag in ("cc0", "public domain", "pd-")):
                continue
            vid_url = str(ii.get("url", "")).strip()
            thumb_url = str(ii.get("thumburl", "")).strip()
            size_b = int(ii.get("size", 0) or 0)
            if not vid_url or not thumb_url or size_b > 20_000_000:
                continue
            candidates.append(
                {
                    "thumb_url": thumb_url,
                    "video_url": vid_url,
                    "title": str(page.get("title", "")).replace("File:", ""),
                    "license": lic,
                }
            )
        if not candidates:
            return None
        chosen = pick_best_image_with_vision(scene or {"image_query": query}, candidates)
        if not chosen:
            return None
        return _download_valid_video(chosen["video_url"], dest)
    except Exception:
        return None


def _fetch_public_video_clip(scene: dict, cache_dir: Path, query: str) -> tuple[Optional[Path], str]:
    """Fetch a Vision-checked Public Domain / CC0 video clip from NASA or Wikimedia Commons."""
    if not query or os.getenv("ENABLE_FREE_VIDEO_CLIPS", "true").strip().lower() in ("0", "false", "no"):
        return None, ""
    text = f"{scene.get('tag', '')} {scene.get('headline', '')} {query}".lower()
    if _has_term(text, ("isro", "nasa", "space", "rocket", "satellite", "orbit", "earth", "moon", "mars", "climate", "solar", "planet", "aircraft", "plane")):
        nasa_vid = _fetch_nasa_video(query, cache_dir, scene=scene)
        if nasa_vid is not None:
            return nasa_vid, "Video: NASA"
    wiki_vid = _fetch_wikimedia_video(query, cache_dir, scene=scene)
    if wiki_vid is not None:
        return wiki_vid, "Video: Wikimedia CC0"
    return None, ""


SPECIALIZED_PROP_TERMS: Dict[str, tuple[str, ...]] = {
    "aviation_flight.png": ("flight", "airline", "airport", "dgca", "indigo", "air india", "aviation", "plane", "jet", "runway", "aircraft"),
    "cricket_ipl.png": ("ipl", "cricket", "bcci", "wicket", "auction", "bat", "bowler", "stadium", "kohli", "rohit", "stokes", "pathirana", "csk", "mi", "rcb", "kkr", "pollard", "test", "odi", "t20"),
    "court_law.png": ("court", "supreme", "high court", "judge", "bail", "verdict", "legal", "case", "law", "petition", "justice"),
    "energy_oil.png": ("oil", "crude", "petrol", "diesel", "fuel", "lpg", "opec", "hormuz", "pipeline", "energy", "solar", "gas", "tanker"),
    "rescue_emergency.png": ("rescue", "flood", "earthquake", "cyclone", "disaster", "ndrf", "emergency", "mine", "evacuate", "fire", "accident"),
}


def _is_prop_allowed_for_scene(prop_name: str, scene: dict) -> bool:
    terms = SPECIALIZED_PROP_TERMS.get(prop_name)
    if not terms:
        return True
    text = f"{scene.get('tag', '')} {scene.get('headline', '')} {scene.get('narration', '')} {scene.get('image_query', '')}".lower()
    return _has_term(text, terms)


def _resolve_prop_path(scene: dict, work_dir: Optional[Path] = None) -> tuple[Optional[Path], str]:
    explicit = Path(str(scene.get("prop", "")).strip()).name
    if explicit and _is_prop_allowed_for_scene(explicit, scene):
        explicit_path = PROPS_DIR / explicit
        if explicit_path.exists():
            return explicit_path, ""
    elif explicit and work_dir is not None:
        # LLM supplied an off-topic prop (e.g., aviation plane on a car story): try real photo first!
        q = _extract_topic_query(scene)
        if q:
            ov = _fetch_openverse_cc0(q, work_dir, scene=scene)
            if ov is not None:
                return ov, "Photo: Openverse CC0"

    matched = _match_topic_prop(scene)
    if matched and _is_prop_allowed_for_scene(matched, scene):
        prop_path = PROPS_DIR / matched
        if prop_path.exists():
            return prop_path, ""
    for cand in _compatible_props_for_scene(scene):
        cand_p = PROPS_DIR / cand
        if cand_p.exists():
            return cand_p, ""
    fallback = PROPS_DIR / "breaking_alert.png"
    return (fallback, "") if fallback.exists() else (None, "")


def resolve_scene_image(scene: dict, work_dir: Path) -> tuple[Optional[Path], str]:
    """Return (image_path, source_label) honoring LLM media_mode, AI gen, Vision gate, and 3D props."""
    visual = str(scene.get("visual", "")).strip()
    media_mode = str(scene.get("media_mode", "")).strip().lower()
    if visual == "sponsor_ad":
        ad_img = str(scene.get("ad_image_path", "")).strip()
        if ad_img:
            p = Path(ad_img)
            if p.exists():
                return p, "Sponsored"
        return None, ""

    if visual in INTERACTIVE_ONLY_VISUALS or media_mode == "interactive":
        return None, ""

    if media_mode == "studio_prop":
        return _resolve_prop_path(scene, work_dir=work_dir)

    if media_mode == "ai_generic":
        ai_path = _fetch_ai_generic_image(scene, work_dir)
        if ai_path is not None:
            return ai_path, "Visual: AI Studio"
        # Without AI image keys, try free real B-roll & Openverse CC0 photos before falling back to a prop
        query = _extract_topic_query(scene)
        if query:
            vid_path, vid_credit = _fetch_public_video_clip(scene, work_dir, query)
            if vid_path is not None:
                return vid_path, vid_credit
            openverse_path = _fetch_openverse_cc0(query, work_dir, scene=scene)
            if openverse_path is not None:
                return openverse_path, "Photo: Openverse CC0"
        return _resolve_prop_path(scene, work_dir=work_dir)

    if media_mode == "video_clip":
        query = _extract_topic_query(scene)
        vid_path, vid_credit = _fetch_public_video_clip(scene, work_dir, query)
        if vid_path is not None:
            return vid_path, vid_credit
        openverse_path = _fetch_openverse_cc0(query, work_dir, scene=scene) if query else None
        if openverse_path is not None:
            return openverse_path, "Photo: Openverse CC0"
        return _resolve_prop_path(scene, work_dir=work_dir)

    query = _extract_topic_query(scene)
    if query:
        pixabay_path = _fetch_pixabay_photo(query, work_dir)
        if pixabay_path is not None:
            return pixabay_path, "Photo: Pixabay"

        pexels_path = _fetch_pexels_photo(query, work_dir)
        if pexels_path is not None:
            return pexels_path, "Photo: Pexels"

        if media_mode == "openverse_cc0":
            vid_path, vid_credit = _fetch_public_video_clip(scene, work_dir, query)
            if vid_path is not None:
                return vid_path, vid_credit

        openverse_path = _fetch_openverse_cc0(query, work_dir, scene=scene)
        if openverse_path is not None:
            return openverse_path, "Photo: Openverse CC0"

    return _resolve_prop_path(scene, work_dir=work_dir)


def _compatible_props_for_scene(scene: dict) -> List[str]:
    """Return ordered topic-safe studio prop alternatives so no image repeats inside a single Reel."""
    text = f"{scene.get('tag', '')} {scene.get('headline', '')} {scene.get('narration', '')} {scene.get('image_query', '')}".lower()
    if _has_term(text, ("ipl", "cricket", "bcci", "wicket", "auction", "bat", "bowler", "stadium", "kohli", "rohit", "olympics", "medal", "trophy", "tournament", "champion")):
        return ["cricket_ipl.png", "sports_trophy.png", "calendar_schedule.png"]
    if _has_term(text, ("court", "supreme", "high court", "judge", "bail", "verdict", "legal", "case", "law", "petition", "parliament", "minister", "cabinet", "election", "modi")):
        return ["court_law.png", "parliament_govt.png", "india_news.png", "breaking_alert.png"]
    if _has_term(text, ("gold", "silver", "sensex", "nifty", "stock", "share", "market", "rbi", "rupee", "inflation", "gdp", "tax", "tariff", "fta", "trade", "economy", "bank", "lakh", "crore", "price", "prices", "mercedes", "car", "auto", "ev", "oil", "crude", "energy")):
        return ["economy_chart.png", "geo_globe.png", "india_news.png", "breaking_alert.png"]
    if _has_term(text, ("isro", "rocket", "satellite", "space", "ai", "tech", "cloud", "cyber", "chip", "digital", "upi", "robot", "smartphone", "software")):
        return ["science_space.png", "geo_globe.png", "tech_cloud.png", "india_news.png"]
    if _has_term(text, ("flight", "airline", "airport", "dgca", "aviation", "plane", "jet")):
        return ["aviation_flight.png", "geo_globe.png", "india_news.png"]
    if _has_term(text, ("rescue", "flood", "earthquake", "cyclone", "disaster", "emergency", "fire", "warning")):
        return ["rescue_emergency.png", "breaking_alert.png", "india_news.png"]
    return ["india_news.png", "parliament_govt.png", "geo_globe.png", "breaking_alert.png"]


def resolve_unique_scene_image(scene: dict, work_dir: Path, used_paths: set[str]) -> tuple[Optional[Path], str]:
    """Resolve a scene image without repeating any already-used visual in the same video."""
    img_path, credit = resolve_scene_image(scene, work_dir)
    if img_path is None:
        return None, ""

    key = str(img_path.resolve())
    if key not in used_paths:
        used_paths.add(key)
        return img_path, credit

    # Already used earlier in this video: try Vision-gated Openverse CC0 first if not tried yet
    if str(scene.get("media_mode", "")).strip().lower() in ("studio_prop", "ai_generic"):
        q = _extract_topic_query(scene)
        if q:
            ov = _fetch_openverse_cc0(q, work_dir, scene=scene)
            if ov is not None and str(ov.resolve()) not in used_paths:
                used_paths.add(str(ov.resolve()))
                return ov, "Photo: Openverse CC0"

    # Next try an unused topic-compatible studio prop
    for cand_name in _compatible_props_for_scene(scene):
        cand_path = PROPS_DIR / cand_name
        if cand_path.exists():
            ck = str(cand_path.resolve())
            if ck not in used_paths:
                used_paths.add(ck)
                return cand_path, ""

    # Fallback: drop static image so renderer shows native animated vector card instead of duplicate
    return None, ""
