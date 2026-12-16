"""Mandatory pre-render news reverification safety gate."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List
from urllib.parse import urlparse


class VerificationError(RuntimeError):
    """Raised when story.json fails pre-render news verification."""


def verify_story(story: dict, max_age_hours: int = 36, allow_stale: bool = False) -> List[str]:
    """Validate that a story is reverified with >=2 independent credible sources.

    Returns a formatted list of verification summary lines, or raises VerificationError.
    """
    ver = story.get("verification")
    if not isinstance(ver, dict):
        raise VerificationError("Missing 'verification' block in story.json. Refusing to render unverified news.")

    if ver.get("verified") is not True:
        raise VerificationError("'verification.verified' must be true before generating a Reel.")

    verified_at_raw = ver.get("verified_at", "")
    try:
        verified_dt = datetime.fromisoformat(verified_at_raw.replace("Z", "+00:00"))
        if verified_dt.tzinfo is None:
            verified_dt = verified_dt.replace(tzinfo=timezone.utc)
    except Exception as exc:
        raise VerificationError(f"Invalid 'verification.verified_at' timestamp: {verified_at_raw}") from exc

    age = datetime.now(timezone.utc) - verified_dt.astimezone(timezone.utc)
    if not allow_stale and age > timedelta(hours=max_age_hours):
        raise VerificationError(
            f"News verification is stale ({age.total_seconds() / 3600:.1f}h old > {max_age_hours}h limit). Reverify news first."
        )

    sources = ver.get("sources", [])
    if not isinstance(sources, list) or len(sources) < 2:
        raise VerificationError("At least 2 independent verified sources are required in 'verification.sources'.")

    distinct_domains = set()
    lines = [
        f"TITLE: {story.get('title', 'Untitled')}",
        f"VERIFIED_AT: {verified_at_raw}",
        f"REVIEW_NOTES: {ver.get('notes', 'Cross-checked before render')}",
        "",
        "SOURCES:",
    ]

    for idx, src in enumerate(sources, start=1):
        name = str(src.get("name", "")).strip()
        url = str(src.get("url", "")).strip()
        checked = src.get("checked") is True
        if not name or not url or not checked:
            raise VerificationError(f"Source #{idx} must have 'name', 'url', and 'checked': true.")
        domain = urlparse(url).netloc.lower().lstrip("www.")
        if not domain:
            raise VerificationError(f"Source #{idx} has invalid URL: {url}")
        distinct_domains.add(domain)
        lines.append(f"  {idx}. {name} ({url})")

    if len(distinct_domains) < 2:
        raise VerificationError("Sources must come from at least 2 distinct domains/outlets.")

    fact_checks = ver.get("fact_checks", [])
    story_titles = story.get("story_titles", [])
    min_facts = min(len(story_titles), 3) if isinstance(story_titles, list) and len(story_titles) >= 2 else 1
    if not isinstance(fact_checks, list) or len(fact_checks) < min_facts:
        raise VerificationError(
            f"Include at least {min_facts} explicit 'verification.fact_checks' entries confirming covered stories."
        )

    lines.append("")
    lines.append("VERIFIED FACTS:")
    for fc in fact_checks:
        claim = str(fc.get("claim", "")).strip()
        confirmed_by = str(fc.get("confirmed_by", "")).strip()
        if not claim or not confirmed_by:
            raise VerificationError("Each fact_check must include 'claim' and 'confirmed_by'.")
        lines.append(f"  - {claim} [Confirmed by: {confirmed_by}]")

    return lines


def write_verification_report(report_lines: List[str], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
