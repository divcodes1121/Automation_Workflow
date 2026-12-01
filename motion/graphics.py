"""Sprites and compositing: kinetic text, card art, banners, HUD elements.

Sprites are rendered ONCE with Pillow (stroke, shadow, glow baked in) as
premultiplied-ready RGBA numpy arrays, then transformed per frame with OpenCV
(scale/rotate/translate/opacity) and alpha-blended into the frame ROI only.
"""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from motion.config import MotionSettings

FONTS = {
    "punch": "luckiest_guy.ttf",   # chunky cartoon caps - closest to the game's own voice
    "comic": "bangers.ttf",
    "tall": "anton.ttf",
    "round": "titan_one.ttf",
    "block": "bungee.ttf",
}

YELLOW = (255, 214, 0)
WHITE = (255, 255, 255)
CYAN = (60, 225, 255)
PINK = (255, 70, 200)
RED = (255, 60, 60)
PURPLE = (190, 70, 255)
GREEN = (80, 255, 120)


def _font(settings: MotionSettings, style: str, size: int) -> ImageFont.FreeTypeFont:
    path = settings.fonts_dir / FONTS.get(style, style)
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.truetype(str(settings.fonts_dir / "NotoSans-Bold.ttf"), size)


def _to_bgra(img: Image.Image) -> np.ndarray:
    arr = np.asarray(img.convert("RGBA")).copy()
    arr[..., :3] = arr[..., 2::-1]  # RGB -> BGR, alpha untouched
    return arr


def text_sprite(settings: MotionSettings, text: str, size: int = 120, style: str = "punch",
                fill=WHITE, stroke=(0, 0, 0), stroke_w: int | None = None,
                shadow: int = 10, glow: tuple | None = None, max_width: int | None = None,
                highlight: dict[str, tuple] | None = None, line_gap: float = 0.08,
                max_lines: int | None = None, shadow_a: int = 170, tracking: float = 0.0) -> np.ndarray:
    """Bold outlined text (multi-line, per-word colour) -> BGRA sprite.

    ``max_lines`` AUTO-FITS: the size shrinks (8% steps, down to 45%) until the text wraps
    into that many lines and no single word is wider than ``max_width``. Wide display fonts
    (Bungee) otherwise wrapped a 4-word hook onto 3 lines and collided with the next line.
    """
    probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))

    def word_w(w: str, font, sw: int) -> float:  # tracking = extra space between letters (x size)
        if not tracking:
            return probe.textbbox((0, 0), w, font=font, stroke_width=sw)[2]
        return sum(probe.textbbox((0, 0), ch, font=font)[2] for ch in w) + tracking * size * (len(w) - 1) + 2 * sw

    paras =[p.split() for p in text.split("\n")]  # a newline forces a line break (stacked titles)
    start = size
    while True:
        font = _font(settings, style, size)
        sw = stroke_w if stroke_w is not None else max(4, size // 11)
        lines: list[list[str]] = []
        widest = 0
        for para in paras:
            lines.append([])
            for w in para:
                sp = probe.textbbox((0, 0), " ", font=font)[2] + int(tracking * size * 3)
                width = sum(word_w(x, font, sw) for x in lines[-1] + [w]) + sp * len(lines[-1])
                widest = max(widest, word_w(w, font, sw))
                if max_width and lines[-1] and width > max_width:
                    lines.append([w])
                else:
                    lines[-1].append(w)
        fits = (not max_lines or len(lines) <= max_lines) and (not max_width or widest <= max_width)
        if fits or size <= start * 0.45:
            break
        size = int(size * 0.92)
    space = probe.textbbox((0, 0), " ", font=font)[2] + int(tracking * size * 3)  # word gap grows with tracking
    line_h = int(size * (1 + line_gap))
    widths = [int(sum(word_w(x, font, sw) for x in l) + space * max(0, len(l) - 1)) for l in lines]
    pad = sw + shadow + (24 if glow else 6)
    W = max(widths) + pad * 2
    H = line_h * len(lines) + pad * 2 + size // 5
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ds = ImageDraw.Draw(sh)
    for li, (line, lw) in enumerate(zip(lines, widths)):
        x = (W - lw) / 2 + sw
        y = pad + li * line_h
        for w in line:
            col = (highlight or {}).get(w.upper().strip(".,!?"), fill)
            cx = x
            for ch in ([w] if not tracking else list(w)):  # letter by letter when tracked
                ds.text((cx + shadow * 0.6, y + shadow), ch, font=font, fill=(0, 0, 0, shadow_a),
                        stroke_width=sw, stroke_fill=(0, 0, 0, shadow_a))
                d.text((cx, y), ch, font=font, fill=tuple(col) + (255,), stroke_width=sw,
                       stroke_fill=tuple(stroke) + (255,))
                cx += probe.textbbox((0, 0), ch, font=font)[2] + (tracking * size if tracking else 0)
            x += word_w(w, font, sw) + space
    if shadow:
        img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(shadow * (0.5 if sw else 1.2))))
    if glow:
        a = layer.split()[3].filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(14))
        g = Image.new("RGBA", (W, H), tuple(glow) + (0,))
        g.putalpha(a.point(lambda v: int(v * 0.85)))
        img = Image.alpha_composite(img, g)
    img = Image.alpha_composite(img, layer)
    return _to_bgra(img)


def card_path(settings: MotionSettings, slug: str, variant: str = "base") -> Path | None:
    order = {"evolution": [settings.evolutions_dir, settings.heroes_dir, settings.cards_dir],
             "hero": [settings.heroes_dir, settings.evolutions_dir, settings.cards_dir]}.get(
        variant, [settings.cards_dir, settings.evolutions_dir, settings.heroes_dir])
    for d in order:
        p = d / f"{slug}.png"
        if p.is_file():
            return p
    return None


def card_sprite(settings: MotionSettings, slug: str, height: int = 330, variant: str = "base",
                glow=(255, 255, 255)) -> np.ndarray | None:
    """Card art with a soft glow halo (the 'card pop' callout)."""
    p = card_path(settings, slug, variant)
    if p is None:
        return None
    card = Image.open(p).convert("RGBA")
    w = int(card.width * height / card.height)
    card = card.resize((w, height), Image.LANCZOS)
    pad = 40
    canvas = Image.new("RGBA", (w + pad * 2, height + pad * 2), (0, 0, 0, 0))
    a = Image.new("L", canvas.size, 0)
    a.paste(card.split()[3], (pad, pad))
    a = a.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.GaussianBlur(16))
    halo = Image.new("RGBA", canvas.size, tuple(glow) + (0,))
    halo.putalpha(a.point(lambda v: int(v * 0.9)))
    canvas = Image.alpha_composite(canvas, halo)
    canvas.alpha_composite(card, (pad, pad))
    return _to_bgra(canvas)


@lru_cache(maxsize=8)
def _cached_image(path: str, height: int) -> np.ndarray:
    img = Image.open(path).convert("RGBA")
    img = img.resize((int(img.width * height / img.height), height), Image.LANCZOS)
    return _to_bgra(img)


def image_sprite(path: Path, height: int) -> np.ndarray:
    return _cached_image(str(path), height)


def banner_sprite(settings: MotionSettings, text: str, color, width: int = 1180,
                  height: int = 170, size: int = 112, icon: np.ndarray | None = None) -> np.ndarray:
    """A slanted ribbon with outlined caps (Double Elixir / Overtime splash)."""
    img = Image.new("RGBA", (width, height + 30), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    slant = 60
    poly = [(slant, 10), (width, 10), (width - slant, height + 10), (0, height + 10)]
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon([(x + 10, y + 14) for x, y in poly], fill=(0, 0, 0, 150))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(6)))
    d = ImageDraw.Draw(img)
    d.polygon(poly, fill=tuple(color) + (245,), outline=(255, 255, 255, 255), width=8)
    # glossy top half
    gloss = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(gloss).polygon(
        [(slant, 18), (width - 8, 18), (width - slant / 2 - 8, height / 2), (slant / 2, height / 2)],
        fill=(255, 255, 255, 50))
    img = Image.alpha_composite(img, gloss)
    t = Image.fromarray(text_sprite(settings, text, size=size, shadow=0)[..., [2, 1, 0, 3]])
    img.alpha_composite(t, ((width - t.width) // 2, (height + 20 - t.height) // 2))
    out = _to_bgra(img)
    if icon is not None:
        h = min(icon.shape[0], height)
        ic = cv2.resize(icon, (int(icon.shape[1] * h / icon.shape[0]), h))
        blit(out, ic, 95, (height + 20) // 2)
    return out


def blit(frame: np.ndarray, sprite: np.ndarray, cx: float, cy: float, scale: float = 1.0,
         angle: float = 0.0, opacity: float = 1.0) -> None:
    """Alpha-composite a BGRA sprite centred at (cx, cy), transformed, in place."""
    if opacity <= 0.003 or scale <= 0.01 or sprite is None:
        return
    h, w = sprite.shape[:2]
    if abs(angle) > 0.05 or abs(scale - 1) > 0.002:
        diag = int(math.hypot(w, h) * scale) + 4
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
        m[0, 2] += diag / 2 - w / 2
        m[1, 2] += diag / 2 - h / 2
        spr = cv2.warpAffine(sprite, m, (diag, diag), flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    else:
        spr = sprite
    sh, sw = spr.shape[:2]
    x0, y0 = int(round(cx - sw / 2)), int(round(cy - sh / 2))
    fx0, fy0 = max(x0, 0), max(y0, 0)
    fx1, fy1 = min(x0 + sw, frame.shape[1]), min(y0 + sh, frame.shape[0])
    if fx0 >= fx1 or fy0 >= fy1:
        return
    sub = spr[fy0 - y0:fy1 - y0, fx0 - x0:fx1 - x0]
    alpha = np.ascontiguousarray(sub[..., 3])
    # only the opaque part: big clip/text sprites are mostly transparent
    bx, by, bw, bh = cv2.boundingRect(alpha)
    if bw == 0 or bh == 0:
        return
    sub, alpha = sub[by:by + bh, bx:bx + bw], alpha[by:by + bh, bx:bx + bw]
    fx0, fy0 = fx0 + bx, fy0 + by
    roi = frame[fy0:fy0 + bh, fx0:fx0 + bw]
    if opacity < 0.999:
        alpha = cv2.convertScaleAbs(alpha, alpha=opacity)
    # 8-bit SIMD blend (OpenCV): out = src*a/255 + dst*(255-a)/255, within 1 level of the float path
    a3 = cv2.merge([alpha, alpha, alpha])
    rgb = roi[..., :3]
    blended = cv2.add(cv2.multiply(np.ascontiguousarray(sub[..., :3]), a3, scale=1 / 255.0),
                      cv2.multiply(np.ascontiguousarray(rgb), cv2.bitwise_not(a3), scale=1 / 255.0))
    rgb[:] = blended
    if frame.shape[2] == 4:  # compositing onto a sprite: alpha = union
        roi[..., 3] = np.maximum(roi[..., 3], alpha)


def darken(frame: np.ndarray, amount: float, y0: int = 0, y1: int | None = None) -> None:
    if amount <= 0:
        return
    region = frame[y0:y1]
    region[:] = (region.astype(np.float32) * (1 - amount)).astype(np.uint8)


@lru_cache(maxsize=4)
def vignette_mask(w: int, h: int, strength: float) -> np.ndarray:
    y, x = np.ogrid[:h, :w]
    nx, ny = (x - w / 2) / (w / 2), (y - h / 2) / (h / 2)
    r = np.sqrt(nx * nx * 1.0 + ny * ny * 0.8)
    m = 1 - strength * np.clip((r - 0.55) / 0.75, 0, 1) ** 1.6
    return m.astype(np.float32)[..., None]


def tint_edges(frame: np.ndarray, color, amount: float) -> None:
    """Coloured vignette (red pulse for overtime)."""
    if amount <= 0.01:
        return
    h, w = frame.shape[:2]
    m = 1 - vignette_mask(w, h, 1.0)  # 0 centre -> 1 edges
    a = m * amount
    col = np.array(color[::-1], np.float32)
    frame[:] = (frame.astype(np.float32) * (1 - a) + col * a).astype(np.uint8)
