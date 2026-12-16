"""9:16 (1080x1920) Motion-Graphics Frame Renderer for Daily Reels."""

from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Dict, List, Tuple

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from audio_engine import SceneAudio, WordTiming
from character import render_fox_anchor

WIDTH = 1080
HEIGHT = 1920
FPS = 30

FONT_SEARCH_DIRS = [
    Path(__file__).resolve().parent / "assets" / "fonts",
    Path("C:/Windows/Fonts"),
    Path("/usr/share/fonts/truetype/liberation"),
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/truetype/noto"),
]

FONT_FALLBACKS = {
    "segoeuib.ttf": ["segoeuib.ttf", "LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf", "NotoSans-Bold.ttf", "arialbd.ttf"],
    "segoeui.ttf": ["segoeui.ttf", "LiberationSans-Regular.ttf", "DejaVuSans.ttf", "NotoSans-Regular.ttf", "arial.ttf"],
    "segoeuisl.ttf": ["segoeuisl.ttf", "segoeui.ttf", "LiberationSans-Regular.ttf", "DejaVuSans.ttf"],
}


def _load_font(filename: str, size: int) -> ImageFont.FreeTypeFont:
    candidates = FONT_FALLBACKS.get(filename, [filename])
    for name in candidates:
        for directory in FONT_SEARCH_DIRS:
            path = directory / name
            if path.exists():
                return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _ease_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def _build_base_background() -> np.ndarray:
    """Precompute a sleek dark navy gradient + subtle tech grid."""
    y = np.linspace(0.0, 1.0, HEIGHT, dtype=np.float32)[:, None]
    r = (9.0 + 10.0 * y).astype(np.float32)
    g = (14.0 + 14.0 * y).astype(np.float32)
    b = (30.0 + 22.0 * y).astype(np.float32)
    bg = np.stack([np.broadcast_to(r, (HEIGHT, WIDTH)), np.broadcast_to(g, (HEIGHT, WIDTH)), np.broadcast_to(b, (HEIGHT, WIDTH))], axis=-1).copy()

    # Subtle 72px grid
    bg[::72, :, :] += 7.0
    bg[:, ::72, :] += 7.0
    return bg


def _build_radial_mask() -> np.ndarray:
    """Precompute a normalized radial falloff mask centered in the upper card zone."""
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    dx = (xx - WIDTH * 0.5) / 560.0
    dy = (yy - 680.0) / 560.0
    dist2 = dx * dx + dy * dy
    mask = np.exp(-dist2 * 1.45).astype(np.float32)
    return mask[:, :, None]


def _group_captions(all_words: List[WordTiming], chunk_size: int = 3) -> List[List[WordTiming]]:
    """Group spoken words into punchy 3-word caption phrases."""
    chunks: List[List[WordTiming]] = []
    for i in range(0, len(all_words), chunk_size):
        chunks.append(all_words[i : i + chunk_size])
    return chunks


def _draw_visual(
    draw: ImageDraw.ImageDraw,
    visual: str,
    cx: int,
    cy: int,
    t_scene: float,
    scene_dur: float,
    accent: Tuple[int, int, int],
    scene: dict,
    fonts: Dict[str, ImageFont.FreeTypeFont],
) -> None:
    """Draw animated vector-style centerpiece graphics for a scene."""
    enter = _ease_out_cubic(min(1.0, t_scene / 0.45))
    pulse = 0.5 + 0.5 * math.sin(t_scene * 4.2)

    # Outer soft halo ring (skip for wide card layouts like polls/meme toasts)
    if visual not in ("meme_pop", "interactive_poll"):
        ring_r = int((145 + 10 * pulse) * enter)
        if ring_r > 8:
            draw.ellipse(
                [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r],
                outline=(*accent, int(90 * enter)),
                width=4,
            )
            inner_r = int(118 * enter)
            draw.ellipse(
                [cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r],
                fill=(*accent, int(28 * enter)),
                outline=(*accent, int(170 * enter)),
                width=3,
            )

    if visual == "alert_plane":
        # Stylized jet icon + warning badge
        bob = int(math.sin(t_scene * 6.0) * 6)
        px, py = cx, cy + bob
        plane = [
            (px, py - 58),
            (px + 14, py - 18),
            (px + 68, py + 14),
            (px + 68, py + 28),
            (px + 14, py + 10),
            (px + 10, py + 42),
            (px + 28, py + 56),
            (px + 28, py + 66),
            (px, py + 54),
            (px - 28, py + 66),
            (px - 28, py + 56),
            (px - 10, py + 42),
            (px - 14, py + 10),
            (px - 68, py + 28),
            (px - 68, py + 14),
            (px - 14, py - 18),
        ]
        draw.polygon(plane, fill=(255, 255, 255, int(245 * enter)))
        # Red alert dot
        ax, ay = cx + 68, cy - 62
        ar = int(22 + 4 * pulse)
        draw.ellipse([ax - ar, ay - ar, ax + ar, ay + ar], fill=(*accent, 245))
        draw.text((ax, ay), "!", font=fonts["badge"], fill=(255, 255, 255, 255), anchor="mm")

    elif visual == "cloud_error":
        # Stylized cloud silhouette + red/amber exclamation triangle
        bob = int(math.sin(t_scene * 3.5) * 5)
        ox, oy = cx, cy + bob - 10
        draw.ellipse([ox - 78, oy - 22, ox - 8, oy + 48], fill=(235, 242, 255, 235))
        draw.ellipse([ox - 42, oy - 58, ox + 46, oy + 32], fill=(235, 242, 255, 235))
        draw.ellipse([ox + 12, oy - 24, ox + 82, oy + 48], fill=(235, 242, 255, 235))
        draw.rectangle([ox - 44, oy + 6, ox + 48, oy + 48], fill=(235, 242, 255, 235))
        # Warning triangle
        ty = oy + 26
        tri = [(ox, ty - 34), (ox + 34, ty + 24), (ox - 34, ty + 24)]
        draw.polygon(tri, fill=(*accent, 250))
        draw.text((ox, ty + 4), "!", font=fonts["badge"], fill=(15, 20, 32, 255), anchor="mm")

    elif visual == "counter":
        # Animated numeric counter + circular progress sweep
        target = int(scene.get("stat_target", 287))
        suffix = str(scene.get("stat_suffix", ""))
        label = str(scene.get("stat_label", ""))
        prog = _ease_out_cubic(min(1.0, t_scene / max(0.8, scene_dur * 0.55)))
        val = int(round(target * prog))
        # Arc sweep
        arc_r = 132
        draw.arc(
            [cx - arc_r, cy - arc_r, cx + arc_r, cy + arc_r],
            start=-90,
            end=-90 + int(360 * prog),
            fill=(*accent, 255),
            width=12,
        )
        draw.text((cx, cy), f"{val:,}{suffix}", font=fonts["stat"], fill=(255, 255, 255, 255), anchor="mm")
        if label:
            draw.text((cx, cy + 166), label, font=fonts["small_bold"], fill=(*accent, 255), anchor="mm")

    elif visual == "india_hubs":
        # Connected network hubs: DEL, BOM, BLR with animated signal pulses
        nodes = [
            ("DEL", cx, cy - 58),
            ("BOM", cx - 64, cy + 28),
            ("BLR", cx + 52, cy + 54),
        ]
        # Edges
        for i in range(len(nodes)):
            _, x1, y1 = nodes[i]
            _, x2, y2 = nodes[(i + 1) % len(nodes)]
            draw.line([(x1, y1), (x2, y2)], fill=(*accent, 180), width=4)
            # Moving packet dot along edge
            frac = (t_scene * 1.1 + i * 0.33) % 1.0
            px = int(x1 + (x2 - x1) * frac)
            py = int(y1 + (y2 - y1) * frac)
            draw.ellipse([px - 6, py - 6, px + 6, py + 6], fill=(255, 214, 10, 240))
        for code, nx, ny in nodes:
            draw.ellipse([nx - 30, ny - 30, nx + 30, ny + 30], fill=(16, 24, 44, 250), outline=(*accent, 255), width=4)
            draw.text((nx, ny), code, font=fonts["small_bold"], fill=(255, 255, 255, 255), anchor="mm")

    elif visual == "check_takeoff":
        # Animated green checkmark
        draw.ellipse([cx - 72, cy - 72, cx + 72, cy + 72], fill=(*accent, 230))
        check_prog = _ease_out_cubic(min(1.0, t_scene / 0.55))
        p1 = (cx - 34, cy + 2)
        p2 = (cx - 8, cy + 28)
        p3 = (cx + 38, cy - 26)
        if check_prog <= 0.45:
            f = check_prog / 0.45
            mid = (int(p1[0] + (p2[0] - p1[0]) * f), int(p1[1] + (p2[1] - p1[1]) * f))
            draw.line([p1, mid], fill=(10, 15, 28, 255), width=13)
        else:
            f = (check_prog - 0.45) / 0.55
            mid = (int(p2[0] + (p3[0] - p2[0]) * f), int(p2[1] + (p3[1] - p2[1]) * f))
            draw.line([p1, p2], fill=(10, 15, 28, 255), width=13)
            draw.line([p2, mid], fill=(10, 15, 28, 255), width=13)

    elif visual == "meme_pop":
        # Sequential pop-up comedy toast notifications
        items = scene.get("pop_lines", ["ERROR 404: FLIGHT NOT FOUND", "CLOUD STATUS: TAKING A NAP"])
        card_w = 740
        row_h = 78
        gap = 18
        start_y = cy - ((len(items) * row_h + max(0, len(items) - 1) * gap) // 2)
        for idx, text in enumerate(items[:3]):
            delay = idx * 0.45
            pop_p = _ease_out_cubic(max(0.0, min(1.0, (t_scene - delay) / 0.35)))
            if pop_p <= 0.02:
                continue
            y0 = start_y + idx * (row_h + gap) + int((1.0 - pop_p) * 28)
            x0 = cx - card_w // 2
            alpha = int(245 * pop_p)
            draw.rounded_rectangle(
                [x0, y0, x0 + card_w, y0 + row_h],
                radius=22,
                fill=(26, 36, 62, alpha),
                outline=(*accent, alpha),
                width=3,
            )
            # Status dot
            draw.ellipse([x0 + 24, y0 + row_h // 2 - 9, x0 + 42, y0 + row_h // 2 + 9], fill=(*accent, alpha))
            draw.text((x0 + 62, y0 + row_h // 2), text, font=fonts["poll"], fill=(255, 255, 255, alpha), anchor="lm")

    elif visual == "interactive_poll":
        # Animated interactive A / B / C poll options with filling vote bars
        options = scene.get(
            "poll_options",
            [
                {"key": "A", "label": "Trust the Cloud", "pct": 14},
                {"key": "B", "label": "Samosas + Train", "pct": 62},
                {"key": "C", "label": "Check Wi-Fi First", "pct": 24},
            ],
        )
        card_w = 760
        row_h = 74
        gap = 16
        start_y = cy - ((len(options) * row_h + max(0, len(options) - 1) * gap) // 2)
        for idx, opt in enumerate(options[:3]):
            delay = idx * 0.35
            pop_p = _ease_out_cubic(max(0.0, min(1.0, (t_scene - delay) / 0.35)))
            fill_p = _ease_out_cubic(max(0.0, min(1.0, (t_scene - delay - 0.25) / 0.75)))
            if pop_p <= 0.02:
                continue
            y0 = start_y + idx * (row_h + gap) + int((1.0 - pop_p) * 22)
            x0 = cx - card_w // 2
            draw.rounded_rectangle(
                [x0, y0, x0 + card_w, y0 + row_h],
                radius=20,
                fill=(22, 30, 52, 235),
                outline=(*accent, 180),
                width=2,
            )
            # Animated vote fill bar
            pct = int(opt.get("pct", 33))
            bar_w = int((card_w - 8) * (pct / 100.0) * fill_p)
            if bar_w > 18:
                draw.rounded_rectangle(
                    [x0 + 4, y0 + 4, x0 + 4 + bar_w, y0 + row_h - 4],
                    radius=16,
                    fill=(*accent, 85),
                )
            # Key badge (A / B / C)
            draw.rounded_rectangle([x0 + 14, y0 + 13, x0 + 62, y0 + row_h - 13], radius=12, fill=(*accent, 240))
            draw.text((x0 + 38, y0 + row_h // 2), str(opt["key"]), font=fonts["small_bold"], fill=(12, 16, 28, 255), anchor="mm")
            draw.text((x0 + 82, y0 + row_h // 2), str(opt["label"]), font=fonts["poll"], fill=(255, 255, 255, 255), anchor="lm")
            if fill_p > 0.05:
                draw.text((x0 + card_w - 24, y0 + row_h // 2), f"{int(pct * fill_p)}%", font=fonts["small_bold"], fill=(255, 214, 10, 255), anchor="rm")

    else:
        # question_cta / generic badge
        scale_r = int(70 + 6 * pulse)
        draw.ellipse([cx - scale_r, cy - scale_r, cx + scale_r, cy + scale_r], fill=(*accent, 235))
        draw.text((cx, cy - 4), "?", font=fonts["stat"], fill=(255, 255, 255, 255), anchor="mm")


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
    lines: List[str] = []
    for raw_line in text.split("\n"):
        words = raw_line.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            test = f"{cur} {w}"
            bbox = draw.textbbox((0, 0), test, font=font)
            if bbox[2] - bbox[0] <= max_width:
                cur = test
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def _draw_captions(
    draw: ImageDraw.ImageDraw,
    chunks: List[List[WordTiming]],
    t: float,
    font: ImageFont.FreeTypeFont,
) -> None:
    """Render synchronized 3-word captions with active-word gold highlighting."""
    active_chunk: List[WordTiming] | None = None
    for ch in chunks:
        if ch[0].start - 0.06 <= t <= ch[-1].end + 0.14:
            active_chunk = ch
            break
    if not active_chunk:
        return

    # Measure total width of the caption pill
    space_w = draw.textbbox((0, 0), " ", font=font)[2]
    word_widths = [draw.textbbox((0, 0), w.text, font=font)[2] for w in active_chunk]
    total_w = sum(word_widths) + space_w * max(0, len(active_chunk) - 1)

    pad_x = 34
    pad_y = 20
    cy = 1400
    box_w = total_w + pad_x * 2
    box_h = 84 + pad_y
    x0 = (WIDTH - box_w) // 2
    y0 = cy - box_h // 2

    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=26,
        fill=(10, 14, 26, 225),
        outline=(255, 255, 255, 45),
        width=2,
    )

    cur_x = x0 + pad_x
    for idx, w in enumerate(active_chunk):
        is_active = w.start - 0.03 <= t <= w.end + 0.05
        color = (255, 214, 10, 255) if is_active else (245, 248, 255, 255)
        draw.text((cur_x, cy), w.text, font=font, fill=color, anchor="lm")
        cur_x += word_widths[idx] + space_w


def render_video(
    story: dict,
    scene_audios: List[SceneAudio],
    total_duration: float,
    mixed_wav: Path,
    out_mp4: Path,
    voice_env: List[float] | None = None,
    preview_dir: Path | None = None,
    progress_cb: Callable[[int], None] | None = None,
) -> None:
    """Render all frames and pipe directly into FFmpeg to produce H.264 MP4."""
    fonts = {
        "header": _load_font("segoeuib.ttf", 28),
        "tag": _load_font("segoeuib.ttf", 30),
        "headline": _load_font("segoeuib.ttf", 68),
        "subtext": _load_font("segoeui.ttf", 36),
        "stat": _load_font("segoeuib.ttf", 90),
        "badge": _load_font("segoeuib.ttf", 34),
        "small_bold": _load_font("segoeuib.ttf", 24),
        "poll": _load_font("segoeuib.ttf", 29),
        "desk": _load_font("segoeuib.ttf", 32),
        "caption": _load_font("segoeuib.ttf", 48),
        "handle": _load_font("segoeuisl.ttf", 28),
    }

    base_bg = _build_base_background()
    radial_mask = _build_radial_mask()
    bg_cache: Dict[Tuple[int, int, int], Image.Image] = {}

    all_words: List[WordTiming] = []
    for sa in scene_audios:
        all_words.extend(sa.words)
    caption_chunks = _group_captions(all_words, chunk_size=3)

    scenes = story["scenes"]
    total_frames = int(math.ceil(total_duration * FPS))

    ffmpeg_exe = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        ffmpeg_exe,
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-s",
        f"{WIDTH}x{HEIGHT}",
        "-pix_fmt",
        "rgb24",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-i",
        str(mixed_wav),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-shortest",
        str(out_mp4),
    ]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    preview_targets = {int(total_frames * 0.08), int(total_frames * 0.45), int(total_frames * 0.88)}
    preview_idx = 1
    next_pct = 10

    date_label = story.get("date_label", "INDIA NEWS BRIEF")
    handle = story.get("handle", "@dailyindiabrief")
    presenter = story.get("presenter", "fox")
    desk_label = story.get("desk_label", "INDIA DESK")
    has_presenter = presenter != "none"

    for frame_idx in range(total_frames):
        t = frame_idx / FPS

        # Locate active scene
        sa = scene_audios[-1]
        for candidate in scene_audios:
            if candidate.start <= t < candidate.start + candidate.duration:
                sa = candidate
                break

        sc = scenes[sa.index]
        t_scene = max(0.0, t - sa.start)
        enter = _ease_out_cubic(min(1.0, t_scene / 0.38))
        accent = _hex_to_rgb(sc.get("accent", "#00D4FF"))

        # Use cached glowing background per accent color
        if accent not in bg_cache:
            glow = np.array(accent, dtype=np.float32)[None, None, :] * 0.24 * radial_mask
            bg_rgb = np.clip(base_bg + glow, 0, 255).astype(np.uint8)
            bg_cache[accent] = Image.fromarray(bg_rgb, mode="RGB").convert("RGBA")
        frame = bg_cache[accent].copy()
        overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # Top progress bar
        prog_ratio = min(1.0, t / max(0.1, total_duration))
        draw.rectangle([72, 74, WIDTH - 72, 84], fill=(255, 255, 255, 40))
        draw.rectangle([72, 74, 72 + int((WIDTH - 144) * prog_ratio), 84], fill=(*accent, 240))

        # Header pill
        draw.rounded_rectangle([72, 110, 560, 164], radius=27, fill=(255, 255, 255, 22), outline=(255, 255, 255, 45), width=2)
        draw.text((316, 137), date_label, font=fonts["header"], fill=(225, 232, 245, 240), anchor="mm")

        # Main glass card (animated vertical slide)
        slide_y = int((1.0 - enter) * 44)
        card_top = (195 if has_presenter else 225) + slide_y
        card_bot = (1015 if has_presenter else 1265) + slide_y
        draw.rounded_rectangle(
            [68, card_top, WIDTH - 68, card_bot],
            radius=42,
            fill=(17, 24, 42, 215),
            outline=(*accent, 140),
            width=3,
        )

        # Scene tag pill
        tag_text = sc.get("tag", "UPDATE")
        tag_bbox = draw.textbbox((0, 0), tag_text, font=fonts["tag"])
        tag_w = (tag_bbox[2] - tag_bbox[0]) + 56
        tx0 = (WIDTH - tag_w) // 2
        ty0 = card_top + (36 if has_presenter else 48)
        draw.rounded_rectangle([tx0, ty0, tx0 + tag_w, ty0 + 54], radius=27, fill=(*accent, 235))
        draw.text((WIDTH // 2, ty0 + 27), tag_text, font=fonts["tag"], fill=(12, 16, 28, 255), anchor="mm")

        # Center animated graphic
        _draw_visual(
            draw=draw,
            visual=sc.get("visual", "question_cta"),
            cx=WIDTH // 2,
            cy=card_top + (250 if has_presenter else 285),
            t_scene=t_scene,
            scene_dur=sa.duration,
            accent=accent,
            scene=sc,
            fonts=fonts,
        )

        # Headline
        headline_lines = _wrap_text(draw, sc["headline"], fonts["headline"], WIDTH - 200)
        hy = card_top + (505 if has_presenter else 575)
        for line in headline_lines:
            draw.text((WIDTH // 2, hy), line, font=fonts["headline"], fill=(255, 255, 255, int(255 * enter)), anchor="mm")
            hy += 82

        # Subtext
        sub_lines = _wrap_text(draw, sc.get("subtext", ""), fonts["subtext"], WIDTH - 220)
        sy = hy + 22
        for line in sub_lines:
            draw.text((WIDTH // 2, sy), line, font=fonts["subtext"], fill=(195, 208, 228, int(235 * enter)), anchor="mm")
            sy += 46

        # Animated cartoon presenter at news desk
        if has_presenter:
            mouth_open = voice_env[frame_idx] if (voice_env and frame_idx < len(voice_env)) else 0.0
            tag_upper = tag_text.upper()
            default_mood = "question" if "?" in tag_upper else ("alert" if "BREAKING" in tag_upper or "IMPACT" in tag_upper else "neutral")
            mood = sc.get("mood", default_mood)
            anchor_img = render_fox_anchor(
                t=t,
                mouth_open=mouth_open,
                accent=accent,
                mood=mood,
                desk_label=desk_label,
                size=(350, 284),
                font_small=fonts["desk"],
            )
            overlay.alpha_composite(anchor_img, dest=((WIDTH - 350) // 2, 1032))

        # Kinetic word-highlighted captions
        _draw_captions(draw, caption_chunks, t, fonts["caption"])

        # Footer handle safely above Instagram bottom overlay
        draw.text((WIDTH // 2, 1525), handle, font=fonts["handle"], fill=(170, 182, 205, 190), anchor="mm")

        composed = Image.alpha_composite(frame, overlay).convert("RGB")
        if preview_dir is not None and frame_idx in preview_targets:
            preview_dir.mkdir(parents=True, exist_ok=True)
            composed.save(preview_dir / f"preview_{preview_idx}.png")
            preview_idx += 1

        proc.stdin.write(composed.tobytes())
        if progress_cb is not None and total_frames > 0:
            pct = int(((frame_idx + 1) * 100) / total_frames)
            if pct >= next_pct:
                progress_cb(next_pct)
                next_pct += 10

    proc.stdin.close()
    stderr_bytes = proc.stderr.read() if proc.stderr else b""
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"FFmpeg exited with code {ret}: {stderr_bytes.decode(errors='ignore')}")
