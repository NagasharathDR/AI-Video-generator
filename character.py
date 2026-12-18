"""2x-supersampled audio-reactive animated cartoon animal news anchor."""

from __future__ import annotations

import math
from typing import Tuple

from PIL import Image, ImageDraw, ImageFont


def render_fox_anchor(
    t: float,
    mouth_open: float,
    accent: Tuple[int, int, int],
    mood: str = "neutral",
    desk_label: str = "INDIA DESK",
    host_variant: int = 0,
    size: Tuple[int, int] = (320, 260),
    font_small: ImageFont.FreeTypeFont | None = None,
) -> Image.Image:
    """Render an expressive, lip-syncing cartoon fox news anchor at 2x supersampling."""
    w2, h2 = size[0] * 2, size[1] * 2
    canvas = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)

    cx = w2 // 2
    # Subtle natural breathing + speech-driven head bob
    talk_energy = min(1.0, mouth_open * 1.4)
    bob_y = int(math.sin(t * 3.0) * 4 - talk_energy * abs(math.sin(t * 11.0)) * 8)
    head_shift_x = int(math.sin(t * 2.2) * 4 * (0.3 + 0.7 * talk_energy))

    # Colors (Host 0 = Classic Orange Fox, Host 1 = Co-Host Golden Fox with glasses)
    if host_variant % 2 == 1:
        fur_orange = (245, 166, 66, 255)
        fur_dark = (206, 124, 34, 255)
        suit_navy = (48, 32, 74, 255)
        suit_edge = (96, 68, 138, 255)
    else:
        fur_orange = (255, 122, 47, 255)
        fur_dark = (224, 92, 24, 255)
        suit_navy = (28, 38, 62, 255)
        suit_edge = (54, 70, 108, 255)
    cream = (255, 243, 226, 255)
    dark_ink = (22, 26, 38, 255)

    # Subtle studio glow behind anchor
    d.ellipse([cx - 190, 45, cx + 190, 405], fill=(*accent, 34))

    # --- Suit / Shoulders ---
    body_y = 310 + int(bob_y * 0.4)
    d.rounded_rectangle([cx - 135, body_y, cx + 135, body_y + 150], radius=68, fill=suit_navy, outline=suit_edge, width=4)
    # Shirt V-collar & tie
    d.polygon([(cx - 42, body_y), (cx + 42, body_y), (cx, body_y + 88)], fill=(248, 250, 255, 255))
    d.polygon([(cx - 14, body_y + 8), (cx + 14, body_y + 8), (cx + 18, body_y + 72), (cx, body_y + 92), (cx - 18, body_y + 72)], fill=(*accent, 255))

    # --- Head ---
    hx = cx + head_shift_x
    hy = 195 + bob_y

    # Ears (twitch slightly on high energy)
    ear_twitch = int(talk_energy * math.sin(t * 14.0) * 6)
    left_ear = [(hx - 115, hy - 35), (hx - 142, hy - 148 + ear_twitch), (hx - 35, hy - 95)]
    right_ear = [(hx + 115, hy - 35), (hx + 142, hy - 148 - ear_twitch), (hx + 35, hy - 95)]
    d.polygon(left_ear, fill=fur_dark)
    d.polygon(right_ear, fill=fur_dark)
    # Cream inner ears
    d.polygon([(hx - 102, hy - 48), (hx - 124, hy - 122 + ear_twitch), (hx - 52, hy - 86)], fill=cream)
    d.polygon([(hx + 102, hy - 48), (hx + 124, hy - 122 - ear_twitch), (hx + 52, hy - 86)], fill=cream)

    # Head shape (rounded fox face)
    d.ellipse([hx - 132, hy - 112, hx + 132, hy + 108], fill=fur_orange)
    # Cheek fur tufts
    d.polygon([(hx - 130, hy + 6), (hx - 154, hy + 28), (hx - 112, hy + 56)], fill=fur_orange)
    d.polygon([(hx + 130, hy + 6), (hx + 154, hy + 28), (hx + 112, hy + 56)], fill=fur_orange)

    # Cream lower muzzle & cheeks
    d.ellipse([hx - 118, hy - 8, hx + 118, hy + 106], fill=cream)
    # Forehead bridge keeping orange triangle between eyes
    d.polygon([(hx - 48, hy - 22), (hx + 48, hy - 22), (hx, hy + 26)], fill=fur_orange)

    # --- Eyes + Natural Blink + Comedy Expressions ---
    blink_cycle = t % 3.4
    is_blinking = 3.24 <= blink_cycle <= 3.38
    eye_y = hy - 26
    for side in (-1, 1):
        ex = hx + side * 52
        if mood == "laugh":
            # Happy laughing squint eyes (^ ^)
            d.arc([ex - 22, eye_y - 16, ex + 22, eye_y + 18], start=190, end=350, fill=dark_ink, width=8)
        elif is_blinking:
            d.arc([ex - 20, eye_y - 8, ex + 20, eye_y + 12], start=10, end=170, fill=dark_ink, width=7)
        else:
            eye_r = 26 if mood == "shock" else 22
            d.ellipse([ex - eye_r, eye_y - eye_r - 2, ex + eye_r, eye_y + eye_r + 2], fill=(255, 255, 255, 255) if mood == "shock" else dark_ink)
            if mood == "shock":
                d.ellipse([ex - 11, eye_y - 12, ex + 11, eye_y + 12], fill=dark_ink)
                d.ellipse([ex - 6, eye_y - 8, ex + 1, eye_y - 1], fill=(255, 255, 255, 255))
            else:
                # Glossy catchlights
                d.ellipse([ex - 11, eye_y - 15, ex + 1, eye_y - 3], fill=(255, 255, 255, 255))
                d.ellipse([ex + 4, eye_y + 4, ex + 11, eye_y + 11], fill=(255, 255, 255, 220))

        # Expressive Eyebrows
        brow_y = eye_y - (42 if mood == "shock" else 36) - int(talk_energy * 5)
        if mood == "alert":
            tilt = -8 * side
            d.line([(ex - 22, brow_y - tilt), (ex + 22, brow_y + tilt)], fill=dark_ink, width=8)
        elif mood in ("question", "smirk"):
            lift = 10 if side == 1 else -4
            d.line([(ex - 22, brow_y - lift), (ex + 22, brow_y - lift - 5 * side)], fill=dark_ink, width=8)
        elif mood == "shock":
            d.arc([ex - 24, brow_y - 14, ex + 24, brow_y + 10], start=190, end=350, fill=dark_ink, width=8)
        else:
            d.arc([ex - 24, brow_y - 8, ex + 24, brow_y + 14], start=195, end=345, fill=dark_ink, width=7)

    # Stylish round studio glasses for Co-Host B
    if host_variant % 2 == 1:
        for side in (-1, 1):
            gx = hx + side * 52
            d.ellipse([gx - 34, eye_y - 34, gx + 34, eye_y + 34], outline=(235, 240, 255, 235), width=6)
        d.line([(hx - 18, eye_y - 4), (hx + 18, eye_y - 4)], fill=(235, 240, 255, 235), width=6)

    # Comedy sweat drop on shock
    if mood == "shock":
        sx, sy = hx + 96, hy - 58 + int((t * 18) % 10)
        d.polygon([(sx, sy - 16), (sx + 12, sy + 6), (sx - 12, sy + 6)], fill=(100, 210, 255, 235))
        d.ellipse([sx - 12, sy - 2, sx + 12, sy + 18], fill=(100, 210, 255, 235))

    # --- Tiny News Headset Mic ---
    d.arc([hx - 138, hy - 102, hx + 138, hy + 60], start=178, end=238, fill=(45, 55, 80, 255), width=9)
    d.ellipse([hx - 146, hy - 24, hx - 122, hy + 14], fill=(60, 72, 102, 255), outline=(*accent, 255), width=4)
    d.line([(hx - 130, hy + 8), (hx - 54, hy + 56)], fill=(65, 76, 104, 255), width=6)
    d.ellipse([hx - 62, hy + 48, hx - 44, hy + 66], fill=(35, 42, 60, 255), outline=(*accent, 255), width=3)

    # --- Nose ---
    ny = hy + 20
    d.polygon([(hx - 18, ny - 8), (hx + 18, ny - 8), (hx, ny + 14)], fill=dark_ink)
    d.ellipse([hx - 7, ny - 5, hx + 1, ny + 1], fill=(110, 120, 145, 180))

    # --- Audio-Reactive Lip-Sync Mouth ---
    my = hy + 54
    if mouth_open < 0.08:
        # Closed friendly news anchor smile
        d.arc([hx - 24, my - 10, hx + 24, my + 14], start=15, end=165, fill=dark_ink, width=6)
    else:
        open_h = int(10 + mouth_open * 34)
        open_w = int(20 + mouth_open * 16)
        # Mouth cavity
        d.ellipse([hx - open_w, my - 6, hx + open_w, my + open_h], fill=(48, 16, 24, 255), outline=dark_ink, width=5)
        # Tongue inside open mouth
        if open_h > 16:
            d.ellipse([hx - open_w + 8, my + open_h // 2 - 2, hx + open_w - 8, my + open_h - 3], fill=(255, 107, 129, 255))
        # Crisp subtle upper lip/tooth highlight
        d.line([(hx - open_w + 8, my - 1), (hx + open_w - 8, my - 1)], fill=(255, 255, 255, 230), width=4)

    # --- Gesturing Paw (subtle bounce while speaking) ---
    paw_y = 390 - int(talk_energy * abs(math.sin(t * 7.5)) * 26)
    paw_x = cx + 106 + int(math.sin(t * 4.5) * 8 * talk_energy)
    d.ellipse([paw_x - 28, paw_y - 24, paw_x + 28, paw_y + 24], fill=fur_orange, outline=fur_dark, width=3)

    # --- Mini Studio News Desk ---
    desk_y = h2 - 96
    d.rounded_rectangle([24, desk_y, w2 - 24, h2 - 8], radius=24, fill=(18, 25, 44, 248), outline=(*accent, 200), width=4)
    d.rectangle([38, desk_y + 4, w2 - 38, desk_y + 12], fill=(*accent, 240))

    # LIVE indicator badge on desk
    live_pulse = 180 + int(75 * (0.5 + 0.5 * math.sin(t * 6.0)))
    d.rounded_rectangle([54, desk_y + 26, 174, desk_y + 68], radius=14, fill=(220, 38, 38, live_pulse))
    d.ellipse([68, desk_y + 40, 82, desk_y + 54], fill=(255, 255, 255, 255))
    if font_small is not None:
        d.text((126, desk_y + 47), "LIVE", font=font_small, fill=(255, 255, 255, 255), anchor="mm")
        d.text((cx + 42, desk_y + 47), desk_label, font=font_small, fill=(220, 230, 248, 240), anchor="mm")

    return canvas.resize(size, resample=Image.Resampling.BILINEAR)
