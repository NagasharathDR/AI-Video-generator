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


def compute_poll_layout(n_opts: int, cx: int = 540, cy: int = 445) -> dict:
    """Compute exact 1-col (<=5) or 2-col (6..10) interactive poll coordinates shared by Pillow & libass."""
    n = max(1, min(10, int(n_opts)))
    use_two_cols = n >= 6
    cols = 2 if use_two_cols else 1
    n_rows = (n + cols - 1) // cols
    if use_two_cols:
        box_w = 420
        col_gap = 18
        total_w = cols * box_w + col_gap
        row_h = 66 if n_rows <= 3 else (56 if n_rows == 4 else 48)
        gap_y = 12 if n_rows <= 3 else (8 if n_rows == 4 else 6)
        badge_w = 38
        lbl_offset = 58
        pct_pad = 64
        font_size = 24
    else:
        box_w = 800
        col_gap = 0
        total_w = box_w
        row_h = 68 if n <= 3 else (58 if n == 4 else 50)
        gap_y = 12 if n <= 3 else (10 if n == 4 else 8)
        badge_w = 46
        lbl_offset = 72
        pct_pad = 78
        font_size = 29

    cta_h = 44 if n <= 3 else 40
    grid_h = n_rows * row_h + max(0, n_rows - 1) * gap_y
    total_h = grid_h + 10 + cta_h
    start_y = max(cy - 152, cy + 16 - total_h // 2)
    grid_x0 = cx - total_w // 2
    return {
        "n_opts": n,
        "use_two_cols": use_two_cols,
        "cols": cols,
        "n_rows": n_rows,
        "box_w": box_w,
        "col_gap": col_gap,
        "total_w": total_w,
        "row_h": row_h,
        "gap_y": gap_y,
        "badge_w": badge_w,
        "lbl_offset": lbl_offset,
        "pct_pad": pct_pad,
        "font_size": font_size,
        "cta_h": cta_h,
        "grid_h": grid_h,
        "start_y": start_y,
        "grid_x0": grid_x0,
        "cx": cx,
        "cy": cy,
    }


def build_ass_file(
    story: dict,
    scene_audios: List[SceneAudio],
    out_ass: Path,
    use_ass_headlines: bool = False,
    has_presenter: bool = True,
) -> Path:
    """Write an .ass subtitle script with synchronized word-highlighted captions.

    When use_ass_headlines is True (used for non-Latin Indic languages), scene headlines,
    subtexts, tags, and interactive poll labels are rendered via libass for proper HarfBuzz shaping.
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
Style: Caption,{font_name},50,&H00FFFFFF,&H00FFFFFF,&H00141826,&H550A0E1A,-1,0,0,0,100,100,0,0,3,16,0,2,60,60,460,1
Style: Headline,{font_name},64,&H00FFFFFF,&H00FFFFFF,&H000A0F1E,&H00000000,-1,0,0,0,100,100,0,0,1,4,2,5,90,90,40,1
Style: Subtext,{font_name},36,&H00E8D4C2,&H00FFFFFF,&H000A0F1E,&H00000000,0,0,0,0,100,100,0,0,1,3,1,5,100,100,40,1
Style: Tag,{font_name},30,&H001C140A,&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,1,0,0,5,40,40,20,1
Style: PollOption,{font_name},28,&H00FFFFFF,&H00FFFFFF,&H00121828,&H00000000,-1,0,0,0,100,100,0,0,1,2,0,4,20,20,20,1
Style: PollOptionSmall,{font_name},24,&H00FFFFFF,&H00FFFFFF,&H00121828,&H00000000,-1,0,0,0,100,100,0,0,1,2,0,4,20,20,20,1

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
        card_top = 195 if has_presenter else 225
        cy = card_top + (250 if has_presenter else 285)
        for sa in scene_audios:
            sc = scenes[sa.index]
            t0 = _fmt_time(sa.start + 0.04)
            t1 = _fmt_time(sa.start + sa.duration - 0.04)
            tag = _escape_ass(str(sc.get("tag", "")))
            headline = _escape_ass(str(sc.get("headline", "")))
            subtext = _escape_ass(str(sc.get("subtext", "")))
            tag_y = card_top + (63 if has_presenter else 75)
            head_y = card_top + (565 if has_presenter else 635)
            sub_y = head_y + 150
            if tag:
                events.append(f"Dialogue: 1,{t0},{t1},Tag,,0,0,0,,{{\\pos(540,{tag_y})\\fad(160,80)}}{tag}")
            if headline:
                events.append(f"Dialogue: 1,{t0},{t1},Headline,,0,0,0,,{{\\pos(540,{head_y})\\fad(200,80)}}{headline}")
            if subtext:
                events.append(f"Dialogue: 1,{t0},{t1},Subtext,,0,0,0,,{{\\pos(540,{sub_y})\\fad(220,80)}}{subtext}")

            vis = sc.get("visual")
            if vis == "interactive_poll":
                opts = list(sc.get("poll_options", []))[:10]
                if opts:
                    lay = compute_poll_layout(len(opts), cx=540, cy=cy)
                    p_style = "PollOptionSmall" if lay["use_two_cols"] else "PollOption"
                    max_chars = 22 if lay["use_two_cols"] else 34
                    for idx, opt in enumerate(opts):
                        lbl = " ".join(str(opt.get("label", f"Story {idx + 1}")).split())
                        if len(lbl) > max_chars:
                            lbl = (lbl[: max_chars - 1].rsplit(" ", 1)[0] or lbl[: max_chars - 1]).rstrip() + "…"
                        col_i = idx // lay["n_rows"] if lay["use_two_cols"] else 0
                        row_i = idx % lay["n_rows"] if lay["use_two_cols"] else idx
                        x0 = lay["grid_x0"] + col_i * (lay["box_w"] + lay["col_gap"])
                        y0 = lay["start_y"] + row_i * (lay["row_h"] + lay["gap_y"])
                        tx = x0 + lay["lbl_offset"]
                        ty = y0 + lay["row_h"] // 2
                        delay = min(1.1, idx * 0.16) + 0.08
                        opt_t0 = _fmt_time(min(sa.start + sa.duration - 0.15, sa.start + delay))
                        events.append(
                            f"Dialogue: 2,{opt_t0},{t1},{p_style},,0,0,0,,{{\\pos({tx},{ty})\\fad(140,60)}}{_escape_ass(lbl)}"
                        )
            elif vis == "meme_pop":
                items = list(sc.get("pop_lines", []))[:3]
                row_h, gap = 78, 18
                start_y = cy - ((len(items) * row_h + max(0, len(items) - 1) * gap) // 2)
                tx = 540 - 370 + 62
                for idx, txt in enumerate(items):
                    ty = start_y + idx * (row_h + gap) + row_h // 2
                    opt_t0 = _fmt_time(min(sa.start + sa.duration - 0.15, sa.start + idx * 0.35 + 0.10))
                    events.append(
                        f"Dialogue: 2,{opt_t0},{t1},PollOption,,0,0,0,,{{\\pos({tx},{ty})\\fad(140,60)}}{_escape_ass(str(txt))}"
                    )
            elif vis == "counter" and sc.get("stat_label"):
                lbl = _escape_ass(str(sc.get("stat_label", "")))
                events.append(
                    f"Dialogue: 2,{t0},{t1},Subtext,,0,0,0,,{{\\pos(540,{cy + 166})\\fad(140,60)}}{lbl}"
                )
            elif vis == "sponsor_ad":
                brand = str(sc.get("ad_brand") or "").strip()
                cta = str(sc.get("ad_cta") or "").strip()
                if brand and not brand.isascii():
                    events.append(
                        f"Dialogue: 2,{t0},{t1},PollOption,,0,0,0,,{{\\an5\\pos(540,{cy - 44})\\fad(140,60)}}{_escape_ass(brand)}"
                    )
                if cta and not cta.isascii():
                    events.append(
                        f"Dialogue: 2,{t0},{t1},Tag,,0,0,0,,{{\\pos(540,{cy + 39})\\fad(140,60)}}{_escape_ass(cta)}"
                    )

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return out_ass
