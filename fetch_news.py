"""Free multi-source RSS news fetcher across India, Geopolitics, IPL & India Cricket."""

from __future__ import annotations

import argparse
import email.utils
import html
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Tuple
from urllib.parse import urlparse

from history_store import HistoryStore, extract_keywords

DEFAULT_NEWS_TOPICS: List[str] = [
    "India",
    "Geopolitics",
    "IPL",
    "Cricket",
    "Gold",
    "Share Market",
    "Olympics",
    "AI Tech",
]

# (Source Name, Category, RSS URL, Optional Keyword Filter)
RSS_FEEDS: List[Tuple[str, str, str, Tuple[str, ...] | None]] = [
    ("The Hindu - National", "India", "https://www.thehindu.com/news/national/feeder/default.rss", None),
    ("Indian Express - India", "India", "https://indianexpress.com/section/india/feed/", None),
    ("Times of India - India", "India", "https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms", None),
    ("NDTV - India", "India", "https://feeds.feedburner.com/ndtvnews-india-news", None),
    ("Google News India", "India", "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en", None),
    ("LiveMint - Business & Markets", "Tech/Business", "https://www.livemint.com/rss/news", None),
    ("ET Markets", "Tech/Business", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms", None),
    ("The Hindu - Business", "Tech/Business", "https://www.thehindu.com/business/feeder/default.rss", None),
    ("The Hindu - SciTech", "Tech/Business", "https://www.thehindu.com/sci-tech/technology/feeder/default.rss", None),
    ("Google News India Tech & Biz", "Tech/Business", "https://news.google.com/rss/search?q=(ISRO+OR+AI+OR+RBI+OR+UPI+OR+startup+OR+Sensex+OR+tech)+India+when:2d&hl=en-IN&gl=IN&ceid=IN:en", None),
    ("BBC World", "Geopolitics", "https://feeds.bbci.co.uk/news/world/rss.xml", None),
    ("Google News Geopolitics", "Geopolitics", "https://news.google.com/rss/search?q=geopolitics+OR+India+foreign+policy+OR+global+summit+when:2d&hl=en-IN&gl=IN&ceid=IN:en", None),
    ("ESPNcricinfo", "Cricket/IPL", "https://www.espncricinfo.com/rss/content/story/feeds/0.xml", ("india", "ipl", "bcci", "rohit", "kohli", "bumrah", "dhoni", "csk", "mi", "rcb", "kkr", "srh", "rr", "dc", "pbks", "lsg", "gt")),
    ("The Hindu - Cricket", "Cricket/IPL", "https://www.thehindu.com/sport/cricket/feeder/default.rss", ("india", "ipl", "bcci", "test", "odi", "t20", "virat", "rohit", "bumrah")),
    ("The Hindu - Sport", "Sports", "https://www.thehindu.com/sport/feeder/default.rss", None),
    ("BBC Sport", "Sports", "https://feeds.bbci.co.uk/sport/rss.xml", None),
    ("Google News IPL & India Cricket", "Cricket/IPL", "https://news.google.com/rss/search?q=IPL+OR+%22India+cricket%22+OR+BCCI+when:2d&hl=en-IN&gl=IN&ceid=IN:en", None),
]

HIGH_ATTENTION_TERMS = {
    "crore", "lakh", "billion", "million", "record", "historic", "first", "ban",
    "banned", "launch", "launched", "isro", "rbi", "upi", "rupee", "gold", "silver",
    "sensex", "nifty", "share", "shares", "stock", "stocks", "olympics", "olympic",
    "medal", "deal", "summit", "tax", "free", "ai", "crash", "breakthrough", "rule",
    "warning", "scam", "alert", "shock", "expensive", "retire", "retires", "verdict",
}


def parse_topics_text(raw: str) -> List[str]:
    """Parse comma/semicolon/newline-separated topic phrases cleanly."""
    parts = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"[,;\n]+", raw or "")]
    out: List[str] = []
    seen = set()
    for p in parts:
        if p and p.lower() not in seen:
            out.append(p)
            seen.add(p.lower())
    return out


def load_configured_topics(state_path: Path | None = None) -> List[str]:
    """Load custom news search topics from bot_state.json, NEWS_TOPICS env, or defaults."""
    if state_path and state_path.exists():
        try:
            st = json.loads(state_path.read_text(encoding="utf-8"))
            saved = st.get("custom_topics")
            if isinstance(saved, list) and saved:
                cleaned = [str(t).strip() for t in saved if str(t).strip()]
                if cleaned:
                    return cleaned
        except Exception:
            pass
    env_raw = os.getenv("NEWS_TOPICS", "").strip()
    if env_raw:
        parsed = parse_topics_text(env_raw)
        if parsed:
            return parsed
    return list(DEFAULT_NEWS_TOPICS)


def build_topic_feeds(topics: List[str]) -> List[Tuple[str, str, str, Tuple[str, ...] | None]]:
    """Build dynamic Google News (IN + Global) & Bing News RSS feeds for any custom topics."""
    feeds: List[Tuple[str, str, str, Tuple[str, ...] | None]] = []
    focused = len(topics) <= 3
    for topic in topics[:8]:
        low = topic.lower()
        # Skip topics already covered by dedicated built-in Google News feeds when using broad defaults
        if not focused and low in ("india", "geopolitics"):
            continue
        cat = "Cricket/IPL" if any(k in low for k in ("ipl", "cricket")) else (
            "Sports" if any(k in low for k in ("olympic", "sport", "chess", "football", "hockey", "badminton")) else
            "Tech/Business" if any(k in low for k in ("gold", "silver", "share", "stock", "market", "sensex", "nifty", "crypto", "bitcoin", "ai", "tech")) else
            "Custom Topic"
        )
        # Keep query faithful to what the user asked without forcing 'India' onto global topics like Bangladesh
        q_str = f'"{topic}" when:3d' if " " in topic else f"{topic} when:3d"
        q_google = urllib.parse.quote_plus(q_str)
        url_g_in = f"https://news.google.com/rss/search?q={q_google}&hl=en-IN&gl=IN&ceid=IN:en"
        feeds.append((f"Topic: {topic}", cat, url_g_in, None))
        if focused:
            url_g_us = f"https://news.google.com/rss/search?q={q_google}&hl=en-US&gl=US&ceid=US:en"
            feeds.append((f"Topic Global: {topic}", cat, url_g_us, None))
        q_bing = urllib.parse.quote_plus(topic)
        url_b = f"https://www.bing.com/news/search?q={q_bing}&format=rss"
        feeds.append((f"Bing: {topic}", cat, url_b, None))
    return feeds
LOW_SIGNAL_PHRASES = (
    "yearender", "horoscope", "panchang", "quiz", "crossword", "will hear",
    "live updates:", "morning briefing", "evening wrap",
)


def _parse_pub_age_hours(pub_date: str) -> float:
    if not pub_date:
        return 24.0
    try:
        dt = email.utils.parsedate_to_datetime(pub_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hours = (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds() / 3600.0
        return max(0.0, hours)
    except Exception:
        return 24.0


def _clean_summary(raw: str, max_len: int = 320) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def _fetch_feed(
    source_name: str,
    category: str,
    url: str,
    kw_filter: Tuple[str, ...] | None,
    limit: int = 14,
) -> List[dict]:
    req = urllib.request.Request(url, headers={"User-Agent": "DailyIndiaReelsBot/1.0"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        xml_bytes = resp.read()
    root = ET.fromstring(xml_bytes)
    items: List[dict] = []
    for item in root.findall(".//item")[: limit * 2]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        summary = _clean_summary(item.findtext("description") or "")
        if not title or not link:
            continue
        if kw_filter is not None:
            low = f"{title} {summary}".lower()
            if not any(tok in low for tok in kw_filter):
                continue
        age_h = _parse_pub_age_hours(pub_date)
        src_el = item.find("source")
        pub_name = (src_el.text or "").strip() if src_el is not None else ""
        src_url = src_el.attrib.get("url", "").strip() if src_el is not None else ""
        domain = urlparse(src_url or link).netloc.lower().lstrip("www.")
        items.append(
            {
                "source": pub_name or source_name,
                "domain": domain,
                "category": category,
                "title": title,
                "summary": summary,
                "link": link,
                "pub_date": pub_date,
                "age_hours": round(age_h, 1),
                "keywords": sorted(extract_keywords(f"{title} {summary[:140]}")),
                "title_keywords": sorted(extract_keywords(title)),
            }
        )
        if len(items) >= limit:
            break
    return items


def fetch_topic_context(query: str, limit: int = 6) -> List[dict]:
    """Fetch fresh Google News India RSS snippets when the user asks to re-check facts."""
    q = urllib.parse.quote_plus(f"{query} when:2d")
    url = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
    try:
        items = _fetch_feed("Google News Search", "Recheck", url, None, limit=limit)
        return [{"title": it["title"], "summary": it["summary"], "link": it["link"]} for it in items]
    except Exception:
        return []


def fetch_verified_candidates(
    out_path: Path,
    history_path: Path | None = None,
    custom_topics: List[str] | None = None,
    state_path: Path | None = None,
) -> dict:
    """Fetch headlines across India, Geopolitics, Cricket, Markets & custom topics and score by weight."""
    active_topics = custom_topics if custom_topics is not None else load_configured_topics(state_path)
    feeds_to_fetch = list(RSS_FEEDS) + build_topic_feeds(active_topics)

    focused = len(active_topics) <= 3
    all_items: List[dict] = []
    errors: List[str] = []

    def _fetch_one(spec: Tuple[str, str, str, Tuple[str, ...] | None]) -> Tuple[str, List[dict], str | None]:
        name, cat, url, kw_filter = spec
        try:
            feed_lim = 25 if (focused and (name.startswith("Topic") or name.startswith("Bing:"))) else 14
            return name, _fetch_feed(name, cat, url, kw_filter, limit=feed_lim), None
        except Exception as exc:
            return name, [], str(exc)

    with ThreadPoolExecutor(max_workers=8) as pool:
        for name, items_got, err in pool.map(_fetch_one, feeds_to_fetch):
            if err:
                errors.append(f"{name}: {err}")
            else:
                all_items.extend(items_got)

    history = HistoryStore(history_path) if history_path else None
    topic_terms = [t.lower().strip() for t in active_topics if t.strip()]
    topic_tokens = {tok for t in topic_terms for tok in t.split() if len(tok) >= 2}

    # Cross-source corroboration: match items sharing >= 2 meaningful non-topic keywords across distinct outlets
    corroborated: List[dict] = []
    used = set()
    for i, item in enumerate(all_items):
        if i in used:
            continue
        kw_i = set(item["keywords"]) - (topic_tokens if focused else set())
        title_kw_i = set(item.get("title_keywords", item["keywords"])) - (topic_tokens if focused else set())
        matches = [item]
        sources_seen = {item["source"]}
        for j in range(i + 1, len(all_items)):
            other = all_items[j]
            if other["source"] in sources_seen:
                continue
            other_kw = set(other["keywords"]) - (topic_tokens if focused else set())
            other_title_kw = set(other.get("title_keywords", other["keywords"])) - (topic_tokens if focused else set())
            title_overlap = len(title_kw_i & other_title_kw)
            full_overlap = len(kw_i & other_kw)
            if title_overlap >= 2 or full_overlap >= 3:
                matches.append(other)
                sources_seen.add(other["source"])
                used.add(j)

        domains_seen = {m.get("domain") or urlparse(m["link"]).netloc.lower().lstrip("www.") for m in matches}
        if len(sources_seen) >= 2 and len(domains_seen) >= 2:
            if history and history.is_duplicate(item["title"]):
                continue
            min_age = min(m["age_hours"] for m in matches)
            # High-weight formula: outlet count + recency + attention + custom topic boost - filler penalty
            freshness_bonus = max(0.0, 24.0 - min_age) * 0.65
            combined_low = f"{item['title']} {item.get('summary', '')}".lower()
            title_low = item["title"].lower()
            attention_hits = sum(1 for term in HIGH_ATTENTION_TERMS if re.search(rf"\b{re.escape(term)}\b", combined_low))
            attention_bonus = min(20.0, attention_hits * 5.0)
            matched_topics = [
                t for t in topic_terms
                if any(re.search(rf"\b{re.escape(tok)}\b", title_low) for tok in t.split() if len(tok) >= 2)
            ]
            topic_bonus = min(28.0, len(matched_topics) * 14.0)
            filler_penalty = 22.0 if any(p in combined_low for p in LOW_SIGNAL_PHRASES) else 0.0
            weight_score = round(len(sources_seen) * 24.0 + freshness_bonus + attention_bonus + topic_bonus - filler_penalty, 1)
            corroborated.append(
                {
                    "headline": item["title"],
                    "category": item["category"],
                    "matched_topics": matched_topics,
                    "source_count": len(sources_seen),
                    "min_age_hours": min_age,
                    "weight_score": weight_score,
                    "sources": [
                        {"source": m["source"], "title": m["title"], "summary": m.get("summary", ""), "link": m["link"]}
                        for m in matches
                    ],
                }
            )

    corroborated.sort(key=lambda s: s["weight_score"], reverse=True)

    payload = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "configured_topics": active_topics,
        "total_items": len(all_items),
        "corroborated_count": len(corroborated),
        "corroborated_stories": corroborated,
        "all_headlines": [{k: v for k, v in it.items() if k != "keywords"} for it in all_items[:35]],
        "feed_errors": errors,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch live RSS news with cross-source verification")
    parser.add_argument("--out", default="output/news_candidates.json", help="Output JSON path")
    parser.add_argument("--history", default="data/history.json", help="History JSON path for dedup")
    args = parser.parse_args()
    data = fetch_verified_candidates(Path(args.out), Path(args.history))
    print(f"FETCHED_ITEMS: {data['total_items']}")
    print(f"CORROBORATED_2PLUS_SOURCES: {data['corroborated_count']}")
    for idx, st in enumerate(data["corroborated_stories"][:8], start=1):
        print(f"  {idx}. [{st['category']} | {st['source_count']} sources | wt={st['weight_score']}] {st['headline']}")
    if data["feed_errors"]:
        print(f"FEED_ERRORS: {data['feed_errors']}")


if __name__ == "__main__":
    main()
