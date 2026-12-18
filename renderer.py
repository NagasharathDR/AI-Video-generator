"""9:16 (1080x1920) Motion-Graphics Frame Renderer for Daily Reels."""

from __future__ import annotations

import math
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, List, Tuple

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ass_captions import build_ass_file
from audio_engine import SceneAudio, WordTiming, normalize_language
from character import render_fox_anchor
from media_fetcher import resolve_scene_image, resolve_unique_scene_image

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

    elif visual == "cricket_ipl":
        # Animated cricket bat swing + spinning red leather ball + gold rupee coins
        swing = math.sin(t_scene * 5.0) * 10
        # Bat handle & blade
        bx, by = cx - 32, cy + 10 + int(swing * 0.4)
        draw.line([(bx - 40, by - 58), (bx - 12, by - 20)], fill=(210, 180, 140, 255), width=12)
        blade = [(bx - 22, by - 24), (bx + 2, by - 36), (bx + 36, by + 48), (bx + 6, by + 62)]
        draw.polygon(blade, fill=(242, 204, 143, 255), outline=(180, 130, 70, 255))
        # Spinning cricket ball
        ball_x = cx + 48 + int(math.cos(t_scene * 4.5) * 16)
        ball_y = cy - 26 + int(math.sin(t_scene * 4.5) * 14)
        draw.ellipse([ball_x - 32, ball_y - 32, ball_x + 32, ball_y + 32], fill=(215, 38, 56, 255), outline=(255, 255, 255, 190), width=3)
        draw.arc([ball_x - 22, ball_y - 22, ball_x + 22, ball_y + 22], start=25, end=155, fill=(255, 240, 220, 230), width=4)
        # Floating gold coin accents
        for ci, (dx, dy) in enumerate([(-74, 34), (82, -62), (78, 46)]):
            cy_off = int(math.sin(t_scene * 3.8 + ci * 1.4) * 8)
            draw.ellipse([cx + dx - 18, cy + dy + cy_off - 18, cx + dx + 18, cy + dy + cy_off + 18], fill=(255, 214, 10, 240), outline=(255, 255, 255, 180), width=2)
            draw.text((cx + dx, cy + dy + cy_off), "Rs", font=fonts["small_bold"], fill=(20, 24, 36, 255), anchor="mm")

    elif visual == "geo_globe":
        # Animated rotating wireframe globe + pulsing signal arc
        gr = 86
        draw.ellipse([cx - gr, cy - gr, cx + gr, cy + gr], fill=(16, 36, 68, 220), outline=(*accent, 235), width=4)
        # Latitude lines
        for lat in (-42, 0, 42):
            half_w = int(math.sqrt(max(0, gr * gr - lat * lat)))
            draw.line([(cx - half_w, cy + lat), (cx + half_w, cy + lat)], fill=(*accent, 110), width=2)
        # Animated rotating meridian
        merid_w = max(8, int(abs(math.cos(t_scene * 1.6)) * gr))
        draw.ellipse([cx - merid_w, cy - gr, cx + merid_w, cy + gr], outline=(*accent, 150), width=3)
        # Sweeping geopolitical route arc + moving gold packet
        p_a = (cx - 46, cy + 16)
        p_b = (cx + 48, cy - 26)
        draw.arc([p_a[0], p_b[1] - 28, p_b[0], p_a[1] + 18], start=195, end=345, fill=(255, 214, 10, 210), width=4)
        frac = (t_scene * 0.9) % 1.0
        px = int(p_a[0] + (p_b[0] - p_a[0]) * frac)
        py = int(p_a[1] + (p_b[1] - p_a[1]) * frac - math.sin(math.pi * frac) * 28)
        draw.ellipse([px - 7, py - 7, px + 7, py + 7], fill=(255, 255, 255, 255))
        for px0, py0 in (p_a, p_b):
            draw.ellipse([px0 - 9, py0 - 9, px0 + 9, py0 + 9], fill=(*accent, 255), outline=(255, 255, 255, 230), width=2)

    elif visual == "economy_chart":
        # Animated rising/pulsing 5-bar chart + glowing trend line
        heights = [46, 74, 58, 98, 128]
        bar_w = 24
        gap = 14
        base_y = cy + 68
        start_x = cx - ((len(heights) * bar_w + (len(heights) - 1) * gap) // 2)
        grow = _ease_out_cubic(min(1.0, t_scene / 0.7))
        pts = []
        for bi, h in enumerate(heights):
            bh = int((h + math.sin(t_scene * 4.0 + bi) * 5) * grow)
            bx0 = start_x + bi * (bar_w + gap)
            draw.rounded_rectangle([bx0, base_y - bh, bx0 + bar_w, base_y], radius=6, fill=(*accent, 215))
            pts.append((bx0 + bar_w // 2, base_y - bh - 12))
        if len(pts) >= 2:
            draw.line(pts, fill=(255, 214, 10, 245), width=5)
            lx, ly = pts[-1]
            draw.polygon([(lx + 10, ly - 10), (lx - 8, ly - 8), (lx + 6, ly + 8)], fill=(255, 214, 10, 255))

    else:
        # question_cta / generic badge
        scale_r = int(70 + 6 * pulse)
        draw.ellipse([cx - scale_r, cy - scale_r, cx + scale_r, cy + scale_r], fill=(*accent, 235))
        draw.text((cx, cy - 4), "?", font=fonts["stat"], fill=(255, 255, 255, 255), anchor="mm")


def _prepare_ken_burns_source(img_path: Path, box_w: int = 800, box_h: int = 380) -> Image.Image:
    """Center-crop and resize a scene image with 10% margin for smooth Ken Burns zoom."""
    with Image.open(img_path) as im:
        src = im.convert("RGBA")
    sw, sh = src.size
    target_ratio = box_w / float(box_h)
    src_ratio = sw / float(sh)
    if src_ratio > target_ratio:
        new_w = int(sh * target_ratio)
        left = (sw - new_w) // 2
        src = src.crop((left, 0, left + new_w, sh))
    else:
        new_h = int(sw / target_ratio)
        top = (sh - new_h) // 2
        src = src.crop((0, top, sw, top + new_h))
    return src.resize((box_w, box_h), Image.Resampling.LANCZOS)


def _make_rounded_mask(w: int, h: int, radius: int = 28) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, w, h], radius=radius, fill=255)
    return mask


def _draw_ken_burns_photo(
    overlay: Image.Image,
    draw: ImageDraw.ImageDraw,
    src_img: Image.Image,
    mask: Image.Image,
    cx: int,
    top_y: int,
    t_scene: float,
    scene_dur: float,
    accent: Tuple[int, int, int],
    credit: str = "",
    font_small: ImageFont.FreeTypeFont | None = None,
) -> None:
    """Render an animated Ken Burns zoom/pan rounded photo frame inside the scene card."""
    card_w, card_h = mask.size
    sw, sh = src_img.size
    prog = min(1.0, max(0.0, t_scene / max(1.0, scene_dur)))
    zoom = 1.0 + 0.11 * prog
    cw = int(sw / zoom)
    ch = int(sh / zoom)
    pan_x = int((sw - cw) * (0.42 + 0.16 * prog))
    pan_y = int((sh - ch) * (0.52 - 0.08 * prog))
    cropped = src_img.crop((pan_x, pan_y, pan_x + cw, pan_y + ch)).resize((card_w, card_h), Image.Resampling.BILINEAR)

    x0 = cx - card_w // 2
    overlay.paste(cropped, (x0, top_y), mask)
    draw.rounded_rectangle([x0, top_y, x0 + card_w, top_y + card_h], radius=28, outline=(*accent, 210), width=4)
    if credit and font_small is not None:
        draw.rounded_rectangle([x0 + card_w - 176, top_y + card_h - 38, x0 + card_w - 12, top_y + card_h - 10], radius=10, fill=(10, 14, 26, 200))
        draw.text((x0 + card_w - 94, top_y + card_h - 24), credit, font=font_small, fill=(215, 225, 240, 225), anchor="mm")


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

    ass_rel = Path("_work") / "captions.ass"
    ass_path = out_mp4.parent / ass_rel
    lang = normalize_language(story.get("language", "en"))
    use_ass_headlines = lang != "en"
    build_ass_file(story, scene_audios, ass_path, use_ass_headlines=use_ass_headlines)

    ffmpeg_exe = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    ass_filter = f"ass={ass_rel.as_posix()}"

    tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.tmp{out_mp4.suffix}")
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
        "-vf",
        ass_filter,
        "-c:v",
        "libx264",
        "-profile:v",
        "main",
        "-level",
        "4.0",
        "-preset",
        "veryfast",
        "-threads",
        "0",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ac",
        "2",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-shortest",
        str(tmp_mp4),
    ]

    preview_targets = {int(total_frames * 0.08), int(total_frames * 0.45), int(total_frames * 0.88)}
    preview_idx = 1
    next_pct = 5

    date_label = story.get("date_label", "INDIA NEWS BRIEF")
    handle = story.get("handle", "@dailyindiabrief")
    presenter = story.get("presenter", "fox")
    desk_label = story.get("desk_label", "INDIA DESK")
    has_presenter = presenter != "none"
    voice_mode = story.get("voice_mode", "dual_host")
    ticker_text = story.get("ticker") or "  •  ".join(
        sc.get("headline", "").replace("\n", " ") for sc in scenes if sc.get("headline")
    )
    # Precompute drifting studio particle seeds
    rng_p = np.random.default_rng(7)
    particles = [
        (float(rng_p.uniform(60, WIDTH - 60)), float(rng_p.uniform(0, HEIGHT)), float(rng_p.uniform(45, 110)), int(rng_p.uniform(4, 11)))
        for _ in range(16)
    ]

    # Preload photos / AI visuals / bundled studio props concurrently BEFORE spawning FFmpeg, then deduplicate
    scene_media: Dict[int, Tuple[Image.Image, str]] = {}
    photo_mask = _make_rounded_mask(720, 336, radius=28)
    work_dir = out_mp4.parent / "_work"

    # When resolve_scene_image is patched in tests, honor it directly; otherwise deduplicate via resolve_unique_scene_image
    used_paths: set[str] = set()
    preloaded_raw: List[Optional[Tuple[Path, str]]] = [None] * len(scenes)

    def _prefetch_one(item: Tuple[int, dict]) -> Tuple[int, Optional[Path], str]:
        s_idx, sc = item
        img_path, credit = resolve_scene_image(sc, work_dir)
        return s_idx, img_path, credit

    with ThreadPoolExecutor(max_workers=3) as pool:
        for s_idx, img_path, credit in pool.map(_prefetch_one, enumerate(scenes)):
            if img_path is not None:
                preloaded_raw[s_idx] = (img_path, credit)

    for s_idx, sc in enumerate(scenes):
        pref = preloaded_raw[s_idx]
        if pref is None:
            continue
        img_path, credit = pref
        resolved_key = str(img_path.resolve())
        if resolved_key in used_paths:
            alt_path, alt_credit = resolve_unique_scene_image(sc, work_dir, used_paths)
            if alt_path is None:
                continue
            img_path, credit = alt_path, alt_credit
        else:
            used_paths.add(resolved_key)
        try:
            scene_media[s_idx] = (_prepare_ken_burns_source(img_path, 800, 380), credit)
        except Exception:
            pass

    ffmpeg_log = out_mp4.parent / "_work" / "ffmpeg.log"
    ffmpeg_log.parent.mkdir(parents=True, exist_ok=True)
    log_fh = ffmpeg_log.open("wb")
    proc = subprocess.Popen(cmd, cwd=str(out_mp4.parent), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_fh)
    assert proc.stdin is not None

    if progress_cb is not None:
        progress_cb(0)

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

        # Use cached glowing RGB background per accent color
        if accent not in bg_cache:
            glow = np.array(accent, dtype=np.float32)[None, None, :] * 0.28 * radial_mask
            bg_rgb = np.clip(base_bg + glow, 0, 255).astype(np.uint8)
            bg_cache[accent] = Image.fromarray(bg_rgb, mode="RGB")
        frame = bg_cache[accent].copy()
        overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # Sweeping broadcast spotlight beams & drifting ambient particles
        beam_shift = int(math.sin(t * 0.85) * 140)
        draw.polygon([(220 + beam_shift, 0), (460 + beam_shift, 0), (880, 1280), (540, 1280)], fill=(*accent, 14))
        for px_0, py_0, speed, pr in particles:
            py_cur = int((py_0 - t * speed) % HEIGHT)
            px_cur = int(px_0 + math.sin(t * 1.4 + py_0 * 0.01) * 14)
            draw.ellipse([px_cur - pr, py_cur - pr, px_cur + pr, py_cur + pr], fill=(*accent, 52))

        # Top progress bar
        prog_ratio = min(1.0, t / max(0.1, total_duration))
        draw.rectangle([72, 74, WIDTH - 72, 84], fill=(255, 255, 255, 40))
        draw.rectangle([72, 74, 72 + int((WIDTH - 144) * prog_ratio), 84], fill=(*accent, 240))

        # Header pill + Compact Story Stepper (supports up to 10 scenes cleanly)
        draw.rounded_rectangle([72, 110, 540, 164], radius=27, fill=(14, 20, 38, 220), outline=(*accent, 120), width=2)
        draw.ellipse([96, 127, 116, 147], fill=(239, 68, 68, 240))
        if not use_ass_headlines:
            draw.text((326, 137), date_label, font=fonts["header"], fill=(235, 242, 255, 245), anchor="mm")
        else:
            draw.text((326, 137), f"{lang.upper()} BRIEF", font=fonts["header"], fill=(235, 242, 255, 245), anchor="mm")

        # Story stepper dots on top right
        n_scenes = len(scenes)
        if 2 <= n_scenes <= 10:
            pill_d = 32 if n_scenes > 6 else 40
            step_gap = 38 if n_scenes > 6 else 48
            step_x = WIDTH - 72 - (n_scenes * step_gap)
            for s_i in range(n_scenes):
                sx0 = step_x + s_i * step_gap
                sy0 = 137 - pill_d // 2
                is_cur = s_i == sa.index
                fill_c = (*accent, 245) if is_cur else (255, 255, 255, 36)
                txt_c = (12, 16, 28, 255) if is_cur else (210, 220, 240, 200)
                draw.ellipse([sx0, sy0, sx0 + pill_d, sy0 + pill_d], fill=fill_c)
                draw.text((sx0 + pill_d // 2, 137), str(s_i + 1), font=fonts["small_bold"], fill=txt_c, anchor="mm")

        # Main glass card (animated vertical slide)
        slide_y = int((1.0 - enter) * 44)
        card_top = (195 if has_presenter else 225) + slide_y
        card_bot = (1015 if has_presenter else 1265) + slide_y
        draw.rounded_rectangle(
            [68, card_top, WIDTH - 68, card_bot],
            radius=42,
            fill=(15, 22, 40, 222),
            outline=(*accent, 175),
            width=4,
        )

        # Scene tag pill
        tag_text = sc.get("tag", "UPDATE")
        tag_w = 340 if use_ass_headlines else ((draw.textbbox((0, 0), tag_text, font=fonts["tag"])[2] - draw.textbbox((0, 0), tag_text, font=fonts["tag"])[0]) + 56)
        tx0 = (WIDTH - tag_w) // 2
        ty0 = card_top + (36 if has_presenter else 48)
        draw.rounded_rectangle([tx0, ty0, tx0 + tag_w, ty0 + 54], radius=27, fill=(*accent, 235))
        if not use_ass_headlines:
            draw.text((WIDTH // 2, ty0 + 27), tag_text, font=fonts["tag"], fill=(12, 16, 28, 255), anchor="mm")

        # Center visual: Ken Burns real photo / studio prop when available, else vector graphic
        if sa.index in scene_media:
            src_img, credit = scene_media[sa.index]
            _draw_ken_burns_photo(
                overlay=overlay,
                draw=draw,
                src_img=src_img,
                mask=photo_mask,
                cx=WIDTH // 2,
                top_y=card_top + (108 if has_presenter else 128),
                t_scene=t_scene,
                scene_dur=sa.duration,
                accent=accent,
                credit=credit,
                font_small=fonts["small_bold"],
            )
        else:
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

        # Headline & Subtext (rendered in Pillow for English; rendered via libass for Indic shaping)
        if not use_ass_headlines:
            headline_lines = _wrap_text(draw, sc["headline"], fonts["headline"], WIDTH - 200)
            hy = card_top + (505 if has_presenter else 575)
            for line in headline_lines:
                draw.text((WIDTH // 2, hy), line, font=fonts["headline"], fill=(255, 255, 255, int(255 * enter)), anchor="mm")
                hy += 82

            sub_lines = _wrap_text(draw, sc.get("subtext", ""), fonts["subtext"], WIDTH - 220)
            sy = hy + 22
            for line in sub_lines:
                draw.text((WIDTH // 2, sy), line, font=fonts["subtext"], fill=(195, 208, 228, int(235 * enter)), anchor="mm")
                sy += 46

        # Animated cartoon presenter at news desk + flanking studio waveform bars
        mouth_open = voice_env[frame_idx] if (voice_env and frame_idx < len(voice_env)) else 0.0
        if has_presenter:
            tag_upper = tag_text.upper()
            default_mood = "question" if "?" in tag_upper else ("alert" if "BREAKING" in tag_upper or "IMPACT" in tag_upper else "neutral")
            mood = sc.get("mood", default_mood)
            host_var = int(sc.get("host", sa.index % 2)) if voice_mode == "dual_host" else 0
            anchor_img = render_fox_anchor(
                t=t,
                mouth_open=mouth_open,
                accent=accent,
                mood=mood,
                desk_label=desk_label,
                host_variant=host_var,
                size=(350, 284),
                font_small=fonts["desk"],
            )
            overlay.alpha_composite(anchor_img, dest=((WIDTH - 350) // 2, 1032))

            # Broadcast audio waveform bars left & right of studio anchor
            for side_x in (140, 770):
                for bi in range(6):
                    bar_h = int(16 + (0.2 + mouth_open * 0.9) * 58 * abs(math.sin(t * 10.0 + bi * 0.9)))
                    bx = side_x + bi * 26
                    draw.rounded_rectangle(
                        [bx, 1210 - bar_h, bx + 14, 1210 + bar_h // 3],
                        radius=7,
                        fill=(*accent, 175),
                    )

        # Scrolling breaking-news bottom ticker (English) + handle
        if not use_ass_headlines and ticker_text:
            draw.rounded_rectangle([72, 1506, WIDTH - 72, 1554], radius=14, fill=(14, 20, 38, 215), outline=(*accent, 110), width=2)
            draw.rounded_rectangle([72, 1506, 228, 1554], radius=14, fill=(220, 38, 38, 240))
            draw.text((150, 1530), "TOP NEWS", font=fonts["small_bold"], fill=(255, 255, 255, 255), anchor="mm")
            scroll_msg = f"{ticker_text}   •   {handle}   •   {ticker_text}"
            tw = draw.textbbox((0, 0), scroll_msg, font=fonts["small_bold"])[2]
            offset_x = int((t * 145) % max(400, tw // 2))
            # Draw clipped ticker region
            ticker_crop = Image.new("RGBA", (WIDTH - 328, 48), (0, 0, 0, 0))
            td = ImageDraw.Draw(ticker_crop)
            td.text((20 - offset_x, 24), scroll_msg, font=fonts["small_bold"], fill=(230, 238, 255, 235), anchor="lm")
            overlay.alpha_composite(ticker_crop, dest=(244, 1506))
        else:
            draw.text((WIDTH // 2, 1525), handle, font=fonts["handle"], fill=(170, 182, 205, 190), anchor="mm")

        frame.paste(overlay, (0, 0), overlay)
        composed = frame
        if preview_dir is not None and frame_idx in preview_targets:
            preview_dir.mkdir(parents=True, exist_ok=True)
            composed.save(preview_dir / f"preview_{preview_idx}.png")
            preview_idx += 1

        proc.stdin.write(composed.tobytes())
        if progress_cb is not None and total_frames > 0:
            pct = int(((frame_idx + 1) * 100) / total_frames)
            if pct >= next_pct:
                progress_cb(next_pct)
                next_pct += 5

    proc.stdin.close()
    ret = proc.wait()
    log_fh.close()
    if ret != 0:
        if tmp_mp4.exists():
            tmp_mp4.unlink(missing_ok=True)
        err_tail = ffmpeg_log.read_text(encoding="utf-8", errors="ignore")[-1200:]
        raise RuntimeError(f"FFmpeg exited with code {ret}: {err_tail}")
    tmp_mp4.replace(out_mp4)
