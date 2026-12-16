"""FFmpeg libass subtitle generator for word-highlighted captions and Indic text shaping."""

from __future__ import annotations

import platform
from pathlib import Path
from typing import List

from audio_engine import SceneAudio, WordTiming, normalize_language

FONT_BY_LANG = {
    "en": ("Segoe UI" if platform.system() == "Windows" else "Liberation Sans"),
    "hi": ("Nirmala UI" if platform.system() == "Windows" else "Noto Sans Devanagari"),
    "kn": ("Nirmala UI" if platform.system() == "Windows" else "Noto Sans Kannada"),
    "ta": ("Nirmala UI" if platform.system() == "Windows" else "Noto Sans Tamil"),
    "te": ("Nirmala UI" if platform.system() == "Windows" else "Noto Sans Telugu"),
}


def _fmt_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60.0
    return f"{h}:{m:02d}:{s:05.2f}"


def _escape_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def _group_chunks(words: List[WordTiming], chunk_size: int = 3) -> List[List[WordTiming]]:
    return [words[i : i + chunk_size] for i in range(0, len(words), chunk_size)]


def build_ass_file(
    story: dict,
    scene_audios: List[SceneAudio],
    out_ass: Path,
    use_ass_headlines: bool = False,
) -> Path:
    """Write an .ass subtitle script with synchronized word-highlighted captions.

    When use_ass_headlines is True (used for non-Latin Indic languages), scene headlines,
    subtexts, tags, and ticker text are also rendered via libass for proper HarfBuzz shaping.
    """
    lang = normalize_language(story.get("language", "en"))
    font_name = FONT_BY_LANG.get(lang, "Segoe UI")

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font_name},50,&H00FFFFFF,&H00FFFFFF,&H00141826,&H550A0E1A,-1,0,0,0,100,100,0,0,3,16,0,2,60,60,415,1
Style: Headline,{font_name},64,&H00FFFFFF,&H00FFFFFF,&H000A0F1E,&H00000000,-1,0,0,0,100,100,0,0,1,4,2,5,90,90,40,1
Style: Subtext,{font_name},36,&H00E8D4C2,&H00FFFFFF,&H000A0F1E,&H00000000,0,0,0,0,100,100,0,0,1,3,1,5,100,100,40,1
Style: Tag,{font_name},30,&H001C140A,&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,1,0,0,5,40,40,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: List[str] = []

    all_words: List[WordTiming] = []
    for sa in scene_audios:
        all_words.extend(sa.words)

    for chunk in _group_chunks(all_words, chunk_size=3):
        if not chunk:
            continue
        # Emit one sub-event per spoken word in the chunk so only the active word lights up in gold
        for idx, active_w in enumerate(chunk):
            w_start = max(0.0, active_w.start - 0.02)
            w_end = chunk[idx + 1].start - 0.02 if idx + 1 < len(chunk) else active_w.end + 0.14
            if w_end <= w_start:
                w_end = w_start + 0.08
            styled_parts = []
            for j, w in enumerate(chunk):
                safe = _escape_ass(w.text)
                if j == idx:
                    styled_parts.append(f"{{\\c&H000AD6FF&\\b1}}{safe}{{\\c&H00FFFFFF&}}")
                else:
                    styled_parts.append(safe)
            events.append(
                f"Dialogue: 2,{_fmt_time(w_start)},{_fmt_time(w_end)},Caption,,0,0,0,,{' '.join(styled_parts)}"
            )

    if use_ass_headlines:
        scenes = story.get("scenes", [])
        for sa in scene_audios:
            sc = scenes[sa.index]
            t0 = _fmt_time(sa.start + 0.04)
            t1 = _fmt_time(sa.start + sa.duration - 0.04)
            tag = _escape_ass(str(sc.get("tag", "")))
            headline = _escape_ass(str(sc.get("headline", "")))
            subtext = _escape_ass(str(sc.get("subtext", "")))
            if tag:
                events.append(f"Dialogue: 1,{t0},{t1},Tag,,0,0,0,,{{\\pos(540,258)\\fad(160,80)}}{tag}")
            if headline:
                events.append(f"Dialogue: 1,{t0},{t1},Headline,,0,0,0,,{{\\pos(540,760)\\fad(200,80)}}{headline}")
            if subtext:
                events.append(f"Dialogue: 1,{t0},{t1},Subtext,,0,0,0,,{{\\pos(540,910)\\fad(220,80)}}{subtext}")

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return out_ass
