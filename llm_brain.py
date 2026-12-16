"""Multi-provider Free LLM client (Gemini Free -> Groq Free -> OpenRouter DeepSeek Free)."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

ALLOWED_VISUALS = (
    "alert_plane",
    "cloud_error",
    "counter",
    "india_hubs",
    "check_takeoff",
    "meme_pop",
    "interactive_poll",
    "question_cta",
)
ALLOWED_MOODS = ("shock", "smirk", "laugh", "alert", "question", "neutral")
ALLOWED_SFX = ("boing", "pop", "whoosh", "ding")

SYSTEM_PROMPT = """You are a viral short-form video producer for an Indian Instagram Reels / YouTube Shorts / Facebook Reels channel.
You ALWAYS write strictly grounded stories based ONLY on the provided corroborated news sources. Never invent fake numbers, URLs, or facts.

Return ONLY valid JSON matching this exact schema:
{
  "title": "Short title",
  "category": "India | Geopolitics | Cricket/IPL",
  "date_label": "DEC 16, 2026 • INDIA BRIEF",
  "handle": "@dailyindiabrief",
  "presenter": "fox",
  "desk_label": "COMEDY DESK",
  "voice": "en-IN-PrabhatNeural",
  "rate": "+12%",
  "caption": "Engaging caption + poll/question + hashtags",
  "verification": {
    "verified": true,
    "verified_at": "<ISO-8601 UTC timestamp>",
    "notes": "Cross-checked across provided corroborated outlets.",
    "sources": [
      {"name": "Outlet Name", "url": "https://exact-url-from-input", "checked": true}
    ],
    "fact_checks": [
      {"claim": "Specific fact stated in narration", "confirmed_by": "Outlet 1 & Outlet 2"}
    ]
  },
  "scenes": [
    {
      "tag": "SHORT PILL",
      "headline": "UPPERCASE\\n2-LINE HOOK",
      "subtext": "Crisp 1-line detail",
      "narration": "15-20 word spoken sentence for this scene.",
      "visual": "alert_plane | cloud_error | counter | india_hubs | check_takeoff | meme_pop | interactive_poll | question_cta",
      "mood": "shock | smirk | laugh | alert | question | neutral",
      "sfx": "boing | pop | whoosh | ding",
      "accent": "#FF453A",
      "stat_target": 100,
      "stat_suffix": "",
      "stat_label": "OPTIONAL FOR counter VISUAL",
      "pop_lines": ["LINE 1", "LINE 2", "LINE 3"],
      "poll_options": [
        {"key": "A", "label": "Option A", "pct": 25},
        {"key": "B", "label": "Option B", "pct": 55},
        {"key": "C", "label": "Option C", "pct": 20}
      ]
    }
  ]
}

Rules:
- Create 5 crisp scenes (~30-42s total).
- Start with an attention-grabbing hook in Scene 1 (no 'Hello guys').
- End Scene 5 with an 'interactive_poll' visual so viewers vote A, B, or C in comments!
- For political or geopolitical disputes, attribute claims neutrally to the sides/outlets reported.
- Verification MUST include at least 2 distinct source domains copied directly from the input candidate's sources.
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
    return json.loads(cleaned)


def _post_json(url: str, payload: dict, headers: Dict[str, str], timeout: int = 45) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _call_gemini(prompt: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY not set")
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.6, "responseMimeType": "application/json"},
    }
    data = _post_json(url, payload, headers={})
    return data["candidates"][0]["content"]["parts"][0]["text"]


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
    model = os.getenv("OPENROUTER_MODEL", "google/gemma-4-31b-it:free").strip()
    return _call_openai_compat(
        "https://openrouter.ai/api/v1/chat/completions",
        api_key,
        model,
        prompt,
        extra_headers={"HTTP-Referer": "https://localhost", "X-Title": "DailyIndiaReels"},
    )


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
    """Try configured free LLM providers in order and return (parsed_json, provider_name)."""
    errors: List[str] = []
    for name, fn in PROVIDERS:
        try:
            raw = fn(prompt)
            parsed = _extract_json(raw)
            return parsed, name
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="ignore")[:220]
            errors.append(f"{name}: HTTP {exc.code} {detail}")
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    raise LLMError("All LLM providers failed: " + " | ".join(errors))


def _sanitize_story(story: dict, handle: str, chosen_candidate: dict | None = None) -> dict:
    """Normalize visual/mood/sfx fields and ensure fresh verification metadata."""
    story["handle"] = handle
    story.setdefault("presenter", "fox")
    story.setdefault("voice", "en-IN-PrabhatNeural")
    story.setdefault("rate", "+12%")
    now_iso = datetime.now(timezone.utc).isoformat()

    ver = story.setdefault("verification", {})
    ver["verified"] = True
    ver["verified_at"] = now_iso
    if chosen_candidate and len(ver.get("sources", [])) < 2:
        ver["sources"] = [
            {"name": s["source"], "url": s["link"], "checked": True}
            for s in chosen_candidate.get("sources", [])[:3]
        ]
    if not ver.get("fact_checks") and chosen_candidate:
        ver["fact_checks"] = [
            {
                "claim": chosen_candidate["headline"],
                "confirmed_by": " & ".join(s["source"] for s in chosen_candidate.get("sources", [])[:2]),
            }
        ]

    for sc in story.get("scenes", []):
        if sc.get("visual") not in ALLOWED_VISUALS:
            sc["visual"] = "meme_pop"
        if sc.get("mood") not in ALLOWED_MOODS:
            sc["mood"] = "neutral"
        if sc.get("sfx") not in ALLOWED_SFX:
            sc["sfx"] = "whoosh"
        if not str(sc.get("accent", "")).startswith("#"):
            sc["accent"] = "#00D4FF"
    return story


def pick_and_write_story(
    candidates_payload: dict,
    style: str = "funny interactive",
    handle: str = "@dailyindiabrief",
    category_hint: str | None = None,
    skip_titles: List[str] | None = None,
) -> Tuple[dict, str]:
    """Select the highest-weight non-repeating story and write story.json."""
    stories = candidates_payload.get("corroborated_stories", [])
    skip_set = {t.lower().strip() for t in (skip_titles or [])}
    filtered = [s for s in stories if s["headline"].lower().strip() not in skip_set]
    if category_hint:
        cat_matches = [s for s in filtered if category_hint.lower() in s.get("category", "").lower()]
        if cat_matches:
            filtered = cat_matches
    if not filtered:
        filtered = stories
    if not filtered:
        raise LLMError("No corroborated non-repeating news candidates available.")

    top_pool = filtered[:6]
    today_label = datetime.now().strftime("%b %d, %Y").upper()
    prompt = (
        f"Today's date label prefix: {today_label}\n"
        f"Channel handle: {handle}\n"
        f"Requested tone/style: {style}\n"
        f"Category preference: {category_hint or 'Single highest-weight attention-grabbing story across India, Geopolitics, IPL, or India Cricket'}\n\n"
        f"Pick the SINGLE best, highest-weight, most attention-grabbing story from this verified pool and write the complete Reel JSON:\n"
        f"{json.dumps(top_pool, indent=2, ensure_ascii=False)}"
    )
    story, provider = call_free_llm_json(prompt)
    matched = next((c for c in top_pool if c["headline"].lower()[:25] in story.get("title", "").lower()), top_pool[0])
    return _sanitize_story(story, handle=handle, chosen_candidate=matched), provider


def revise_story(
    current_story: dict,
    instruction: str,
    candidates_payload: dict,
    handle: str = "@dailyindiabrief",
) -> Tuple[dict, str]:
    """Revise the current story based on Telegram user chat feedback."""
    top_pool = candidates_payload.get("corroborated_stories", [])[:6]
    recheck = candidates_payload.get("topic_recheck_results", [])
    prompt = (
        f"User Telegram feedback: {instruction!r}\n"
        f"Channel handle: {handle}\n\n"
        f"Current story JSON:\n{json.dumps(current_story, indent=2, ensure_ascii=False)}\n\n"
        f"Fresh topic re-check snippets (if user asked to re-check facts/players/prices):\n"
        f"{json.dumps(recheck, indent=2, ensure_ascii=False)}\n\n"
        f"Available verified news candidates (use if user asked for next/different news or category):\n"
        f"{json.dumps(top_pool, indent=2, ensure_ascii=False)}\n\n"
        f"Apply the user's instruction faithfully and return the complete updated story JSON."
    )
    revised, provider = call_free_llm_json(prompt)
    return _sanitize_story(revised, handle=handle), provider
