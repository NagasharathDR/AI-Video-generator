"""Legal-safe real photo & bundled realistic prop resolver (Pexels API + assets/props)."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, Optional

from PIL import Image

PROPS_DIR = Path(__file__).resolve().parent / "assets" / "props"

VISUAL_TO_PROP: Dict[str, str] = {
    "cricket_ipl": "cricket_ipl.png",
    "geo_globe": "geo_globe.png",
    "economy_chart": "economy_chart.png",
    "alert_plane": "india_news.png",
    "india_hubs": "india_news.png",
    "cloud_error": "tech_cloud.png",
    "check_takeoff": "india_news.png",
    "counter": "breaking_alert.png",
    "question_cta": "breaking_alert.png",
}

DEFAULT_PEXELS_QUERIES: Dict[str, str] = {
    "cricket_ipl": "cricket bat ball stadium",
    "geo_globe": "planet earth night space",
    "economy_chart": "stock market trading screen",
    "alert_plane": "passenger airplane airport",
    "india_hubs": "new delhi india gate night",
    "cloud_error": "server room data center",
    "check_takeoff": "modern city skyline sunrise",
    "counter": "television news studio microphone",
}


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
        if not img_url:
            return None
        img_req = urllib.request.Request(img_url, headers={"User-Agent": "DailyNewsReels/2.0"})
        with urllib.request.urlopen(img_req, timeout=15) as img_resp:
            raw = img_resp.read()
        cache_dir.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        # Validate image opens cleanly
        with Image.open(dest) as im:
            im.verify()
        return dest
    except Exception:
        return None


def resolve_scene_image(scene: dict, work_dir: Path) -> tuple[Optional[Path], str]:
    """Return (image_path, source_label) for a scene using Pexels first, then bundled props."""
    visual = str(scene.get("visual", "")).strip()
    if visual in ("meme_pop", "interactive_poll"):
        return None, ""

    query = str(scene.get("image_query") or DEFAULT_PEXELS_QUERIES.get(visual, "")).strip()
    if query:
        pexels_path = _fetch_pexels_photo(query, work_dir)
        if pexels_path is not None:
            return pexels_path, "Photo: Pexels"

    prop_name = VISUAL_TO_PROP.get(visual)
    if not prop_name:
        tag_low = f"{scene.get('tag', '')} {scene.get('headline', '')}".lower()
        if any(k in tag_low for k in ("ipl", "cricket", "bcci", "wicket", "auction")):
            prop_name = "cricket_ipl.png"
        elif any(k in tag_low for k in ("world", "geo", "us", "china", "russia", "g20", "trade")):
            prop_name = "geo_globe.png"
        elif any(k in tag_low for k in ("market", "sensex", "nifty", "economy", "rupee", "rbi")):
            prop_name = "economy_chart.png"
        elif any(k in tag_low for k in ("ai", "tech", "cloud", "microsoft", "isro")):
            prop_name = "tech_cloud.png"
        else:
            prop_name = "india_news.png"

    prop_path = PROPS_DIR / prop_name
    if prop_path.exists():
        return prop_path, ""
    return None, ""
