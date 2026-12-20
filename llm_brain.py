"""Multi-provider Free LLM client (Gemini Free -> Groq Free -> OpenRouter DeepSeek Free)."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from audio_engine import GEMINI_VOICE_POOL, LANGUAGE_VOICES, normalize_language
from fetch_news import is_seo_boilerplate

ALLOWED_VISUALS = (
    "cricket_ipl",
    "geo_globe",
    "economy_chart",
    "alert_plane",
    "cloud_error",
    "counter",
    "india_hubs",
    "check_takeoff",
    "meme_pop",
    "interactive_poll",
    "question_cta",
    "sponsor_ad",
)
ALLOWED_MEDIA_MODES = ("interactive", "studio_prop", "video_clip", "ai_generic", "openverse_cc0", "ad_banner")
ALLOWED_PROPS = (
    "cricket_ipl.png",
    "geo_globe.png",
    "economy_chart.png",
    "india_news.png",
    "tech_cloud.png",
    "breaking_alert.png",
    "calendar_schedule.png",
    "court_law.png",
    "aviation_flight.png",
    "science_space.png",
    "parliament_govt.png",
    "energy_oil.png",
    "sports_trophy.png",
    "rescue_emergency.png",
)
ALLOWED_MOODS = ("shock", "smirk", "laugh", "alert", "question", "neutral")
ALLOWED_SFX = ("boing", "pop", "whoosh", "ding")

LANGUAGE_LABELS = {
    "en": "English (natural conversational Indian English)",
    "hi": "Hindi (natural spoken Hindi, written in Devanagari script)",
    "kn": "Kannada (natural spoken Kannada, written in Kannada script)",
    "ta": "Tamil (natural spoken Tamil, written in Tamil script)",
    "te": "Telugu (natural spoken Telugu, written in Telugu script)",
}

SYSTEM_PROMPT = """You are a lively human short-form news producer for an Indian Instagram Reels / YouTube Shorts / Facebook Reels channel.
You ALWAYS write strictly grounded stories based ONLY on the provided corroborated news sources. Never invent fake numbers, URLs, or facts.

Return ONLY valid JSON matching this exact schema:
{
  "title": "Short digest title",
  "story_titles": ["Exact Headline 1", "Exact Headline 2", "Exact Headline 3"],
  "category": "Digest | India | Geopolitics | Cricket/IPL",
  "language": "en | hi | kn | ta | te",
  "voice_mode": "dual_host | bunty | dual_bunty | single_host",
  "date_label": "DEC 16, 2026 • TOP 3 NEWS",
  "handle": "@dailyindiabrief",
  "presenter": "fox",
  "desk_label": "INDIA DESK",
  "rate": "+5%",
  "caption": "Engaging caption + poll question + hashtags",
  "verification": {
    "verified": true,
    "verified_at": "<ISO-8601 UTC timestamp>",
    "notes": "Cross-checked across provided corroborated outlets.",
    "sources": [
      {"name": "Outlet Name", "url": "https://exact-url-from-input", "checked": true}
    ],
    "fact_checks": [
      {"claim": "Specific verified fact from Story 1", "confirmed_by": "Outlet 1 & Outlet 2"}
    ]
  },
  "scenes": [
    {
      "tag": "SHORT PILL",
      "headline": "BOLD 2-LINE\\nHEADLINE",
      "subtext": "Crisp 1-line detail",
      "narration": "Natural conversational spoken sentence (14-20 words, sounds like a real human host).",
      "host": 0,
      "visual": "cricket_ipl | geo_globe | economy_chart | alert_plane | cloud_error | counter | india_hubs | check_takeoff | meme_pop | interactive_poll | question_cta",
      "media_mode": "interactive | studio_prop | video_clip | ai_generic | openverse_cc0",
      "prop": "cricket_ipl.png | geo_globe.png | economy_chart.png | india_news.png | tech_cloud.png | breaking_alert.png | calendar_schedule.png | court_law.png | aviation_flight.png | science_space.png | parliament_govt.png | energy_oil.png | sports_trophy.png | rescue_emergency.png",
      "ai_image_prompt": "Generic symbolic visual prompt when media_mode is ai_generic (NO real people, NO faces, NO logos, NO text)",
      "image_query": "2-3 word generic visual query ONLY when media_mode is openverse_cc0 (e.g. airport runway, rocket launch, cargo ship)",
      "mood": "shock | smirk | laugh | alert | question | neutral",
      "sfx": "boing | pop | whoosh | ding",
      "accent": "#FF453A",
      "stat_target": 100,
      "stat_suffix": "",
      "stat_label": "OPTIONAL FOR counter VISUAL",
      "pop_lines": ["LINE 1", "LINE 2", "LINE 3"],
      "poll_options": [
        {"key": "1", "label": "Story 1", "pct": 28},
        {"key": "2", "label": "Story 2", "pct": 24},
        {"key": "3", "label": "Story 3", "pct": 19},
        {"key": "4", "label": "Story 4", "pct": 16},
        {"key": "5", "label": "Story 5", "pct": 13}
      ]
    }
  ]
}

Rules:
- Keep the ENTIRE video in ONE consistent target language (never mix two languages inside the same video).
- Write warm, natural, human-sounding spoken lines (no stiff robotic phrasing). Alternate "host": 0 and "host": 1 across stories in dual_host/dual_bunty modes.
- COLD-OPEN HOOK RULE: Scene 1 MUST be an ultra-short punchy cold open of **ONLY 5 to 7 spoken words** (~1.5-2 seconds max, e.g. "Five big stories — wait for number five!"). NEVER open with a slow multi-clause intro or channel welcome.
- For a 3-story to 7-story digest: Scene 1 is the 5-7 word hook, Scenes 2..N cover each story concisely (**11 to 14 words each**, keeping total video comfortably under 70s) with matching visuals ('cricket_ipl' for cricket/IPL, 'geo_globe' for world/geopolitics, 'economy_chart' ONLY for finance/markets/prices, 'counter' ONLY when highlighting a big number), and the final scene MUST end with an 'interactive_poll' listing ALL covered stories (1 through N) in "poll_options", whose narration explicitly asks viewers to **comment their favorite story number (e.g. 1 to N) AND hit like & subscribe** (written in the single target language!), with headline/subtext reflecting Comment, Like & Subscribe.
- Always set "media_mode" and "prop" for every scene:
  - Set "media_mode": "interactive" whenever "visual" is "counter", "meme_pop", or "interactive_poll".
  - Set "media_mode": "video_clip" for real-world topics with free Public Domain / CC0 motion footage (e.g., space/rockets, earth/climate, aviation/airports, parliament/cities, energy/solar) with a crisp 2-3 word "image_query" and backup "prop".
  - Set "media_mode": "ai_generic" with a crisp symbolic "ai_image_prompt" when a custom generic object/environment visual fits the story well (e.g. "orbital weather satellite above curved blue earth", "electric high-speed passenger train on elevated viaduct", "container ship crossing sunlit ocean strait"). STRICTLY FORBIDDEN inside "ai_image_prompt": any real person, politician, cricketer, human face, brand logo, jersey crest, flag text, or words. For AI/tech/software stories, DO NOT default to microchips/semiconductors unless the story is specifically about chips — use varied scenes like humanoid robotics, smartphone UI, glowing data center aisles, code screens, or futuristic smart cities.
  - Set "media_mode": "studio_prop" (with the closest "prop" filename) when one of the 14 bundled 3D studio props matches cleanly or when the headline centers on named individuals.
  - Set "media_mode": "openverse_cc0" ONLY when a generic real-world CC0 photo makes sense, and always provide a backup "prop" in case no candidate passes Vision verification.
- Never use the same "prop" filename twice in the same video—alternate across distinct 3D props, "openverse_cc0" photos, or "interactive" cards (`counter`, `meme_pop`) so every scene has a fresh visual.
- Never use an unrelated visual or stock chart for a sports, court, aviation, space, or legal story.
- Optional "gemini_voices": pick 1 or at most 2 voice names from ["Elio", "Cleo", "Puck", "Kore", "Zephyr", "Charon", "Fenrir", "Aoede"] that best fit this news mood (NEVER more than 2 voices per news video; e.g. ["Elio", "Cleo"] for balanced anchor banter, ["Puck", "Zephyr"] for upbeat sports/tech, ["Charon", "Kore"] for serious geopolitics).
- For political or geopolitical disputes, attribute claims neutrally to the sides/outlets reported.
- Include verified sources (>=2 distinct source domains) and at least one explicit 'fact_checks' entry per covered story.
"""


class LLMError(RuntimeError):
    """Raised when all configured LLM providers fail."""


def _extract_json(text: str) -> dict:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1:
        cleaned = cleaned[start : end + 1]
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Repair common minor LLM JSON slips (trailing commas, smart quotes)
        repaired = re.sub(r",(\s*[}\]])", r"\1", cleaned)
        repaired = repaired.replace("\u201c", '\\"').replace("\u201d", '\\"')
        return json.loads(repaired)


def _post_json(url: str, payload: dict, headers: Dict[str, str], timeout: int = 45) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _call_gemini(prompt: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY not set")
    primary = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
    models = []
    for m in (primary, "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-flash-latest", "gemma-4-31b-it"):
        if m and m not in models:
            models.append(m)
    last_err: Exception | None = None
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        if model.startswith("gemma-"):
            payload = {
                "contents": [{"role": "user", "parts": [{"text": f"{SYSTEM_PROMPT}\n\n{prompt}"}]}],
                "generationConfig": {"temperature": 0.5, "maxOutputTokens": 6144},
            }
        else:
            payload = {
                "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.5, "maxOutputTokens": 6144, "responseMimeType": "application/json"},
            }
        try:
            data = _post_json(url, payload, headers={})
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 500, 502, 503, 504, 404):
                continue
            raise
        except Exception as exc:
            last_err = exc
            continue
    if last_err is not None:
        raise last_err
    raise RuntimeError("No Gemini models succeeded")


def _call_openai_compat(url: str, api_key: str, model: str, prompt: str, extra_headers: Dict[str, str] | None = None) -> str:
    headers = {"Authorization": f"Bearer {api_key}", **(extra_headers or {})}
    payload: Dict[str, Any] = {
        "model": model,
        "temperature": 0.6,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    }
    if "groq.com" in url:
        payload["response_format"] = {"type": "json_object"}
    data = _post_json(url, payload, headers=headers)
    return data["choices"][0]["message"]["content"]


def _call_groq(prompt: str) -> str:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY not set")
    model = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()
    return _call_openai_compat("https://api.groq.com/openai/v1/chat/completions", api_key, model, prompt)


def _call_openrouter_free(prompt: str) -> str:
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY not set")
    primary = os.getenv("OPENROUTER_MODEL", "google/gemma-4-31b-it:free").strip()
    models = []
    for m in (
        primary,
        "google/gemma-4-31b-it:free",
        "nvidia/nemotron-3.5-lightning:free",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "z-ai/glm-5.3:free",
        "google/gemma-4-26b-a4b-it:free",
    ):
        if m and m not in models:
            models.append(m)
    last_err: Exception | None = None
    for model in models:
        try:
            return _call_openai_compat(
                "https://openrouter.ai/api/v1/chat/completions",
                api_key,
                model,
                prompt,
                extra_headers={"HTTP-Referer": "https://localhost", "X-Title": "DailyIndiaReels"},
            )
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (404, 429, 500, 502, 503, 504):
                continue
            raise
        except Exception as exc:
            last_err = exc
            continue
    if last_err is not None:
        raise last_err
    raise RuntimeError("No OpenRouter free models succeeded")


def _call_deepseek_direct(prompt: str) -> str:
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY not set")
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()
    return _call_openai_compat("https://api.deepseek.com/v1/chat/completions", api_key, model, prompt)


PROVIDERS = [
    ("Gemini Free", _call_gemini),
    ("Groq Free", _call_groq),
    ("OpenRouter Free", _call_openrouter_free),
    ("DeepSeek Direct", _call_deepseek_direct),
]


def call_free_llm_json(prompt: str) -> Tuple[dict, str]:
    """Try configured free LLM providers in order with transient/JSON retry."""
    errors: List[str] = []
    for name, fn in PROVIDERS:
        last_err = ""
        for attempt in range(2):
            try:
                cur_prompt = prompt if attempt == 0 else (
                    prompt + "\n\nCRITICAL: Return strictly valid RFC-8599 JSON with double-quoted keys, escaped newlines (\\n), and zero trailing commas."
                )
                raw = fn(cur_prompt)
                parsed = _extract_json(raw)
                return parsed, name
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="ignore")[:220]
                last_err = f"{name}: HTTP {exc.code} {detail}"
                if exc.code in (400, 401, 403, 404):
                    break
            except Exception as exc:
                last_err = f"{name}: {exc}"
                if "not set" in str(exc):
                    break
            time.sleep(1.2)
        if last_err:
            errors.append(last_err)
    raise LLMError("All LLM providers failed: " + " | ".join(errors))


def _sanitize_gemini_voices(raw_voices: Any) -> List[str]:
    """Ensure LLM-selected Gemini TTS voices stay within allowed pool and strictly <= 2 per video."""
    valid_map = {v.lower(): v for v in GEMINI_VOICE_POOL}
    items = [raw_voices] if isinstance(raw_voices, str) else (raw_voices if isinstance(raw_voices, list) else [])
    out: List[str] = []
    for item in items:
        key = str(item).strip().lower()
        canonical = valid_map.get(key)
        if canonical and canonical not in out:
            out.append(canonical)
        if len(out) >= 2:
            break
    return out or ["Elio", "Cleo"]


def _sanitize_story(
    story: dict,
    handle: str,
    chosen_candidates: List[dict] | None = None,
    language: str | None = None,
    voice_mode: str | None = None,
) -> dict:
    """Normalize visual/mood/sfx fields, language, voices, and verification metadata."""
    lang = normalize_language(language or story.get("language", "en"))
    pair = LANGUAGE_VOICES.get(lang, LANGUAGE_VOICES["en"])
    story["language"] = lang
    story["voice_mode"] = voice_mode or story.get("voice_mode", "dual_host")
    story["gemini_voices"] = _sanitize_gemini_voices(story.get("gemini_voices"))
    story["handle"] = handle
    story.setdefault("presenter", "fox")
    story["voice"] = pair[1]
    story.setdefault("rate", "+5%")
    now_iso = datetime.now(timezone.utc).isoformat()

    cands = chosen_candidates or []
    if not story.get("story_titles"):
        story["story_titles"] = [c["headline"] for c in cands] if cands else [story.get("title", "")]

    ver = story.setdefault("verification", {})
    ver["verified"] = True
    ver["verified_at"] = now_iso
    if cands and len(ver.get("sources", [])) < 2:
        merged_sources = []
        for c in cands:
            for s in c.get("sources", []):
                merged_sources.append({"name": s["source"], "url": s["link"], "checked": True})
        ver["sources"] = merged_sources[:10]
    fact_checks = [
        fc for fc in ver.get("fact_checks", [])
        if isinstance(fc, dict) and str(fc.get("claim", "")).strip() and str(fc.get("confirmed_by", "")).strip()
    ]
    needed = len(story["story_titles"]) if len(story["story_titles"]) >= 2 else 1
    existing_claims = {fc["claim"].lower() for fc in fact_checks}
    for c in cands:
        if len(fact_checks) >= needed:
            break
        claim_txt = str(c.get("headline", "")).strip()
        if claim_txt and claim_txt.lower() not in existing_claims:
            fact_checks.append(
                {
                    "claim": claim_txt,
                    "confirmed_by": " & ".join(s["source"] for s in c.get("sources", [])[:2]),
                }
            )
            existing_claims.add(claim_txt.lower())
    ver["fact_checks"] = fact_checks

    scenes = story.get("scenes", [])
    story_scenes = [s for s in scenes[1:] if s.get("visual") not in ("interactive_poll", "sponsor_ad")]
    fallback_titles = [str(s.get("headline", "")).strip() for s in story_scenes if str(s.get("headline", "")).strip()]
    if len(fallback_titles) < len(story.get("story_titles", [])):
        fallback_titles = [str(t).strip() for t in story.get("story_titles", []) if str(t).strip()]

    for idx, sc in enumerate(scenes):
        if sc.get("visual") not in ALLOWED_VISUALS:
            sc["visual"] = "economy_chart"
        if sc.get("visual") in ("counter", "meme_pop", "interactive_poll"):
            sc["media_mode"] = "interactive"
        elif sc.get("media_mode") not in ALLOWED_MEDIA_MODES:
            sc["media_mode"] = "studio_prop"
        if sc.get("prop") not in ALLOWED_PROPS:
            sc["prop"] = ""
        sc["ai_image_prompt"] = str(sc.get("ai_image_prompt", "")).strip()
        if sc.get("mood") not in ALLOWED_MOODS:
            sc["mood"] = "neutral"
        if sc.get("sfx") not in ALLOWED_SFX:
            sc["sfx"] = "whoosh"
        if not str(sc.get("accent", "")).startswith("#"):
            sc["accent"] = "#00D4FF"
        sc.setdefault("host", idx % 2)
        if sc.get("visual") == "interactive_poll":
            raw_opts = sc.get("poll_options") if isinstance(sc.get("poll_options"), list) else []
            clean_opts: List[dict] = []
            for o in raw_opts:
                if isinstance(o, dict) and str(o.get("label", "")).strip():
                    lbl = " ".join(str(o["label"]).split())
                    if len(lbl) > 38:
                        lbl = lbl[:37].rsplit(" ", 1)[0] or lbl[:37]
                    try:
                        pct_val = max(5, int(o.get("pct", 20)))
                    except Exception:
                        pct_val = 20
                    clean_opts.append({"label": lbl, "pct": pct_val})
            target_n = min(10, len(fallback_titles)) if len(fallback_titles) >= 2 else len(clean_opts)
            if target_n > len(clean_opts):
                for fi in range(len(clean_opts), target_n):
                    words = fallback_titles[fi].replace("\n", " ").split()
                    short_lbl = " ".join(words[:3]).strip(" -–:|,.")
                    if len(short_lbl) > 38:
                        short_lbl = short_lbl[:37].rsplit(" ", 1)[0] or short_lbl[:37]
                    clean_opts.append({"label": short_lbl or f"Story {fi + 1}", "pct": max(8, 28 - fi * 3)})
            if clean_opts:
                total_pct = sum(o["pct"] for o in clean_opts) or 100
                norm_pcts = [max(4, round(o["pct"] * 100 / total_pct)) for o in clean_opts]
                diff = 100 - sum(norm_pcts)
                if norm_pcts:
                    norm_pcts[0] = max(4, norm_pcts[0] + diff)
                sc["poll_options"] = [
                    {"key": str(i + 1), "label": o["label"], "pct": norm_pcts[i]}
                    for i, o in enumerate(clean_opts)
                ]
    return story


def detect_language_from_text(text: str) -> str | None:
    low = text.lower()
    for alias, code in (
        ("hindi", "hi"),
        ("kannada", "kn"),
        ("tamil", "ta"),
        ("telugu", "te"),
        ("english", "en"),
    ):
        if alias in low:
            return code
    return None


def select_diverse_pool(
    candidates_payload: dict,
    skip_titles: List[str] | None = None,
    category_hint: str | None = None,
    limit: int = 20,
    preferred_topics: List[str] | None = None,
) -> List[dict]:
    """Return a category-diverse list of non-repeating corroborated stories honoring configured topics."""
    stories = candidates_payload.get("corroborated_stories", [])
    skip_set = {t.lower().strip() for t in (skip_titles or [])}
    filtered = [s for s in stories if s["headline"].lower().strip() not in skip_set]
    if category_hint:
        cat_matches = [
            s for s in filtered
            if category_hint.lower() in s.get("category", "").lower()
            or category_hint.lower() in s.get("headline", "").lower()
        ]
        if cat_matches:
            filtered = cat_matches
    if not filtered:
        filtered = stories
    if category_hint:
        return filtered[:limit]

    pool: List[dict] = []
    seen_hl = set()
    # Collect ALL corroborated stories matching user-configured topics first
    topics_list = preferred_topics or candidates_payload.get("configured_topics") or []
    topic_matched: List[dict] = []
    for it in filtered:
        hl = it["headline"]
        low_hl = hl.lower()
        primary_summary = str((it.get("sources") or [{}])[0].get("summary", "")).lower()
        matched_list = [m.lower() for m in it.get("matched_topics", [])]
        is_match = False
        for topic in topics_list:
            t_low = str(topic).lower().strip()
            if not t_low:
                continue
            toks = [tok for tok in t_low.split() if len(tok) >= 2]
            if t_low in matched_list or (toks and (all(tok in low_hl for tok in toks) or all(tok in primary_summary for tok in toks))):
                is_match = True
                break
        if is_match and hl not in seen_hl:
            topic_matched.append(it)
            seen_hl.add(hl)

    topic_matched.sort(key=lambda s: s["weight_score"], reverse=True)
    # If user picked focused topics (<= 3) and we have >= 5 topic matches, show ONLY topic-relevant stories
    if len(topics_list) <= 3 and len(topic_matched) >= 5:
        return topic_matched[:limit]

    pool.extend(topic_matched[:limit])
    if len(pool) >= limit:
        return pool[:limit]

    # Otherwise pad remaining slots with diverse high-weight corroborated news AFTER topic matches
    rest: List[dict] = []
    for cat in ("India", "Tech/Business", "Sports", "Geopolitics", "Cricket/IPL", "Custom Topic"):
        for it in [s for s in filtered if s.get("category") == cat][:2]:
            if it["headline"] not in seen_hl:
                rest.append(it)
                seen_hl.add(it["headline"])
    for it in filtered:
        if len(pool) + len(rest) >= limit:
            break
        if it["headline"] not in seen_hl:
            rest.append(it)
            seen_hl.add(it["headline"])
    rest.sort(key=lambda s: s["weight_score"], reverse=True)
    return (pool + rest)[:limit]


def filter_quality_news_with_llm(stories: List[dict], min_keep: int = 20) -> List[dict]:
    """Review headlines+summaries via Free LLM and drop incomplete/SEO/clickbait items."""
    clean = [
        s for s in stories
        if not is_seo_boilerplate(
            str(s.get("headline", "")),
            str((s.get("sources") or [{}])[0].get("summary", "")),
        )
    ]
    if not clean:
        return []

    batch = clean[:45]
    items_txt = "\n".join(
        f"{idx}. {str(it.get('headline', '')).strip()} | "
        f"{str((it.get('sources') or [{}])[0].get('summary', ''))[:130].strip()}"
        for idx, it in enumerate(batch)
    )
    prompt = (
        "You are a senior TV newsroom editor screening candidate stories for a daily news video.\n"
        "Review each numbered item (headline | snippet) and REJECT any story that:\n"
        "1. Lacks full, concrete news info in the headline/snippet (e.g., 'Check this below', 'Check your city', "
        "'See full list', 'Here is why', 'Everything you need to know', 'Know details here').\n"
        "2. Is recurring SEO rate-table/price-check boilerplate (e.g., 'Gold rate today: 18, 22 & 24 carat prices updated', "
        "'Petrol/diesel price today in cities') WITHOUT an actual specific breaking event or price change.\n"
        "3. Is an evergreen outlook ('2026 Looking Ahead'), horoscope, quiz, puzzle, or live scorecard with no news result.\n\n"
        f"Candidates:\n{items_txt}\n\n"
        f"Return ONLY valid JSON keeping all genuine, informative news stories (aim for at least {min_keep} good ones if available):\n"
        '{"keep_indices": [0, 1, 3], "rejected": [{"index": 2, "reason": "incomplete SEO rate check"}]}'
    )
    try:
        parsed, _prov = call_free_llm_json(prompt)
        raw_keep = parsed.get("keep_indices")
        if isinstance(raw_keep, list):
            valid_idx = []
            seen_i = set()
            for x in raw_keep:
                try:
                    ix = int(x)
                except Exception:
                    continue
                if 0 <= ix < len(batch) and ix not in seen_i:
                    valid_idx.append(ix)
                    seen_i.add(ix)
            if valid_idx:
                kept = [batch[ix] for ix in valid_idx]
                if len(clean) > len(batch):
                    kept.extend(clean[len(batch):])
                return kept
    except Exception:
        pass
    return clean


def format_ad_from_freeform(raw_text: str, language: str = "en") -> dict:
    """Turn casual 1-line Telegram ad text into crisp Brand/Headline/Narration/CTA via Free LLM (with offline fallback)."""
    cleaned = " ".join(str(raw_text or "").split()).strip()
    lang = normalize_language(language)
    lang_desc = LANGUAGE_LABELS.get(lang, LANGUAGE_LABELS["en"])
    prompt = (
        f"Turn this casual user promo note into a crisp 5-second Reel end-ad JSON in {lang_desc} (language code: {lang}).\n"
        f"User input: {cleaned!r}\n\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "brand": "Short Brand/Shop Name (2-4 words)",\n'
        '  "headline": "BOLD 3-5 WORD OFFER",\n'
        '  "narration": "Energetic 1-sentence spoken promo (9-13 words) in the target language",\n'
        '  "cta": "SHORT 2-4 WORD CTA (e.g. LINK IN BIO)"\n'
        "}"
    )
    try:
        parsed, _prov = call_free_llm_json(prompt)
        brand = str(parsed.get("brand") or "").strip() or "FEATURED PROMO"
        headline = str(parsed.get("headline") or "").strip() or cleaned[:42]
        narration = str(parsed.get("narration") or "").strip() or cleaned
        cta = str(parsed.get("cta") or "").strip() or "LINK IN BIO"
        return {
            "enabled": True,
            "brand": brand,
            "headline": headline,
            "narration": narration,
            "cta": cta,
            "tag": "SPONSORED",
        }
    except Exception:
        words = cleaned.split()
        brand = " ".join(words[:2]).upper() if len(words) >= 3 else "FEATURED PROMO"
        return {
            "enabled": True,
            "brand": brand,
            "headline": cleaned[:44],
            "narration": cleaned,
            "cta": "LINK IN BIO",
            "tag": "SPONSORED",
        }


def append_sponsor_ad_scene(story: dict, ad_config: dict | None) -> dict:
    """Append (or replace) a final optional sponsor/promo AD scene right after the closing poll."""
    scenes = [s for s in story.get("scenes", []) if s.get("visual") != "sponsor_ad"]
    if not ad_config or not ad_config.get("enabled"):
        story["scenes"] = scenes
        story["ad_enabled"] = False
        return story

    brand = str(ad_config.get("brand") or "").strip()
    headline = str(ad_config.get("headline") or brand or "FEATURED OFFER").strip()
    cta = str(ad_config.get("cta") or "LINK IN BIO").strip()
    tag = str(ad_config.get("tag") or "SPONSORED").strip().upper()[:18]
    narration = str(ad_config.get("narration") or "").strip()
    if not narration:
        prefix = f"Quick promo from {brand}: " if brand else "Quick promo: "
        narration = f"{prefix}{headline}. {cta}."

    img_raw = str(ad_config.get("image_path") or "").strip()
    has_img = bool(img_raw and Path(img_raw).exists())
    ad_scene = {
        "tag": tag or "SPONSORED",
        "headline": headline,
        "subtext": cta,
        "narration": narration,
        "host": len(scenes) % 2,
        "visual": "sponsor_ad",
        "media_mode": "ad_banner" if has_img else "interactive",
        "ad_image_path": img_raw if has_img else "",
        "ad_cta": cta,
        "ad_brand": brand,
        "prop": "",
        "mood": "smirk",
        "sfx": "ding",
        "accent": "#FFD60A",
    }
    scenes.append(ad_scene)
    story["scenes"] = scenes
    story["ad_enabled"] = True
    return story


def pick_and_write_story(
    candidates_payload: dict,
    style: str = "lively conversational broadcast",
    handle: str = "@dailyindiabrief",
    category_hint: str | None = None,
    skip_titles: List[str] | None = None,
    language: str = "en",
    story_count: int = 5,
    voice_mode: str = "dual_host",
    selected_candidates: List[dict] | None = None,
    ad_config: dict | None = None,
    template: str | None = None,
) -> Tuple[dict, str]:
    """Write story.json from user-selected (5..7 max) stories or auto-selected diverse pool."""
    lang = normalize_language(language)
    if selected_candidates:
        top_pool = selected_candidates[:7]
        count = len(top_pool)
        words_range = "11-13 words each" if count >= 6 else "12-15 words each"
        selection_rule = (
            f"Cover EVERY SINGLE ONE of these {count} user-selected stories in order "
            f"(1 punchy 5-7 word cold-open hook scene + {count} crisp story scenes of {words_range} + 1 closing interactive poll scene listing ALL {count} covered stories in poll_options with keys 1..{count} and asking viewers to comment their pick (1 to {count}) and like & subscribe, keeping total video ~55-68s)."
        )
    else:
        top_pool = select_diverse_pool(candidates_payload, skip_titles=skip_titles, category_hint=category_hint, limit=12)
        if not top_pool:
            raise LLMError("No corroborated non-repeating news candidates available.")
        count = max(1, min(7, story_count))
        words_range = "11-13 words each" if count >= 6 else "12-15 words each"
        selection_rule = (
            f"Select the TOP {count} distinct, highest-weight, non-repeating stories from this verified pool "
            f"(1 punchy 5-7 word cold-open hook scene + {count} crisp story scenes of {words_range} + 1 closing interactive poll scene listing ALL {count} covered stories in poll_options with keys 1..{count} and asking viewers to comment their pick (1 to {count}) and like & subscribe)."
        )

    today_label = datetime.now().strftime("%b %d, %Y").upper()
    lang_desc = LANGUAGE_LABELS.get(lang, LANGUAGE_LABELS["en"])
    prompt = (
        f"Today's date label prefix: {today_label}\n"
        f"Target WHOLE-VIDEO Language: {lang_desc} (language code: {lang})\n"
        f"Voice Mode: {voice_mode}\n"
        f"Number of stories to cover in this single Reel: {count}\n"
        f"Channel handle: {handle}\n"
        f"Requested tone/style: {style}\n"
        f"Category preference: {category_hint or 'Top attention-grabbing stories across India, Tech/Business, Geopolitics, and Cricket/IPL'}\n\n"
        f"{selection_rule}\n"
        f"Provide {count} entries in story_titles and {count} entries in verification.fact_checks.\n"
        f"{json.dumps(top_pool, indent=2, ensure_ascii=False)}"
    )
    story, provider = call_free_llm_json(prompt)
    cleaned = _sanitize_story(
        story,
        handle=handle,
        chosen_candidates=top_pool[:count],
        language=lang,
        voice_mode=voice_mode,
    )
    if template:
        cleaned["template"] = template
    cleaned = append_sponsor_ad_scene(cleaned, ad_config)
    return cleaned, provider


def _count_changed_scenes(orig_scenes: List[dict], new_scenes: List[dict]) -> int:
    """Count how many scenes genuinely rewrote narration compared to the prior draft."""
    orig_lines = [" ".join(str(s.get("narration", "")).lower().split()) for s in orig_scenes]
    new_lines = [" ".join(str(s.get("narration", "")).lower().split()) for s in new_scenes]
    changed = 0
    for idx, line in enumerate(new_lines):
        if idx >= len(orig_lines) or (line and line != orig_lines[idx]):
            changed += 1
    return changed


def revise_story(
    current_story: dict,
    instruction: str,
    candidates_payload: dict,
    handle: str = "@dailyindiabrief",
    ad_config: dict | None = None,
) -> Tuple[dict, str]:
    """Revise the current story or switch the whole video language from Telegram feedback."""
    top_pool = candidates_payload.get("corroborated_stories", [])[:8]
    recheck = candidates_payload.get("topic_recheck_results", [])
    detected_lang = detect_language_from_text(instruction)
    target_lang = detected_lang or normalize_language(current_story.get("language", "en"))
    lang_desc = LANGUAGE_LABELS.get(target_lang, LANGUAGE_LABELS["en"])
    voice_mode = current_story.get("voice_mode", "dual_host")
    low = instruction.lower()
    if "dual bunty" in low:
        voice_mode = "dual_bunty"
    elif "bunty" in low:
        voice_mode = "bunty"
    elif "single host" in low or "one voice" in low:
        voice_mode = "single_host"
    elif "dual host" in low or "two voices" in low:
        voice_mode = "dual_host"

    is_funny = any(k in low for k in ("funny", "funnier", "comedy", "humor", "humour", "witty", "joke", "roast", "banter", "sarcas"))
    is_serious = any(k in low for k in ("serious", "formal", "crisp", "professional", "calm"))

    style_rules = ""
    desired_rate = str(current_story.get("rate") or "+5%")
    if is_funny:
        desired_rate = "+10%"
        style_rules = (
            "\nMANDATORY COMEDY REWRITE RULES:\n"
            "- Do NOT return the same sentences with minor edits. Rewrite EVERY scene's narration, headline, and pop_lines "
            "with playful Indian observational humor, relatable wit, lighthearted punchlines, and expressive reactions (keep facts true!).\n"
            "- Set 'mood' across story scenes to 'smirk' or 'shock', set 'sfx' to 'boing' or 'pop', and set top-level 'rate' to '+10%'.\n"
        )
    elif is_serious:
        desired_rate = "+4%"
        style_rules = (
            "\nMANDATORY SERIOUS REWRITE RULES:\n"
            "- Rewrite EVERY scene's narration and headline in crisp, authoritative prime-time newsroom tone with zero slang.\n"
            "- Set 'mood' to 'serious' or 'neutral', 'sfx' to 'whoosh', and top-level 'rate' to '+4%'.\n"
        )

    prompt = (
        f"User Telegram feedback: {instruction!r}\n"
        f"Target WHOLE-VIDEO Language: {lang_desc} (language code: {target_lang})\n"
        f"Voice Mode: {voice_mode}\n"
        f"Channel handle: {handle}\n"
        f"{style_rules}\n"
        f"Current story JSON:\n{json.dumps(current_story, indent=2, ensure_ascii=False)}\n\n"
        f"Fresh topic re-check snippets (if user asked to re-check facts/players/prices):\n"
        f"{json.dumps(recheck, indent=2, ensure_ascii=False)}\n\n"
        f"Available verified news candidates (use if user asked for next/different news, more stories, or category):\n"
        f"{json.dumps(top_pool, indent=2, ensure_ascii=False)}\n\n"
        f"Apply the user's instruction faithfully. Keep the ENTIRE video in {lang_desc} with zero language mixing "
        f"(translate narration, headline, subtext, tag, story_titles, and ALL interactive_poll poll_options 1..N into {lang_desc}), "
        f"and return the complete updated story JSON."
    )
    revised, provider = call_free_llm_json(prompt)
    orig_scenes = current_story.get("scenes", [])
    rev_scenes = revised.get("scenes", [])
    min_needed = max(1, len(orig_scenes) // 2)
    if (is_funny or is_serious) and _count_changed_scenes(orig_scenes, rev_scenes) < min_needed:
        tone_lbl = "hilarious, witty, punchy comedy" if is_funny else "crisp, authoritative serious newsroom"
        retry_prompt = (
            prompt
            + f"\n\nCRITICAL REJECTION: Your previous draft kept the exact same narration lines! "
            f"Rewrite EVERY scene's narration and headline from scratch in a {tone_lbl} voice — zero copy-paste from the prior script."
        )
        revised2, provider2 = call_free_llm_json(retry_prompt)
        if _count_changed_scenes(orig_scenes, revised2.get("scenes", [])) > _count_changed_scenes(orig_scenes, rev_scenes):
            revised, provider = revised2, provider2

    # Preserve existing verified fact_checks/sources during style or language rewrites
    is_topic_switch = any(k in low for k in ("next", "another", "change news", "switch to", "ipl", "geopolitics"))
    if not is_topic_switch:
        prev_ver = current_story.get("verification", {})
        rev_ver = revised.setdefault("verification", {})
        if len(rev_ver.get("sources", [])) < len(prev_ver.get("sources", [])):
            rev_ver["sources"] = prev_ver.get("sources", [])
        if len(rev_ver.get("fact_checks", [])) < len(prev_ver.get("fact_checks", [])):
            rev_ver["fact_checks"] = prev_ver.get("fact_checks", [])
    revised["rate"] = desired_rate
    cleaned = _sanitize_story(
        revised,
        handle=handle,
        chosen_candidates=top_pool[:7],
        language=target_lang,
        voice_mode=voice_mode,
    )
    cleaned["rate"] = desired_rate
    if is_funny:
        for i, sc in enumerate(cleaned.get("scenes", [])):
            if sc.get("visual") not in ("interactive_poll", "sponsor_ad"):
                sc["mood"] = "smirk" if i % 2 == 0 else "shock"
                sc["sfx"] = "boing" if i % 2 == 1 else "pop"
    if current_story.get("template") and not cleaned.get("template"):
        cleaned["template"] = current_story["template"]
    cleaned = append_sponsor_ad_scene(cleaned, ad_config)
    return cleaned, provider
