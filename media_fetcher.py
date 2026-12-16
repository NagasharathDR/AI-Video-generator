"""Legal-safe real photo & bundled realistic prop resolver (topic-first matching)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, Optional

from PIL import Image

PROPS_DIR = Path(__file__).resolve().parent / "assets" / "props"

# Interactive data/poll visuals keep their native animated vector cards rather than static photos
INTERACTIVE_ONLY_VISUALS = {"counter", "meme_pop", "interactive_poll"}

VISUAL_TO_PROP: Dict[str, str] = {
    "cricket_ipl": "cricket_ipl.png",
    "geo_globe": "geo_globe.png",
    "economy_chart": "economy_chart.png",
    "alert_plane": "india_news.png",
    "india_hubs": "india_news.png",
    "cloud_error": "tech_cloud.png",
    "check_takeoff": "india_news.png",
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
        "cricket bat ball stadium",
    ),
    (
        ("ai", "tech", "cloud", "microsoft", "azure", "server", "cyber", "isro", "satellite", "chip", "app", "digital", "software", "upi"),
        "tech_cloud.png",
        "futuristic technology data server",
    ),
    (
        ("geopolitics", "g20", "summit", "trade", "trump", "putin", "xi", "ukraine", "russia", "china", "us ", "usa", "world", "foreign", "border", "war", "energy", "hormuz"),
        "geo_globe.png",
        "planet earth globe space",
    ),
    (
        ("sensex", "nifty", "stock", "market", "rbi", "rupee", "inflation", "gdp", "tax", "tariff", "economy", "bank", "gold", "crore", "billion"),
        "economy_chart.png",
        "stock market finance chart",
    ),
    (
        ("india", "modi", "parliament", "delhi", "minister", "cabinet", "election", "state", "scheme", "yojana", "rescue", "mine"),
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


def _download_valid_image(img_url: str, dest: Path) -> Optional[Path]:
    try:
        req = urllib.request.Request(img_url, headers={"User-Agent": "DailyNewsReels/2.0 (https://github.com)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        with Image.open(dest) as im:
            im.verify()
        return dest
    except Exception:
        if dest.exists():
            dest.unlink(missing_ok=True)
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


def _fetch_openverse_cc0(query: str, cache_dir: Path) -> Optional[Path]:
    """Fetch strictly CC0 / Public Domain images from Openverse (zero API key required)."""
    if not query or os.getenv("ENABLE_OPENVERSE_CC0", "true").strip().lower() in ("0", "false", "no"):
        return None
    slug = hashlib.sha1(query.encode("utf-8")).hexdigest()[:12]
    dest = cache_dir / f"openverse_{slug}.jpg"
    if dest.exists() and dest.stat().st_size > 2000:
        return dest
    try:
        q = urllib.parse.quote_plus(query)
        url = f"https://api.openverse.org/v1/images/?q={q}&license=cc0,pdm&page_size=5"
        req = urllib.request.Request(url, headers={"User-Agent": "DailyNewsReels/2.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for item in data.get("results", []):
            lic = str(item.get("license", "")).lower()
            if lic not in ("cc0", "pdm"):
                continue
            for candidate_url in (item.get("thumbnail"), item.get("url")):
                if candidate_url:
                    saved = _download_valid_image(candidate_url, dest)
                    if saved is not None:
                        return saved
        return None
    except Exception:
        return None


def resolve_scene_image(scene: dict, work_dir: Path) -> tuple[Optional[Path], str]:
    """Return (image_path, source_label) matched directly to the scene's actual news topic."""
    visual = str(scene.get("visual", "")).strip()
    if visual in INTERACTIVE_ONLY_VISUALS:
        return None, ""

    query = _extract_topic_query(scene)
    if query:
        pixabay_path = _fetch_pixabay_photo(query, work_dir)
        if pixabay_path is not None:
            return pixabay_path, "Photo: Pixabay"

        pexels_path = _fetch_pexels_photo(query, work_dir)
        if pexels_path is not None:
            return pexels_path, "Photo: Pexels"

        openverse_path = _fetch_openverse_cc0(query, work_dir)
        if openverse_path is not None:
            return openverse_path, "Photo: Openverse CC0"

    prop_name = _match_topic_prop(scene) or "breaking_alert.png"
    prop_path = PROPS_DIR / prop_name
    if prop_path.exists():
        return prop_path, ""
    fallback = PROPS_DIR / "breaking_alert.png"
    return (fallback, "") if fallback.exists() else (None, "")
