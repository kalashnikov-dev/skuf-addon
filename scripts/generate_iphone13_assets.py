"""Generate procedural iPhone 13 Midnight assets for SkufAddon:
- Smooth rounded 3D Wavefront OBJ + MTL mesh (native Forge ``forge:obj``) for Variants B & C
- Classic blocky 16x16 voxel JSON for Variant A
- Clean Midnight back glass (no bottom line) matching reference photo
- 6 switchable screen crack styles (--crack none|hairline|diagonal|spider|bottom|shattered)
- 4 ItemProperties states (idle / ringing / in_call / recording) + .mcmeta 2D sprites
- Side-by-side review sheets (variants + cracks)
- Optional 5 synthesized Ogg Vorbis phone sound effects (--sounds)

Usage:
    python scripts/generate_iphone13_assets.py --variant b --crack hairline --render-review --sounds
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSETS_ROOT = REPO_ROOT / "src" / "main" / "resources" / "assets" / "skufaddon"
TEX_DIR = ASSETS_ROOT / "textures" / "item" / "phone"
MODEL_DIR = ASSETS_ROOT / "models" / "item"
SOUND_DIR = ASSETS_ROOT / "sounds" / "phone"

ARTIFACT_DIR = Path(
    r"E:\Users\fast1\.gemini\antigravity-cli\brain"
    r"\e52e62b0-475a-47a8-88d1-c338eaf09d98"
)
DEFAULT_REVIEW_OUT = ARTIFACT_DIR / "iphone13_variants_review.png"
DEFAULT_CRACKS_OUT = ARTIFACT_DIR / "iphone13_cracks_review.png"

CRACK_STYLES = ("none", "hairline", "diagonal", "spider", "bottom", "shattered")

VARIANT_META = {
    "a": {
        "title": "Variant A - Vanilla Voxel (16x16)",
        "subtitle": "Classic blocky MC JSON, Midnight body, clean back glass",
        "size": 16,
        "default_crack": "none",
        "emblem": "subtle",
        "camera_depth": 0.35,
        "neon": False,
        "body_thickness": 0.9,
        "use_obj": False,
        "corner_ratio": 0.14,
        "lens_scale": 1.0,
    },
    "b": {
        "title": "Variant B - Rounded Midnight OBJ (32x32)",
        "subtitle": "Smooth rounded OBJ + round lenses, clean back, hairline",
        "size": 32,
        "default_crack": "hairline",
        "emblem": "subtle",
        "camera_depth": 0.015,
        "neon": False,
        "body_thickness": 0.052,
        "use_obj": True,
        "corner_ratio": 0.18,
        "lens_scale": 1.0,
    },
    "c": {
        "title": "Variant C - Bold Rounded OBJ (32x32 Neon)",
        "subtitle": "Thicker rounded OBJ + bold lenses, bright screen, spider",
        "size": 32,
        "default_crack": "spider",
        "emblem": "cheeky",
        "camera_depth": 0.022,
        "neon": True,
        "body_thickness": 0.068,
        "use_obj": True,
        "corner_ratio": 0.20,
        "lens_scale": 1.12,
    },
}


def _lerp_color(
    c1: tuple[int, int, int], c2: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _draw_wallpaper_pixel(
    u: float, v: float, *, neon: bool = False
) -> tuple[int, int, int]:
    """Iconic iPhone 13 Midnight sweeping petal/swirl wallpaper in UV [0..1]."""
    if neon:
        c_teal = (8, 154, 168)
        c_deep = (6, 12, 28)
        c_pink = (255, 86, 174)
        c_mag = (182, 42, 168)
        c_plum = (58, 16, 86)
    else:
        c_teal = (12, 96, 112)
        c_deep = (6, 14, 24)
        c_pink = (228, 86, 134)
        c_mag = (146, 38, 130)
        c_plum = (40, 18, 66)

    bg_t = max(0.0, min(1.0, 0.25 + 0.65 * (u - 0.35) + 0.45 * (0.45 - v)))
    bg = _lerp_color(c_deep, c_teal, bg_t * 0.85)
    if u < 0.28 and v > 0.42:
        bg = _lerp_color(bg, c_teal, (0.28 - u) * 2.4 * min(1.0, (v - 0.42) * 2.5))

    dx = (u - 0.46) * 1.0
    dy = (v - 0.48) * 1.55
    r = math.hypot(dx, dy)
    ang = math.atan2(dy, dx)

    if dy < 0.08 * dx and 0.0 < r < 0.86 and u > -0.05 and v < 0.56:
        if r > 0.14 or ang < -0.6:
            t_col = max(0.0, min(1.0, (0.50 - v) * 2.2 + (0.28 - u) * 0.65))
            col = _lerp_color(c_mag, c_pink, t_col)
            edge = max(0.0, min(1.0, (r - 0.68) / 0.18))
            col = _lerp_color(col, _lerp_color(c_plum, c_deep, 0.5), edge * 0.65)
            if r < 0.35:
                col = _lerp_color(c_plum, col, max(0.25, r / 0.35))
            return col

    if dy >= 0.08 * dx and r < 0.78:
        t_low = max(0.0, min(1.0, 1.0 - r / 0.78))
        seam = max(0.0, 1.0 - abs(dy) * 3.0)
        col = _lerp_color(c_deep, c_plum, t_low * 0.9)
        col = _lerp_color(col, c_mag, seam * 0.55 * (1.0 - max(0.0, u - 0.55)))
        if v > 0.72:
            col = _lerp_color(col, c_teal, max(0.0, (v - 0.72) * 1.1 * max(0.0, 0.7 - u)))
        return col

    return bg


def _draw_crack_overlay(img: Image.Image, style: str) -> Image.Image:
    if style == "none":
        return img
    w, h = img.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    def px_pt(fx: float, fy: float) -> tuple[int, int]:
        return (int(round(fx * (w - 1))), int(round(fy * (h - 1))))

    def glass_line(pts: list[tuple[float, float]], *, alpha_hi: int = 165, shadow: bool = False) -> None:
        coords = [px_pt(fx, fy) for fx, fy in pts]
        if shadow:
            od.line([(x, y + 1) for x, y in coords], fill=(8, 10, 16, 120), width=1)
        od.line(coords, fill=(238, 246, 255, alpha_hi), width=1)

    if style == "hairline":
        glass_line([(0.95, 0.08), (0.80, 0.15), (0.72, 0.23), (0.62, 0.30)], alpha_hi=120)
        glass_line([(0.80, 0.15), (0.88, 0.28)], alpha_hi=88)

    elif style == "diagonal":
        glass_line([(0.96, 0.16), (0.72, 0.34), (0.50, 0.49), (0.28, 0.67), (0.04, 0.86)], alpha_hi=210, shadow=True)
        glass_line([(0.50, 0.49), (0.58, 0.64), (0.64, 0.76)], alpha_hi=120)
        glass_line([(0.72, 0.34), (0.82, 0.22)], alpha_hi=110)

    elif style == "spider":
        # Impact star in lower-left quadrant leaving clock readable
        cx, cy = 0.28, 0.70
        rays = [
            [(cx, cy), (0.04, 0.56)],
            [(cx, cy), (0.05, 0.78)],
            [(cx, cy), (0.18, 0.96)],
            [(cx, cy), (0.48, 0.95)],
            [(cx, cy), (0.66, 0.74), (0.94, 0.68)],
            [(cx, cy), (0.46, 0.48), (0.60, 0.32)],
            [(cx, cy), (0.22, 0.40), (0.12, 0.18)],
        ]
        for ray in rays:
            glass_line(ray, alpha_hi=205, shadow=True)
        # Concentric ring fracture around impact point
        ring = [(cx + 0.12 * math.cos(a), cy + 0.08 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 9)]
        glass_line(ring, alpha_hi=145)
        od.ellipse((px_pt(cx - 0.04, cy - 0.02), px_pt(cx + 0.04, cy + 0.02)), fill=(250, 252, 255, 220))

    elif style == "bottom":
        # Cracked lower third + corner chip, clean upper display
        od.polygon([px_pt(0.0, 0.90), px_pt(0.22, 0.98), px_pt(0.0, 1.0)], fill=(14, 18, 26, 220))
        glass_line([(0.04, 0.88), (0.28, 0.82), (0.56, 0.86), (0.86, 0.78), (0.96, 0.70)], alpha_hi=210, shadow=True)
        glass_line([(0.28, 0.82), (0.18, 0.66), (0.32, 0.58)], alpha_hi=145)
        glass_line([(0.56, 0.86), (0.68, 0.97)], alpha_hi=165)
        glass_line([(0.28, 0.82), (0.42, 0.96)], alpha_hi=155)
        glass_line([(0.86, 0.78), (0.96, 0.90)], alpha_hi=155)

    elif style == "shattered":
        # Dramatic full-screen shattered web + corner chip
        cx, cy = 0.78, 0.20
        od.polygon([px_pt(0.84, 0.0), px_pt(1.0, 0.0), px_pt(1.0, 0.14)], fill=(12, 16, 24, 235))
        rays = [
            [(cx, cy), (0.98, 0.08)],
            [(cx, cy), (0.58, 0.04)],
            [(cx, cy), (0.36, 0.28), (0.04, 0.52)],
            [(cx, cy), (0.54, 0.44), (0.20, 0.76), (0.06, 0.95)],
            [(cx, cy), (0.72, 0.56), (0.56, 0.96)],
            [(cx, cy), (0.88, 0.46), (0.96, 0.78)],
            [(cx, cy), (0.97, 0.30)],
        ]
        for ray in rays:
            glass_line(ray, alpha_hi=230, shadow=True)
        for rad_x, rad_y, a_hi in ((0.14, 0.09, 175), (0.28, 0.18, 125)):
            ring = [
                (max(0.02, min(0.98, cx + rad_x * math.cos(a))), max(0.02, min(0.98, cy + rad_y * math.sin(a))))
                for a in np.linspace(0.15 * math.pi, 1.35 * math.pi, 7)
            ]
            glass_line(ring, alpha_hi=a_hi)

    return Image.alpha_composite(img, overlay)


_PIXEL_DIGITS: dict[str, tuple[str, ...]] = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "7": ("111", "001", "001", "010", "010"),
    ":": ("0", "1", "0", "1", "0"),
}


def _draw_pixel_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    x: int,
    y: int,
    color: tuple[int, int, int, int],
    *,
    scale: int = 1,
) -> None:
    cx = x
    for ch in text:
        glyph = _PIXEL_DIGITS.get(ch)
        if glyph is None:
            cx += 2 * scale
            continue
        gw = len(glyph[0])
        for ry, row in enumerate(glyph):
            for rx, bit in enumerate(row):
                if bit == "1":
                    if scale <= 1:
                        draw.point((cx + rx, y + ry), fill=color)
                    else:
                        x0 = cx + rx * scale
                        y0 = y + ry * scale
                        draw.rectangle((x0, y0, x0 + scale - 1, y0 + scale - 1), fill=color)
        cx += (gw + 1) * scale


def _draw_screen_state(
    variant_cfg: dict,
    state: str,
    *,
    crack: str,
    frame: int = 0,
    size_override: int | None = None,
) -> Image.Image:
    """Create the front screen texture (W x 2W) with rounded bezel, rounded notch, UI, and crack."""
    w = size_override if size_override is not None else (64 if variant_cfg["use_obj"] else variant_cfg["size"])
    h = w * 2
    img = Image.new("RGBA", (w, h), (9, 12, 17, 255))
    inner_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = inner_layer.load()
    neon = variant_cfg["neon"]
    bezel = 1 if w == 16 else (2 if w == 32 else 3)
    screen_radius = 2 if w == 16 else (5 if w == 32 else 10)

    for y in range(bezel, h - bezel):
        for x in range(bezel, w - bezel):
            u = (x - bezel) / max(1, w - 2 * bezel - 1)
            v = (y - bezel) / max(1, h - 2 * bezel - 1)
            if state == "idle":
                col = _draw_wallpaper_pixel(u, v, neon=neon)
            elif state == "ringing":
                base = _draw_wallpaper_pixel(u, v, neon=neon)
                pulse = 0.25 if frame % 2 == 0 else 0.08
                col = _lerp_color(base, (32, 198, 92), pulse)
            elif state == "in_call":
                base = _draw_wallpaper_pixel(u, v, neon=neon)
                col = _lerp_color((10, 14, 22), base, 0.28)
            else:
                base = (22, 14, 20)
                glow = 0.30 if frame % 2 == 0 else 0.08
                col = _lerp_color(base, (190, 28, 44), glow * max(0.0, 1.0 - abs(v - 0.5) * 1.6))
            px[x, y] = (*col, 255)

    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (bezel, bezel, w - bezel - 1, h - bezel - 1), radius=screen_radius, fill=255
    )
    img.paste(inner_layer, (0, 0), mask)

    draw = ImageDraw.Draw(img)
    # Dark outer glass bezel ring matching rounded display silhouette
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=screen_radius + bezel, outline=(14, 18, 26, 255))
    if w >= 32:
        draw.rounded_rectangle((1, 1, w - 2, h - 2), radius=screen_radius + max(1, bezel - 1), outline=(8, 10, 15, 255))

    # Top notch ("верхняя шторка") with smoothly rounded bottom corners
    if w >= 64:
        notch_w, notch_h = 26, 8
        nx0 = (w - notch_w) // 2
        draw.rounded_rectangle((nx0, 0, nx0 + notch_w - 1, bezel + notch_h - 1), radius=5, fill=(7, 9, 13, 255))
        # Subtle 1px concave shoulder fillets where notch meets top bezel
        draw.point((nx0 - 1, bezel), fill=(9, 12, 17, 255))
        draw.point((nx0 + notch_w, bezel), fill=(9, 12, 17, 255))
        # Rounded speaker slit + selfie camera lens with glint
        draw.rounded_rectangle((nx0 + 8, bezel + 2, nx0 + notch_w - 9, bezel + 3), radius=1, fill=(38, 46, 60, 255))
        draw.ellipse((nx0 + notch_w - 7, bezel + 2, nx0 + notch_w - 4, bezel + 5), fill=(22, 52, 108, 255))
        draw.point((nx0 + notch_w - 6, bezel + 2), fill=(108, 172, 248, 255))
    elif w == 32:
        notch_w, notch_h = 12, 4
        nx0 = (w - notch_w) // 2
        draw.rounded_rectangle((nx0, 0, nx0 + notch_w - 1, bezel + notch_h - 1), radius=2, fill=(7, 9, 13, 255))
        draw.line((nx0 + 3, bezel + 1, nx0 + notch_w - 4, bezel + 1), fill=(36, 42, 54, 255))
        draw.point((nx0 + 1, bezel + 1), fill=(35, 62, 118, 255))
    else:
        notch_w, notch_h = 6, 2
        nx0 = (w - notch_w) // 2
        draw.rectangle((nx0, bezel, nx0 + notch_w - 1, bezel + notch_h - 1), fill=(7, 9, 13, 255))

    if state == "idle":
        clk_c = (242, 244, 252, 238)
        if w == 16:
            clk_y = bezel + notch_h + 2
            draw.line((5, clk_y, 6, clk_y), fill=clk_c)
            draw.line((9, clk_y, 10, clk_y), fill=clk_c)
            draw.line((5, clk_y + 1, 10, clk_y + 1), fill=(242, 244, 252, 195))
            draw.line((6, h - bezel - 2, 9, h - bezel - 2), fill=(235, 240, 250, 210))
        elif w == 32:
            clk_y = bezel + notch_h + 6
            _draw_pixel_text(draw, "22:40", 7, clk_y, clk_c)
            draw.line((10, h - bezel - 3, w - 11, h - bezel - 3), fill=(240, 244, 252, 225), width=1)
        else:
            clk_y = bezel + notch_h + 10
            _draw_pixel_text(draw, "22:40", 14, clk_y, clk_c, scale=2)
            draw.rounded_rectangle((20, h - bezel - 6, w - 21, h - bezel - 4), radius=1, fill=(240, 244, 252, 225))
    elif state == "ringing":
        r = 3 if w == 16 else (6 if w == 32 else 12)
        cy = int(h * 0.36)
        draw.ellipse((w // 2 - r, cy - r, w // 2 + r, cy + r), fill=(235, 242, 255, 235))
        by = int(h * 0.78)
        br = 2 if w == 16 else (4 if w == 32 else 8)
        draw.ellipse((w // 4 - br, by - br, w // 4 + br, by + br), fill=(232, 62, 66, 255))
        green = (58, 232, 112, 255) if frame % 2 == 0 else (38, 186, 86, 255)
        draw.ellipse((3 * w // 4 - br, by - br, 3 * w // 4 + br, by + br), fill=green)
    elif state == "in_call":
        r = 2 if w == 16 else (5 if w == 32 else 10)
        cy = int(h * 0.30)
        draw.ellipse((w // 2 - r, cy - r, w // 2 + r, cy + r), fill=(196, 214, 240, 220))
        wy = int(h * 0.54)
        bars = 5 if w == 16 else 7
        span = w - 2 * bezel - (4 if w == 16 else (8 if w == 32 else 16))
        bar_scale = 1 if w == 16 else (2 if w == 32 else 4)
        bar_w = 1 if w <= 32 else 2
        for i in range(bars):
            bx = bezel + (2 if w == 16 else (4 if w == 32 else 8)) + int(i * span / max(1, bars - 1))
            bh = ((i + frame) % 3 + 1) * bar_scale
            draw.line((bx, wy - bh, bx, wy + bh), fill=(72, 226, 134, 240), width=bar_w)
        by = int(h * 0.80)
        br = 2 if w == 16 else (4 if w == 32 else 8)
        draw.ellipse((w // 2 - br, by - br, w // 2 + br, by + br), fill=(235, 58, 62, 255))
    else:
        dr = 2 if w == 16 else (5 if w == 32 else 10)
        cy = int(h * 0.32)
        dot_col = (255, 56, 64, 255) if frame % 2 == 0 else (150, 28, 34, 255)
        draw.ellipse((w // 2 - dr, cy - dr, w // 2 + dr, cy + dr), fill=dot_col)
        wy = int(h * 0.58)
        bars = 5 if w == 16 else 9
        span = w - 2 * bezel - (4 if w == 16 else (6 if w == 32 else 12))
        bar_scale = 1 if w == 16 else (2 if w == 32 else 4)
        bar_w = 1 if w <= 32 else 2
        for i in range(bars):
            bx = bezel + (2 if w == 16 else (3 if w == 32 else 6)) + int(i * span / max(1, bars - 1))
            bh = ((i * 2 + frame) % 4 + 1) * bar_scale
            draw.line((bx, wy - bh, bx, wy + bh), fill=(255, 118, 120, 245), width=bar_w)
        by = int(h * 0.82)
        br = 2 if w == 16 else (3 if w == 32 else 6)
        draw.rectangle((w // 2 - br, by - br, w // 2 + br, by + br), fill=(242, 242, 248, 240))

    img = _draw_crack_overlay(img, crack)

    if frame == 1:
        sheen = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sheen)
        sd.polygon(
            [(-w // 4, int(h * 0.25)), (w, -h // 6), (w + w // 4, 0), (0, int(h * 0.42))],
            fill=(255, 255, 255, 38),
        )
        img = Image.alpha_composite(img, sheen)
    elif frame == 2:
        sheen = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sheen)
        sd.polygon(
            [(-w // 4, int(h * 0.65)), (w, int(h * 0.22)), (w + w // 4, int(h * 0.40)), (0, int(h * 0.82))],
            fill=(255, 255, 255, 32),
        )
        img = Image.alpha_composite(img, sheen)

    return img


def _draw_back_texture(variant_cfg: dict) -> Image.Image:
    """Clean Midnight iPhone 13 back glass (NO bottom line!) with subtle silver emblem."""
    w = 64 if variant_cfg["use_obj"] else variant_cfg["size"]
    h = w * 2
    img = Image.new("RGBA", (w, h), (22, 29, 41, 255))
    px = img.load()
    for y in range(h):
        for x in range(w):
            t = 0.42 * (x / max(1, w - 1)) + 0.58 * (1.0 - y / max(1, h - 1))
            col = _lerp_color((16, 21, 30), (31, 41, 56), t)
            px[x, y] = (*col, 255)

    draw = ImageDraw.Draw(img)
    # Soft aluminum frame hint around perimeter (no bottom bar!)
    draw.rectangle((0, 0, w - 1, h - 1), outline=(38, 49, 66, 255))

    # Top-left square camera island shading (matches raised 3D rounded plateau)
    if not variant_cfg["use_obj"]:
        isize = 7 if w == 16 else 14
        ix0 = 1 if w == 16 else 2
        iy0 = 1 if w == 16 else 2
        draw.rectangle((ix0, iy0, ix0 + isize, iy0 + isize), fill=(27, 36, 50, 255), outline=(46, 58, 76, 255))

    # Centered silver bitten apple emblem (clean, no bottom line/bar!)
    em_c = (138, 148, 164, 255) if variant_cfg["emblem"] == "subtle" else (196, 206, 224, 255)
    cx, cy = w // 2, h // 2
    if w == 16:
        draw.rectangle((cx - 1, cy - 1, cx + 1, cy + 1), fill=em_c)
        draw.point((cx + 1, cy), fill=(22, 29, 41, 255))
        draw.point((cx, cy - 2), fill=em_c)
    elif w == 32:
        draw.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), fill=em_c)
        bite_r = 2 if variant_cfg["emblem"] == "cheeky" else 1
        draw.ellipse((cx + 2, cy - bite_r, cx + 4 + bite_r, cy + bite_r), fill=(23, 31, 43, 255))
        draw.line((cx, cy - 4, cx + 2, cy - 6), fill=em_c, width=1)
        if variant_cfg["emblem"] == "cheeky":
            draw.point((cx + 1, cy - 5), fill=em_c)
    else:
        r = 7
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=em_c)
        bite_r = 3 if variant_cfg["emblem"] == "cheeky" else 2
        draw.ellipse((cx + 5, cy - bite_r, cx + 7 + bite_r, cy + bite_r), fill=(23, 31, 43, 255))
        draw.line((cx, cy - r - 1, cx + 3, cy - r - 5), fill=em_c, width=2)
        if variant_cfg["emblem"] == "cheeky":
            draw.ellipse((cx + 1, cy - r - 6, cx + 5, cy - r - 3), fill=em_c)

    return img


def _draw_body_texture() -> Image.Image:
    w = 16
    img = Image.new("RGBA", (w, w), (24, 32, 45, 255))
    draw = ImageDraw.Draw(img)
    for y in range(w):
        shade = _lerp_color((17, 23, 34), (42, 54, 72), (y % 4) / 3.0 * 0.45)
        draw.line((0, y, w - 1, y), fill=(*shade, 255))
    draw.line((0, 3, w - 1, 3), fill=(52, 64, 82, 255))
    draw.line((0, 12, w - 1, 12), fill=(52, 64, 82, 255))
    return img


def _draw_lens_texture() -> Image.Image:
    img = Image.new("RGBA", (16, 16), (10, 14, 22, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse((0, 0, 15, 15), fill=(22, 30, 44, 255), outline=(54, 68, 90, 255))
    draw.ellipse((2, 2, 13, 13), fill=(8, 12, 20, 255), outline=(44, 58, 82, 255))
    draw.ellipse((4, 4, 11, 11), fill=(18, 44, 108, 255))
    draw.ellipse((6, 6, 9, 9), fill=(7, 13, 26, 255))
    draw.point((5, 5), fill=(148, 202, 255, 255))
    draw.point((6, 4), fill=(210, 234, 255, 255))
    return img


def _draw_flash_texture() -> Image.Image:
    img = Image.new("RGBA", (16, 16), (225, 212, 182, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse((0, 0, 15, 15), fill=(218, 204, 174, 255), outline=(88, 96, 112, 255))
    draw.ellipse((2, 2, 13, 13), fill=(252, 242, 214, 255))
    draw.ellipse((5, 5, 10, 10), fill=(255, 255, 244, 255))
    return img


def _draw_gui_sprite(variant_cfg: dict, state: str, *, crack: str, frame: int = 0) -> Image.Image:
    """Rounded 2D inventory/JEI icon with anti-aliased crisp silhouette."""
    sz = variant_cfg["size"]
    img = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    pw = int(round(sz * 0.54))
    ph = int(round(sz * 0.90))
    if pw % 2 == 1:
        pw += 1
    x0 = (sz - pw) // 2
    y0 = (sz - ph) // 2
    x1 = x0 + pw - 1
    y1 = y0 + ph - 1
    r = 2 if sz == 16 else 5

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((x0 + 1, y0 + 1, x1 + 1, y1 + 1), radius=r, fill=(0, 0, 0, 68))
    draw.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=(14, 19, 28, 255), outline=(54, 68, 90, 255))

    screen = _draw_screen_state(variant_cfg, state, crack=crack, frame=frame, size_override=sz)
    inner_w, inner_h = pw - 2, ph - 2
    screen_fit = screen.resize((inner_w, inner_h), Image.Resampling.NEAREST)
    # Rounded mask matching the phone's smooth curved corners!
    mask = Image.new("L", (inner_w, inner_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, inner_w - 1, inner_h - 1), radius=max(1, r - 1), fill=255)
    img.paste(screen_fit, (x0 + 1, y0 + 1), mask)

    btn_c = (72, 88, 114, 255)
    if sz >= 32:
        draw.line((x0 - 1, y0 + 7, x0 - 1, y0 + 10), fill=btn_c)
        draw.line((x0 - 1, y0 + 12, x0 - 1, y0 + 15), fill=btn_c)
        draw.line((x1 + 1, y0 + 9, x1 + 1, y0 + 14), fill=btn_c)
    else:
        draw.point((x0 - 1, y0 + 4), fill=btn_c)
        draw.point((x1 + 1, y0 + 5), fill=btn_c)

    if state == "ringing":
        col = (64, 240, 120, 255) if frame % 2 == 0 else (34, 178, 80, 255)
        br = 2 if sz == 16 else 4
        draw.ellipse((sz - br * 2 - 1, 1, sz - 1, br * 2 + 1), fill=col, outline=(8, 16, 12, 255))
    elif state == "in_call":
        br = 2 if sz == 16 else 4
        draw.ellipse((sz - br * 2 - 1, 1, sz - 1, br * 2 + 1), fill=(52, 214, 118, 255), outline=(8, 16, 12, 255))
    elif state == "recording":
        col = (255, 58, 66, 255) if frame % 2 == 0 else (150, 28, 34, 255)
        br = 2 if sz == 16 else 4
        draw.ellipse((sz - br * 2 - 1, 1, sz - 1, br * 2 + 1), fill=col, outline=(24, 8, 10, 255))

    return img


def _make_strip(frames: list[Image.Image]) -> Image.Image:
    w, h = frames[0].size
    strip = Image.new("RGBA", (w, h * len(frames)), (0, 0, 0, 0))
    for i, f in enumerate(frames):
        strip.paste(f, (0, i * h))
    return strip


def _write_mcmeta(path: Path, frametime: int, frames: list[int]) -> None:
    meta = {"animation": {"frametime": frametime, "frames": frames}}
    path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Smooth rounded Wavefront OBJ + MTL builder (native Forge `forge:obj`)
# ---------------------------------------------------------------------------


def _rounded_rect_loop(
    cx: float, cy: float, half_w: float, half_h: float, radius: float, segs: int = 7
) -> list[tuple[float, float]]:
    """CCW closed loop around a rounded rectangle centered at (cx, cy)."""
    r = min(radius, half_w * 0.9, half_h * 0.9)
    corners = [
        (cx + half_w - r, cy + half_h - r, 0.0, math.pi * 0.5),
        (cx - half_w + r, cy + half_h - r, math.pi * 0.5, math.pi),
        (cx - half_w + r, cy - half_h + r, math.pi, math.pi * 1.5),
        (cx + half_w - r, cy - half_h + r, math.pi * 1.5, math.pi * 2.0),
    ]
    pts: list[tuple[float, float]] = []
    for ox, oy, a0, a1 in corners:
        for i in range(segs + 1):
            a = a0 + (a1 - a0) * (i / segs)
            pts.append((ox + math.cos(a) * r, oy + math.sin(a) * r))
    return pts


def _circle_loop(cx: float, cy: float, r: float, segs: int = 16) -> list[tuple[float, float]]:
    return [
        (cx + math.cos(2.0 * math.pi * i / segs) * r, cy + math.sin(2.0 * math.pi * i / segs) * r)
        for i in range(segs)
    ]


class _ObjBuilder:
    def __init__(self) -> None:
        self.v: list[tuple[float, float, float]] = []
        self.vt: list[tuple[float, float]] = []
        self.vn: list[tuple[float, float, float]] = []
        self.groups: dict[str, list[tuple[tuple[int, int, int], ...]]] = {}

    def _add_v(self, p: tuple[float, float, float]) -> int:
        self.v.append(p)
        return len(self.v)

    def _add_vt(self, uv: tuple[float, float]) -> int:
        self.vt.append(uv)
        return len(self.vt)

    def _add_vn(self, n: tuple[float, float, float]) -> int:
        ln = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]) or 1.0
        self.vn.append((n[0] / ln, n[1] / ln, n[2] / ln))
        return len(self.vn)

    def add_face(self, mat: str, verts: list[tuple[int, int, int]]) -> None:
        self.groups.setdefault(mat, []).append(tuple(verts))

    def add_cap_fan(
        self,
        mat: str,
        loop_xy: list[tuple[float, float]],
        z: float,
        normal_z: float,
        uv_fn,
    ) -> None:
        """Triangulate a convex CCW 2D loop as a fan facing +Z or -Z."""
        cx = sum(p[0] for p in loop_xy) / len(loop_xy)
        cy = sum(p[1] for p in loop_xy) / len(loop_xy)
        ni = self._add_vn((0.0, 0.0, normal_z))
        ci = self._add_v((cx, cy, z))
        cti = self._add_vt(uv_fn(cx, cy))
        ring_v = [self._add_v((x, y, z)) for x, y in loop_xy]
        ring_vt = [self._add_vt(uv_fn(x, y)) for x, y in loop_xy]
        n = len(loop_xy)
        for i in range(n):
            j = (i + 1) % n
            if normal_z > 0:
                self.add_face(mat, [(ci, cti, ni), (ring_v[i], ring_vt[i], ni), (ring_v[j], ring_vt[j], ni)])
            else:
                self.add_face(mat, [(ci, cti, ni), (ring_v[j], ring_vt[j], ni), (ring_v[i], ring_vt[i], ni)])

    def add_extruded_band(
        self,
        mat: str,
        loop_xy: list[tuple[float, float]],
        z0: float,
        z1: float,
        *,
        u_scale: float = 1.0,
    ) -> None:
        """Smooth outward wall between z0 and z1 along a CCW 2D loop."""
        n = len(loop_xy)
        # Outward radial normal per vertex (loop is centered around its centroid)
        cx = sum(p[0] for p in loop_xy) / n
        cy = sum(p[1] for p in loop_xy) / n
        normals = [self._add_vn((x - cx, y - cy, 0.0)) for x, y in loop_xy]
        vs0 = [self._add_v((x, y, z0)) for x, y in loop_xy]
        vs1 = [self._add_v((x, y, z1)) for x, y in loop_xy]
        vts0 = [self._add_vt((0.1, (i / n) * u_scale)) for i in range(n + 1)]
        vts1 = [self._add_vt((0.9, (i / n) * u_scale)) for i in range(n + 1)]
        for i in range(n):
            j = (i + 1) % n
            # Outward CCW quad (z1 > z0)
            self.add_face(
                mat,
                [
                    (vs0[i], vts0[i], normals[i]),
                    (vs0[j], vts0[i + 1], normals[j]),
                    (vs1[j], vts1[i + 1], normals[j]),
                ],
            )
            self.add_face(
                mat,
                [
                    (vs0[i], vts0[i], normals[i]),
                    (vs1[j], vts1[i + 1], normals[j]),
                    (vs1[i], vts1[i], normals[i]),
                ],
            )

    def add_bevel_band(
        self,
        mat: str,
        outer_xy: list[tuple[float, float]],
        inner_xy: list[tuple[float, float]],
        z_outer: float,
        z_inner: float,
        normal_z: float,
    ) -> None:
        """Chamfered bevel ring connecting outer perimeter to slightly inset face."""
        n = len(outer_xy)
        cx = sum(p[0] for p in outer_xy) / n
        cy = sum(p[1] for p in outer_xy) / n
        v_out = [self._add_v((x, y, z_outer)) for x, y in outer_xy]
        v_in = [self._add_v((x, y, z_inner)) for x, y in inner_xy]
        vt_a = self._add_vt((0.25, 0.25))
        vt_b = self._add_vt((0.75, 0.75))
        ns = [self._add_vn((x - cx, y - cy, normal_z * 1.1)) for x, y in outer_xy]
        for i in range(n):
            j = (i + 1) % n
            if normal_z > 0:
                self.add_face(mat, [(v_out[i], vt_a, ns[i]), (v_out[j], vt_a, ns[j]), (v_in[j], vt_b, ns[j])])
                self.add_face(mat, [(v_out[i], vt_a, ns[i]), (v_in[j], vt_b, ns[j]), (v_in[i], vt_b, ns[i])])
            else:
                self.add_face(mat, [(v_out[i], vt_a, ns[i]), (v_in[j], vt_b, ns[j]), (v_out[j], vt_a, ns[j])])
                self.add_face(mat, [(v_out[i], vt_a, ns[i]), (v_in[i], vt_b, ns[i]), (v_in[j], vt_b, ns[j])])

    def add_box(self, mat: str, x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> None:
        """Simple axis-aligned button/accent box."""
        faces = [
            ((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), (0, 0, 1)),
            ((x1, y0, z0), (x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (0, 0, -1)),
            ((x1, y0, z1), (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (1, 0, 0)),
            ((x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), (-1, 0, 0)),
            ((x0, y1, z1), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0), (0, 1, 0)),
            ((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), (0, -1, 0)),
        ]
        vt0 = self._add_vt((0.1, 0.1))
        vt1 = self._add_vt((0.9, 0.1))
        vt2 = self._add_vt((0.9, 0.9))
        vt3 = self._add_vt((0.1, 0.9))
        for p0, p1, p2, p3, nrm in faces:
            ni = self._add_vn(nrm)
            i0, i1, i2, i3 = self._add_v(p0), self._add_v(p1), self._add_v(p2), self._add_v(p3)
            self.add_face(mat, [(i0, vt0, ni), (i1, vt1, ni), (i2, vt2, ni)])
            self.add_face(mat, [(i0, vt0, ni), (i2, vt2, ni), (i3, vt3, ni)])

    def dump(self, mtl_name: str) -> str:
        lines = [
            "# Procedural smooth rounded iPhone 13 Midnight (SkufAddon)",
            f"mtllib {mtl_name}",
            "",
        ]
        for x, y, z in self.v:
            lines.append(f"v {x:.5f} {y:.5f} {z:.5f}")
        for u, v in self.vt:
            lines.append(f"vt {u:.5f} {v:.5f}")
        for nx, ny, nz in self.vn:
            lines.append(f"vn {nx:.5f} {ny:.5f} {nz:.5f}")
        lines.append("")
        for mat, tris in self.groups.items():
            lines.append(f"usemtl {mat}")
            for tri in tris:
                f_str = " ".join(f"{vi}/{ti}/{ni}" for vi, ti, ni in tri)
                lines.append(f"f {f_str}")
            lines.append("")
        return "\n".join(lines)


def _write_rounded_obj_and_mtl(variant_cfg: dict) -> None:
    obj = _ObjBuilder()
    cx, cy, cz = 0.5, 0.5, 0.5
    half_w = 0.180
    half_h = 0.365
    half_t = variant_cfg["body_thickness"] * 0.5
    bevel = 0.008
    r_outer = half_w * variant_cfg["corner_ratio"] * 2.0  # ~0.065 -> sleek iPhone 13 curve
    r_inner = max(0.02, r_outer - bevel)

    outer = _rounded_rect_loop(cx, cy, half_w, half_h, r_outer, segs=7)
    inner = _rounded_rect_loop(cx, cy, half_w - bevel, half_h - bevel, r_inner, segs=7)

    z_mid0 = cz - (half_t - bevel)
    z_mid1 = cz + (half_t - bevel)
    z_back = cz - half_t
    z_front = cz + half_t

    # Metallic aluminum perimeter frame + front/back chamfer bevels
    obj.add_extruded_band("body", outer, z_mid0, z_mid1, u_scale=2.0)
    obj.add_bevel_band("body", outer, inner, z_mid1, z_front, 1.0)
    obj.add_bevel_band("body", outer, inner, z_mid0, z_back, -1.0)

    # Front glass screen (+Z)
    obj.add_cap_fan(
        "screen",
        inner,
        z_front,
        1.0,
        lambda x, y: (
            (x - (cx - half_w + bevel)) / max(1e-5, 2 * (half_w - bevel)),
            (y - (cy - half_h + bevel)) / max(1e-5, 2 * (half_h - bevel)),
        ),
    )

    # Back Midnight glass (-Z, X mirrored so viewing from -Z reads left-to-right correctly)
    obj.add_cap_fan(
        "back",
        inner,
        z_back,
        -1.0,
        lambda x, y: (
            ((cx + half_w - bevel) - x) / max(1e-5, 2 * (half_w - bevel)),
            (y - (cy - half_h + bevel)) / max(1e-5, 2 * (half_h - bevel)),
        ),
    )

    # Slim aluminum side buttons (power on +X, mute + vol on -X)
    btn_t = half_t * 0.42
    obj.add_box("body", cx + half_w - 0.002, cx + half_w + 0.011, cy + 0.05, cy + 0.16, cz - btn_t, cz + btn_t)
    obj.add_box("body", cx - half_w - 0.010, cx - half_w + 0.002, cy + 0.19, cy + 0.22, cz - btn_t, cz + btn_t)
    obj.add_box("body", cx - half_w - 0.011, cx - half_w + 0.002, cy + 0.09, cy + 0.16, cz - btn_t, cz + btn_t)
    obj.add_box("body", cx - half_w - 0.011, cx - half_w + 0.002, cy + 0.00, cy + 0.07, cz - btn_t, cz + btn_t)

    # Raised rounded-square rear camera island (top-left when viewing back from -Z -> +X, +Y)
    cam_d = variant_cfg["camera_depth"]
    ls = variant_cfg["lens_scale"]
    cam_hw, cam_hh = 0.082, 0.088
    cam_cx = cx + half_w - bevel - cam_hw - 0.016
    cam_cy = cy + half_h - bevel - cam_hh - 0.018
    cam_z = z_back - cam_d
    cam_loop = _rounded_rect_loop(cam_cx, cam_cy, cam_hw, cam_hh, 0.026, segs=5)
    obj.add_extruded_band("body", cam_loop, cam_z, z_back + 0.002)
    obj.add_cap_fan("body", cam_loop, cam_z, -1.0, lambda x, y: (0.5, 0.5))

    # Two TRUE circular 16-sided diagonal lenses (aluminum ring + sapphire lens cap)
    lens_r = 0.032 * ls
    lens_z = cam_z - cam_d * 0.85
    lens_positions = [
        (cam_cx + 0.036, cam_cy + 0.038),  # top-left from back view
        (cam_cx - 0.036, cam_cy - 0.038),  # bottom-right from back view
    ]
    for lx, ly in lens_positions:
        ring_outer = _circle_loop(lx, ly, lens_r, segs=16)
        ring_glass = _circle_loop(lx, ly, lens_r * 0.82, segs=16)
        obj.add_extruded_band("body", ring_outer, lens_z, cam_z + 0.001)
        obj.add_bevel_band("body", ring_outer, ring_glass, lens_z, lens_z - 0.002, -1.0)
        obj.add_cap_fan(
            "lens",
            ring_glass,
            lens_z - 0.002,
            -1.0,
            lambda x, y, _lx=lx, _ly=ly, _lr=lens_r * 0.82: (
                0.5 - (x - _lx) / (2.0 * _lr),
                0.5 + (y - _ly) / (2.0 * _lr),
            ),
        )

    # Circular 12-sided warm LED flash (top-right from back view -> -X, +Y)
    fx, fy = cam_cx - 0.038, cam_cy + 0.042
    fr = 0.017
    flash_loop = _circle_loop(fx, fy, fr, segs=12)
    obj.add_extruded_band("body", flash_loop, cam_z - 0.004, cam_z + 0.001)
    obj.add_cap_fan(
        "flash",
        flash_loop,
        cam_z - 0.004,
        -1.0,
        lambda x, y: (0.5 - (x - fx) / (2.0 * fr), 0.5 + (y - fy) / (2.0 * fr)),
    )

    # Tiny circular mic dot (bottom-left from back view -> +X, -Y)
    mx, my = cam_cx + 0.036, cam_cy - 0.040
    mic_loop = _circle_loop(mx, my, 0.009, segs=8)
    obj.add_cap_fan("body", mic_loop, cam_z - 0.002, -1.0, lambda x, y: (0.2, 0.2))

    (MODEL_DIR / "iphone_13.obj").write_text(obj.dump("iphone_13.mtl"), encoding="utf-8")

    mtl = "\n".join(
        [
            "# Materials for procedural rounded iPhone 13 Midnight",
            "newmtl body",
            "map_Kd #body",
            "",
            "newmtl back",
            "map_Kd #back",
            "",
            "newmtl screen",
            "map_Kd #screen",
            "",
            "newmtl lens",
            "map_Kd #lens",
            "",
            "newmtl flash",
            "map_Kd #flash",
            "",
        ]
    )
    (MODEL_DIR / "iphone_13.mtl").write_text(mtl, encoding="utf-8")


def _build_voxel_3d_base_model(variant_cfg: dict) -> dict:
    """Classic 16x16x16 blocky Minecraft voxel model (for Variant A)."""
    t = variant_cfg["body_thickness"]
    z0 = round(8.0 - t / 2.0, 3)
    z1 = round(8.0 + t / 2.0, 3)
    cam_d = variant_cfg["camera_depth"]
    cam_z0 = round(z0 - cam_d * 0.55, 3)
    lens_z0 = round(cam_z0 - cam_d * 0.65, 3)
    w_half = 2.65
    x0, x1 = round(8.0 - w_half, 3), round(8.0 + w_half, 3)
    y0, y1 = 2.5, 13.5

    elements = [
        {
            "from": [x0, y0, z0],
            "to": [x1, y1, z1],
            "faces": {
                "south": {"uv": [0, 0, 16, 16], "texture": "#screen"},
                "north": {"uv": [0, 0, 16, 16], "texture": "#back"},
                "east": {"uv": [0, 0, 2, 16], "texture": "#body"},
                "west": {"uv": [2, 0, 4, 16], "texture": "#body"},
                "up": {"uv": [4, 0, 10, 2], "texture": "#body"},
                "down": {"uv": [4, 2, 10, 4], "texture": "#body"},
            },
        },
        {
            "from": [round(x1 - 2.65, 3), 10.55, cam_z0],
            "to": [round(x1 - 0.35, 3), 13.15, z0],
            "faces": {
                "north": {"uv": [0, 0, 8, 8], "texture": "#body"},
                "east": {"uv": [0, 0, 2, 8], "texture": "#body"},
                "west": {"uv": [2, 0, 4, 8], "texture": "#body"},
                "up": {"uv": [0, 0, 8, 2], "texture": "#body"},
                "down": {"uv": [0, 6, 8, 8], "texture": "#body"},
            },
        },
        {
            "from": [round(x1 - 1.45, 3), 11.95, lens_z0],
            "to": [round(x1 - 0.55, 3), 12.95, cam_z0],
            "faces": {
                "north": {"uv": [0, 0, 16, 16], "texture": "#lens"},
                "east": {"uv": [0, 0, 2, 16], "texture": "#body"},
                "west": {"uv": [0, 0, 2, 16], "texture": "#body"},
                "up": {"uv": [0, 0, 16, 2], "texture": "#body"},
                "down": {"uv": [0, 0, 16, 2], "texture": "#body"},
            },
        },
        {
            "from": [round(x1 - 2.45, 3), 10.75, lens_z0],
            "to": [round(x1 - 1.55, 3), 11.75, cam_z0],
            "faces": {
                "north": {"uv": [0, 0, 16, 16], "texture": "#lens"},
                "east": {"uv": [0, 0, 2, 16], "texture": "#body"},
                "west": {"uv": [0, 0, 2, 16], "texture": "#body"},
                "up": {"uv": [0, 0, 16, 2], "texture": "#body"},
                "down": {"uv": [0, 0, 16, 2], "texture": "#body"},
            },
        },
        {
            "from": [round(x1 - 2.35, 3), 12.15, round(cam_z0 - 0.12, 3)],
            "to": [round(x1 - 1.70, 3), 12.80, cam_z0],
            "faces": {
                "north": {"uv": [0, 0, 16, 16], "texture": "#flash"},
                "east": {"uv": [0, 0, 2, 16], "texture": "#body"},
                "west": {"uv": [0, 0, 2, 16], "texture": "#body"},
                "up": {"uv": [0, 0, 16, 2], "texture": "#body"},
                "down": {"uv": [0, 0, 16, 2], "texture": "#body"},
            },
        },
    ]

    return {
        "credit": "SkufAddon procedural iPhone 13 Midnight (voxel)",
        "gui_light": "front",
        "textures": {
            "body": "skufaddon:item/phone/iphone_13_body",
            "back": "skufaddon:item/phone/iphone_13_back",
            "screen": "skufaddon:item/phone/iphone_13_screen_idle",
            "lens": "skufaddon:item/phone/iphone_13_lens",
            "flash": "skufaddon:item/phone/iphone_13_flash",
            "particle": "skufaddon:item/phone/iphone_13_body",
        },
        "elements": elements,
        "display": _display_transforms(),
    }


def _display_transforms() -> dict:
    return {
        "thirdperson_righthand": {"rotation": [0, 0, 0], "translation": [0, 1.5, 0.5], "scale": [0.55, 0.55, 0.55]},
        "thirdperson_lefthand": {"rotation": [0, 0, 0], "translation": [0, 1.5, 0.5], "scale": [0.55, 0.55, 0.55]},
        "firstperson_righthand": {"rotation": [-6, 18, -4], "translation": [0, 0, 0], "scale": [0.54, 0.54, 0.54]},
        "firstperson_lefthand": {"rotation": [-6, -18, 4], "translation": [0, 0, 0], "scale": [0.54, 0.54, 0.54]},
        "ground": {"rotation": [90, 0, 0], "translation": [0, 1.2, 0], "scale": [0.55, 0.55, 0.55]},
        "head": {"rotation": [0, 180, 0], "translation": [0, 12.0, 5.0], "scale": [0.75, 0.75, 0.75]},
    }


def _obj_model_json(state: str) -> dict:
    return {
        "loader": "forge:obj",
        "model": "skufaddon:models/item/iphone_13.obj",
        "flip_v": True,
        "automatic_culling": False,
        "shade_quads": True,
        "emissive_ambient": True,
        "gui_light": "front",
        "render_type": "minecraft:cutout",
        "textures": {
            "body": "skufaddon:item/phone/iphone_13_body",
            "back": "skufaddon:item/phone/iphone_13_back",
            "screen": f"skufaddon:item/phone/iphone_13_screen_{state}",
            "lens": "skufaddon:item/phone/iphone_13_lens",
            "flash": "skufaddon:item/phone/iphone_13_flash",
            "particle": "skufaddon:item/phone/iphone_13_body",
        },
        "display": _display_transforms(),
    }


def _generate_variant_images(variant: str, crack: str | None = None) -> dict[str, Image.Image]:
    cfg = VARIANT_META[variant]
    use_crack = cfg["default_crack"] if crack is None else crack
    body = _draw_body_texture()
    back = _draw_back_texture(cfg)
    lens = _draw_lens_texture()
    flash = _draw_flash_texture()

    screens = {s: _draw_screen_state(cfg, s, crack=use_crack, frame=0) for s in ("idle", "ringing", "in_call", "recording")}
    gui_idle_frames = [_draw_gui_sprite(cfg, "idle", crack=use_crack, frame=i) for i in range(4)]
    gui_ring_frames = [_draw_gui_sprite(cfg, "ringing", crack=use_crack, frame=i) for i in range(2)]
    gui_call_frames = [_draw_gui_sprite(cfg, "in_call", crack=use_crack, frame=i) for i in range(2)]
    gui_rec_frames = [_draw_gui_sprite(cfg, "recording", crack=use_crack, frame=i) for i in range(2)]

    return {
        "body": body,
        "back": back,
        "lens": lens,
        "flash": flash,
        "screen_idle": screens["idle"],
        "screen_ringing": screens["ringing"],
        "screen_in_call": screens["in_call"],
        "screen_recording": screens["recording"],
        "gui_idle": gui_idle_frames[0],
        "gui_idle_strip": _make_strip(gui_idle_frames),
        "gui_ringing": gui_ring_frames[0],
        "gui_ringing_strip": _make_strip(gui_ring_frames),
        "gui_in_call": gui_call_frames[0],
        "gui_in_call_strip": _make_strip(gui_call_frames),
        "gui_recording": gui_rec_frames[0],
        "gui_recording_strip": _make_strip(gui_rec_frames),
    }


def write_assets(variant: str, crack: str | None = None) -> None:
    cfg = VARIANT_META[variant]
    use_crack = cfg["default_crack"] if crack is None else crack
    TEX_DIR.mkdir(parents=True, exist_ok=True)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)

    imgs = _generate_variant_images(variant, use_crack)
    for name in ("body", "back", "lens", "flash", "screen_idle", "screen_ringing", "screen_in_call", "screen_recording"):
        imgs[name].save(TEX_DIR / f"iphone_13_{name}.png")

    imgs["gui_idle_strip"].save(TEX_DIR / "iphone_13_gui_idle.png")
    _write_mcmeta(TEX_DIR / "iphone_13_gui_idle.png.mcmeta", 10, [0, 0, 1, 2, 3, 0, 0, 0])

    imgs["gui_ringing_strip"].save(TEX_DIR / "iphone_13_gui_ringing.png")
    _write_mcmeta(TEX_DIR / "iphone_13_gui_ringing.png.mcmeta", 5, [0, 1])

    imgs["gui_in_call"].save(TEX_DIR / "iphone_13_gui_in_call.png")

    imgs["gui_recording_strip"].save(TEX_DIR / "iphone_13_gui_recording.png")
    _write_mcmeta(TEX_DIR / "iphone_13_gui_recording.png.mcmeta", 6, [0, 1])

    if cfg["use_obj"]:
        _write_rounded_obj_and_mtl(cfg)
        for state in ("idle", "ringing", "in_call", "recording"):
            (MODEL_DIR / f"iphone_13_3d_{state}.json").write_text(
                json.dumps(_obj_model_json(state), indent=2) + "\n", encoding="utf-8"
            )
    else:
        base_model = _build_voxel_3d_base_model(cfg)
        (MODEL_DIR / "iphone_13_3d_idle.json").write_text(
            json.dumps(base_model, indent=2) + "\n", encoding="utf-8"
        )
        for state in ("ringing", "in_call", "recording"):
            child = {
                "parent": "skufaddon:item/iphone_13_3d_idle",
                "textures": {"screen": f"skufaddon:item/phone/iphone_13_screen_{state}"},
            }
            (MODEL_DIR / f"iphone_13_3d_{state}.json").write_text(
                json.dumps(child, indent=2) + "\n", encoding="utf-8"
            )

    for state in ("idle", "ringing", "in_call", "recording"):
        gui_model = {
            "parent": "minecraft:item/generated",
            "textures": {"layer0": f"skufaddon:item/phone/iphone_13_gui_{state}"},
        }
        (MODEL_DIR / f"iphone_13_gui_{state}.json").write_text(
            json.dumps(gui_model, indent=2) + "\n", encoding="utf-8"
        )

    states = ["idle", "ringing", "in_call", "recording"]
    for idx, state in enumerate(states):
        sep = {
            "loader": "forge:separate_transforms",
            "gui_light": "front",
            "base": {"parent": f"skufaddon:item/iphone_13_3d_{state}"},
            "perspectives": {
                "gui": {"parent": f"skufaddon:item/iphone_13_gui_{state}"},
                "fixed": {"parent": f"skufaddon:item/iphone_13_gui_{state}"},
            },
        }
        (MODEL_DIR / f"iphone_13_state_{idx}.json").write_text(
            json.dumps(sep, indent=2) + "\n", encoding="utf-8"
        )

    root_model = {
        "loader": "forge:separate_transforms",
        "gui_light": "front",
        "base": {"parent": "skufaddon:item/iphone_13_3d_idle"},
        "perspectives": {
            "gui": {"parent": "skufaddon:item/iphone_13_gui_idle"},
            "fixed": {"parent": "skufaddon:item/iphone_13_gui_idle"},
        },
        "overrides": [
            {"predicate": {"skufaddon:phone_state": 0.25}, "model": "skufaddon:item/iphone_13_state_1"},
            {"predicate": {"skufaddon:phone_state": 0.5}, "model": "skufaddon:item/iphone_13_state_2"},
            {"predicate": {"skufaddon:phone_state": 0.75}, "model": "skufaddon:item/iphone_13_state_3"},
        ],
    }
    (MODEL_DIR / "iphone_13.json").write_text(json.dumps(root_model, indent=2) + "\n", encoding="utf-8")
    print(f"[iphone13] Wrote variant='{variant}' crack='{use_crack}' obj={cfg['use_obj']}")


# ---------------------------------------------------------------------------
# Review sheets
# ---------------------------------------------------------------------------


def _load_font(size: int) -> ImageFont.ImageFont:
    for candidate in (
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _render_isometric_card(
    front: Image.Image, back: Image.Image, lens: Image.Image, flash: Image.Image, variant: str
) -> Image.Image:
    cfg = VARIANT_META[variant]
    canvas = Image.new("RGBA", (420, 260), (20, 24, 32, 255))
    draw = ImageDraw.Draw(canvas)
    rad = 4 if not cfg["use_obj"] else (18 if variant == "b" else 22)

    def place_rounded(img: Image.Image, x: int, y: int, fw: int, fh: int, side_dx: int) -> None:
        draw.rounded_rectangle((x + side_dx, y + 4, x + fw + side_dx, y + fh + 4), radius=rad, fill=(36, 46, 62, 255))
        scaled = img.resize((fw, fh), Image.Resampling.NEAREST)
        mask = Image.new("L", (fw, fh), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, fw - 1, fh - 1), radius=rad, fill=255)
        canvas.paste(scaled, (x, y), mask)

    thick = 8 if variant == "a" else (10 if variant == "b" else 14)
    place_rounded(front, 42, 26, 108, 212, thick)
    bx, by, bw, bh = 232, 26, 108, 212
    place_rounded(back, bx, by, bw, bh, thick)

    ix, iy, iw, ih = bx + 9, by + 9, 44, 48
    ir = 4 if variant == "a" else 11
    draw.rounded_rectangle((ix - 1, iy - 1, ix + iw + 1, iy + ih + 2), radius=ir, fill=(10, 14, 22, 255))
    draw.rounded_rectangle((ix, iy, ix + iw, iy + ih), radius=ir, fill=(28, 36, 50, 255), outline=(54, 68, 90, 255))
    l_sz = 18 if variant != "c" else 20
    l_img = lens.resize((l_sz, l_sz), Image.Resampling.NEAREST)
    f_img = flash.resize((12, 12), Image.Resampling.NEAREST)
    # Circular masks forOBJ variants
    if cfg["use_obj"]:
        lm = Image.new("L", (l_sz, l_sz), 0)
        ImageDraw.Draw(lm).ellipse((0, 0, l_sz - 1, l_sz - 1), fill=255)
        fm = Image.new("L", (12, 12), 0)
        ImageDraw.Draw(fm).ellipse((0, 0, 11, 11), fill=255)
    else:
        lm = l_img
        fm = f_img
    canvas.paste(l_img, (ix + 3, iy + 3), lm)
    canvas.paste(l_img, (ix + iw - l_sz - 3, iy + ih - l_sz - 3), lm)
    canvas.paste(f_img, (ix + iw - 15, iy + 5), fm)
    if cfg["use_obj"]:
        draw.ellipse((ix + 9, iy + ih - 13, ix + 15, iy + ih - 7), fill=(12, 16, 22, 255))

    f_lbl = _load_font(12)
    draw.text((64, 242), "Front (3D)", fill=(180, 194, 214, 255), font=f_lbl)
    draw.text((254, 242), "Back (clean)", fill=(180, 194, 214, 255), font=f_lbl)
    return canvas


def render_review_sheet(out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_w, sheet_h = 1380, 560
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (14, 17, 23, 255))
    draw = ImageDraw.Draw(sheet)

    f_title = _load_font(22)
    f_head = _load_font(16)
    f_sub = _load_font(12)

    draw.text(
        (24, 16),
        "iPhone 13 (skufaddon:iphone_13) - Rounded OBJ + Clean Back (No Bottom Line)",
        fill=(242, 246, 255, 255),
        font=f_title,
    )
    draw.text(
        (24, 46),
        "Active: Variant B (rounded OBJ)  |  Switch: python scripts/generate_iphone13_assets.py --variant <a|b|c> --crack <style>",
        fill=(150, 166, 190, 255),
        font=f_sub,
    )

    for col_idx, v in enumerate(("a", "b", "c")):
        cfg = VARIANT_META[v]
        imgs = _generate_variant_images(v)
        ox = 24 + col_idx * 448
        oy = 76
        border = (96, 180, 255, 255) if v == "b" else (48, 58, 76, 255)
        draw.rounded_rectangle((ox, oy, ox + 432, oy + 462), radius=10, fill=(20, 24, 32, 255), outline=border, width=2)

        tag = " [ACTIVE]" if v == "b" else ""
        draw.text((ox + 14, oy + 12), cfg["title"] + tag, fill=(240, 245, 255, 255), font=f_head)
        draw.text((ox + 14, oy + 34), cfg["subtitle"][:62], fill=(158, 172, 196, 255), font=f_sub)

        card = _render_isometric_card(imgs["screen_idle"], imgs["back"], imgs["lens"], imgs["flash"], v)
        sheet.paste(card, (ox + 6, oy + 58), card)

        draw.text((ox + 14, oy + 328), "2D Inventory / JEI Icons (4 ItemProperties states):", fill=(180, 196, 218, 255), font=f_sub)
        for s_idx, (sname, slabel) in enumerate(
            [("gui_idle", "Idle"), ("gui_ringing", "Ringing"), ("gui_in_call", "In Call"), ("gui_recording", "REC")]
        ):
            sx = ox + 20 + s_idx * 102
            sy = oy + 354
            draw.rounded_rectangle((sx, sy, sx + 82, sy + 82), radius=6, fill=(44, 48, 56, 255), outline=(72, 80, 96, 255))
            icon = imgs[sname].resize((64, 64), Image.Resampling.NEAREST)
            sheet.paste(icon, (sx + 9, sy + 9), icon)
            draw.text((sx + 16, sy + 86), slabel, fill=(176, 190, 212, 255), font=f_sub)

    sheet.convert("RGB").save(out_path)
    print(f"[iphone13] Wrote review sheet: {out_path}")


def render_cracks_sheet(out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cfg = VARIANT_META["b"]
    labels = {
        "none": ("none", "Clean glass"),
        "hairline": ("hairline", "Subtle corner"),
        "diagonal": ("diagonal", "Single slash"),
        "spider": ("spider", "Impact star"),
        "bottom": ("bottom", "Lower chip"),
        "shattered": ("shattered", "Full web"),
    }
    sheet_w, sheet_h = 1320, 440
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (14, 17, 23, 255))
    draw = ImageDraw.Draw(sheet)
    f_title = _load_font(22)
    f_head = _load_font(15)
    f_sub = _load_font(12)

    draw.text((24, 16), "iPhone 13 - 6 Screen Crack Variants (Rounded Variant B)", fill=(242, 246, 255, 255), font=f_title)
    draw.text((24, 46), "Pick any style: python scripts/generate_iphone13_assets.py --variant b --crack <name>", fill=(150, 166, 190, 255), font=f_sub)

    for i, style in enumerate(CRACK_STYLES):
        ox = 22 + i * 214
        oy = 78
        border = (96, 180, 255, 255) if style == "hairline" else (48, 58, 76, 255)
        draw.rounded_rectangle((ox, oy, ox + 200, oy + 340), radius=10, fill=(20, 24, 32, 255), outline=border, width=2)
        title, sub = labels[style]
        tag = " *" if style == "hairline" else ""
        draw.text((ox + 12, oy + 10), f"{title}{tag}", fill=(242, 246, 255, 255), font=f_head)
        draw.text((ox + 12, oy + 30), sub, fill=(158, 172, 196, 255), font=f_sub)

        scr = _draw_screen_state(cfg, "idle", crack=style, frame=0).resize((98, 196), Image.Resampling.NEAREST)
        mask = Image.new("L", (98, 196), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, 97, 195), radius=16, fill=255)
        sheet.paste(scr, (ox + 51, oy + 54), mask)

        ico = _draw_gui_sprite(cfg, "idle", crack=style, frame=0).resize((64, 64), Image.Resampling.NEAREST)
        draw.rounded_rectangle((ox + 64, oy + 262, ox + 136, oy + 332), radius=6, fill=(44, 48, 56, 255), outline=(72, 80, 96, 255))
        sheet.paste(ico, (ox + 68, oy + 265), ico)

    sheet.convert("RGB").save(out_path)
    print(f"[iphone13] Wrote cracks sheet: {out_path}")


# ---------------------------------------------------------------------------
# Ogg Vorbis synthesis
# ---------------------------------------------------------------------------


def _write_wav_and_ogg(samples: np.ndarray, sample_rate: int, ogg_path: Path) -> None:
    ogg_path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if peak > 0.92:
        samples = samples * (0.92 / peak)
    pcm16 = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = Path(tmp.name)
    try:
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm16.tobytes())
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path), "-c:a", "libvorbis", "-q:a", "4", "-ac", "1", str(ogg_path)],
            check=True,
        )
    finally:
        wav_path.unlink(missing_ok=True)


def _marimba_note(freq: float, dur: float, sr: int, amp: float = 0.35) -> np.ndarray:
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    env = np.exp(-t * 9.5) * np.minimum(1.0, t / 0.006)
    sig = np.sin(2.0 * np.pi * freq * t) + 0.32 * np.sin(4.0 * np.pi * freq * t) * np.exp(-t * 14.0)
    return sig * env * amp


def generate_sounds() -> None:
    sr = 44100
    ring = np.zeros(int(sr * 2.0), dtype=np.float32)
    notes = [
        (0.00, 659.25), (0.12, 880.00), (0.24, 987.77), (0.36, 1318.51),
        (0.52, 987.77), (0.64, 880.00), (0.78, 659.25),
        (1.04, 783.99), (1.16, 987.77), (1.28, 1174.66), (1.42, 1318.51),
    ]
    for start, freq in notes:
        n = _marimba_note(freq, 0.35, sr, amp=0.38)
        i0 = int(start * sr)
        i1 = min(len(ring), i0 + len(n))
        ring[i0:i1] += n[: i1 - i0]
    _write_wav_and_ogg(ring, sr, SOUND_DIR / "ringtone.ogg")

    t_dial = np.linspace(0.0, 1.2, int(sr * 1.2), endpoint=False)
    dial_env = np.where(t_dial < 0.9, np.minimum(1.0, t_dial / 0.02) * np.minimum(1.0, (0.9 - t_dial) / 0.03), 0.0)
    _write_wav_and_ogg((np.sin(2.0 * np.pi * 425.0 * t_dial) * 0.25) * dial_env, sr, SOUND_DIR / "dialtone.ogg")

    hang = np.zeros(int(sr * 0.36), dtype=np.float32)
    for idx, freq in enumerate((520.0, 415.0, 310.0)):
        seg_t = np.linspace(0.0, 0.10, int(sr * 0.10), endpoint=False)
        env = np.minimum(1.0, seg_t / 0.008) * np.minimum(1.0, (0.10 - seg_t) / 0.015)
        seg = np.sin(2.0 * np.pi * freq * seg_t) * env * 0.32
        i0 = int(idx * 0.115 * sr)
        hang[i0 : i0 + len(seg)] += seg
    _write_wav_and_ogg(hang, sr, SOUND_DIR / "hangup.ogg")

    rec = np.zeros(int(sr * 0.18), dtype=np.float32)
    for idx, freq in enumerate((740.0, 1110.0)):
        seg_t = np.linspace(0.0, 0.075, int(sr * 0.075), endpoint=False)
        env = np.minimum(1.0, seg_t / 0.005) * np.exp(-seg_t * 22.0)
        seg = np.sin(2.0 * np.pi * freq * seg_t) * env * 0.35
        i0 = int(idx * 0.08 * sr)
        rec[i0 : i0 + len(seg)] += seg
    _write_wav_and_ogg(rec, sr, SOUND_DIR / "rec_start.ogg")

    sent = np.zeros(int(sr * 0.26), dtype=np.float32)
    for start, freq in ((0.0, 880.0), (0.09, 1318.5)):
        n = _marimba_note(freq, 0.16, sr, amp=0.35)
        i0 = int(start * sr)
        i1 = min(len(sent), i0 + len(n))
        sent[i0:i1] += n[: i1 - i0]
    _write_wav_and_ogg(sent, sr, SOUND_DIR / "report_sent.ogg")
    print(f"[iphone13] Wrote 5 Ogg Vorbis sounds to {SOUND_DIR}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", choices=("a", "b", "c"), default="b")
    parser.add_argument("--crack", choices=CRACK_STYLES, default=None)
    parser.add_argument("--render-review", action="store_true")
    parser.add_argument("--review-out", type=Path, default=DEFAULT_REVIEW_OUT)
    parser.add_argument("--cracks-out", type=Path, default=DEFAULT_CRACKS_OUT)
    parser.add_argument("--sounds", action="store_true")
    args = parser.parse_args()

    write_assets(args.variant, args.crack)
    if args.render_review:
        render_review_sheet(args.review_out)
        render_cracks_sheet(args.cracks_out)
    if args.sounds:
        generate_sounds()


if __name__ == "__main__":
    main()
