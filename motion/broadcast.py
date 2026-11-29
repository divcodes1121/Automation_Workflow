"""Broadcast HUD for long-form: designed background + live data overlays.

Layout (1920x1080): gameplay in a centre panel; LEFT panel = deck + match label,
RIGHT panel = scoreboard (clock + phase), elixir bars for both players and a
feed of the player's card plays. Everything on the right is driven by the
analyzer's per-second match state and play events (source time), so the HUD is
data, not decoration - and it never shows anything the analyzer did not read.
"""

from __future__ import annotations

import bisect
import math

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from motion import easing, graphics
from motion.config import MotionSettings

W, H = 1920, 1080
PANEL = [580, 0, 760, 1080]          # x, y, w, h of the gameplay panel
LEFT_X, RIGHT_X = 40, 1380           # side-panel content origins
SIDE_W = 500


def build_background(settings: MotionSettings, deck: list[str], deck_name: str, match_label: str,
                     dest, variants: list[str] | None = None) -> str:
    """Static broadcast background (rendered once per match chunk)."""
    k = np.linspace(0, 1, H, dtype=np.float32)[:, None]  # vertical navy -> indigo gradient
    grad = np.stack([12 + 14 * k, 16 + 6 * k, 34 + 30 * k], axis=-1) * np.ones((1, W, 1), np.float32)
    img = Image.fromarray(grad.astype(np.uint8), "RGB")
    d = ImageDraw.Draw(img)
    for i in range(-H, W, 46):  # subtle diagonal pinstripes
        d.line([(i, 0), (i + H, H)], fill=(22, 28, 58), width=2)
    # panel frames
    for x0 in (20, 1360):
        d.rounded_rectangle([x0, 20, x0 + 540, H - 20], radius=28, fill=(18, 24, 50), outline=(70, 90, 170), width=3)
    d.rectangle([PANEL[0] - 6, 0, PANEL[0] + PANEL[2] + 5, H], fill=(255, 196, 0))  # gold frame around gameplay
    # left: match label + deck name + deck grid
    lab = Image.fromarray(graphics.text_sprite(settings, match_label, size=84, fill=(graphics.YELLOW))[..., [2, 1, 0, 3]])
    img.paste(lab, (290 - lab.width // 2, 50), lab)
    name = Image.fromarray(graphics.text_sprite(settings, deck_name, size=54, fill=(graphics.WHITE),
                                                max_width=500)[..., [2, 1, 0, 3]])
    img.paste(name, (290 - name.width // 2, 165), name)
    cw, ch = 118, 142
    for j, slug in enumerate(deck[:8]):
        var = (variants or [])[j] if variants and j < len(variants) else "base"
        spr = graphics.card_sprite(settings, slug, ch, var, glow=(255, 220, 120))
        if spr is None:
            continue
        c = Image.fromarray(spr[..., [2, 1, 0, 3]])
        row, col = divmod(j, 4)
        cx = 290 + (col - 1.5) * (cw + 6)
        cy = 380 + row * (ch + 40)
        img.paste(c, (int(cx - c.width / 2), int(cy - c.height / 2)), c)
    # right: section headers
    for text, y in (("MATCH CLOCK", 52), ("ELIXIR", 330), ("CARDS PLAYED", 540)):
        hdr = Image.fromarray(graphics.text_sprite(settings, text, size=40, fill=((150, 170, 255)), shadow=0,
                                                   stroke_w=4)[..., [2, 1, 0, 3]])
        img.paste(hdr, (1630 - hdr.width // 2, y), hdr)
    img.save(dest)
    return str(dest)


def color_fix(c):
    return tuple(c)


class HudState:
    """Fast lookup of analyzer state at a source time."""

    def __init__(self, analysis: dict) -> None:
        st = [s for s in analysis.get("match_states") or []]
        self.times = [float(s["timestamp_seconds"]) for s in st]
        self.states = st
        # feed = verified deck cards only: a one-frame misread (e.g. a stray "skeleton-barrel"
        # play) must never be listed as something the player did
        deck = (analysis.get("player_deck") or {}).get("cards", [])
        trusted = {c["slug"] for c in deck if not c.get("needs_review")}
        ev = [e for e in analysis.get("events", []) if e.get("card") in trusted]
        self.ev_times = [float(e["timestamp_seconds"]) for e in ev]
        self.events = ev

    def state(self, t: float) -> dict:
        if not self.times:
            return {}
        i = max(0, bisect.bisect_right(self.times, t) - 1)
        return self.states[i]

    def last_clock(self, t: float) -> tuple[str | None, str | None]:
        """Most recent CONFIDENT clock reading at or before t (holds through gaps)."""
        i = bisect.bisect_right(self.times, t) - 1
        while i >= 0:
            s = self.states[i]
            if s.get("time_remaining") and (s.get("timer_confidence") or 0) >= 0.5:
                return s["time_remaining"], s.get("phase")
            i -= 1
        return None, None

    def plays_before(self, t: float, n: int) -> list[dict]:
        i = bisect.bisect_right(self.ev_times, t)
        return self.events[max(0, i - n):i][::-1]


def draw_scoreboard(r, frame, hud: HudState, src_t: float, cache: dict) -> None:
    clock, phase = hud.last_clock(src_t)
    st = hud.state(src_t)
    mult = st.get("elixir_multiplier")
    label = ("OVERTIME" if phase == "overtime" else "DOUBLE ELIXIR" if mult == 2 else "REGULATION") if clock else ""
    color = graphics.RED if phase == "overtime" else (200, 110, 255) if mult == 2 else graphics.WHITE
    if clock:
        key = ("sb", clock, phase)
        if key not in cache:
            cache[key] = graphics.text_sprite(r.s, clock, size=170, fill=color, glow=(255, 60, 60) if phase == "overtime" else None)
        graphics.blit(frame, cache[key], 1630, 190)
    if label:
        key = ("sbl", label)
        if key not in cache:
            cache[key] = graphics.text_sprite(r.s, label, size=46, fill=color, shadow=0, stroke_w=5)
        graphics.blit(frame, cache[key], 1630, 285)


def _bar(frame, x, y, w, h, value, color, label_spr):
    seg = w / 10
    for k in range(10):
        x0 = int(x + k * seg + 3)
        x1 = int(x + (k + 1) * seg - 3)
        filled = value is not None and k < value
        col = color if filled else (60, 50, 70)
        cv2.rectangle(frame, (x0, y), (x1, y + h), col, -1)
    graphics.blit(frame, label_spr, x - 58, y + h // 2)


def draw_elixir(r, frame, hud: HudState, src_t: float, cache: dict) -> None:
    st = hud.state(src_t)
    for i, (who, key, col) in enumerate((("YOU", "player_elixir", (230, 80, 230)),
                                         ("OPP", "opponent_elixir", (90, 90, 235)))):
        lk = ("elx", who)
        if lk not in cache:
            cache[lk] = graphics.text_sprite(r.s, who, size=40, fill=graphics.WHITE, shadow=0, stroke_w=4)
        _bar(frame, 1460, 400 + i * 70, 400, 40, st.get(key), col, cache[lk])


def draw_feed(r, frame, hud: HudState, src_t: float, cache: dict) -> None:
    plays = hud.plays_before(src_t, 4)
    for row, e in enumerate(plays):
        y = 640 + row * 105
        age = src_t - float(e["timestamp_seconds"])
        slide = easing.out_cubic(min(1.0, age / 0.35)) if row == 0 else 1.0
        x = 1440 + (1 - slide) * 300
        alpha = 1.0 if row < 3 else 0.55
        ck = ("fc", e["card"], e.get("variant", "base"))
        if ck not in cache:
            cache[ck] = graphics.card_sprite(r.s, e["card"], 88, e.get("variant", "base"), glow=(255, 255, 255))
        if cache[ck] is not None:
            graphics.blit(frame, cache[ck], x + 40, y, 1.0, 0, alpha)
        nk = ("fn", e["card"], e.get("variant", "base"))
        if nk not in cache:
            name = e["card"].replace("-", " ").upper()
            if e.get("variant") == "evolution":
                name = "EVO " + name
            elif e.get("variant") == "hero":
                name = "HERO " + name
            cache[nk] = graphics.text_sprite(r.s, name, size=40, fill=graphics.WHITE, shadow=0, stroke_w=4, max_width=330)
        graphics.blit(frame, cache[nk], x + 100 + cache[nk].shape[1] / 2, y, 1.0, 0, alpha)


def draw_replay_bug(r, frame, lt: float, cache: dict) -> None:
    """Blinking REC dot + REPLAY, top-left corner of whatever canvas we are on."""
    h, w = frame.shape[:2]
    x, y = int(0.06 * w), int(0.035 * h)
    if math.sin(lt * 8) > -0.3:
        cv2.circle(frame, (x, y), 18, (40, 40, 235), -1, cv2.LINE_AA)
    if "rp" not in cache:
        cache["rp"] = graphics.text_sprite(r.s, "REPLAY", size=66, fill=graphics.WHITE, shadow=4)
    graphics.blit(frame, cache["rp"], x + 34 + cache["rp"].shape[1] / 2, y)


def draw_pause(r, frame, lt: float, cache: dict) -> None:
    """Pause: soft dim + two white bars popping in at the centre (the 'wait, look' beat)."""
    h, w = frame.shape[:2]
    graphics.darken(frame, 0.28 * min(1.0, lt / 0.12))
    k = max(0.0, easing.spring(lt, 300, 14))
    bw, bh, gap = int(52 * k), int(170 * k), int(44 * k)
    cx, cy = w // 2, int(h * 0.42)
    if bw > 2:
        for dx in (-gap - bw, gap):
            cv2.rectangle(frame, (cx + dx, cy - bh // 2), (cx + dx + bw, cy + bh // 2), (255, 255, 255), -1,
                          cv2.LINE_AA)
    if "ps" not in cache:
        cache["ps"] = graphics.text_sprite(r.s, "PAUSED", size=70, fill=graphics.WHITE, shadow=4)
    graphics.blit(frame, cache["ps"], cx, cy + 150, k)


def draw_title_card(r, frame, ov, lt: float, cache: dict) -> None:
    """Match title ON the gameplay: blur + dim, big label, sub line, deck in slot order."""
    p = ov.params
    h, w = frame.shape[:2]
    dur = ov.end - ov.start
    out = easing.out_cubic(min(1.0, (dur - lt) / 0.3))
    k = min(1.0, lt / 0.25) * out
    if k > 0.02:
        small = cv2.resize(frame, (w // 16, h // 16), interpolation=cv2.INTER_AREA)
        blurred = cv2.resize(cv2.GaussianBlur(small, (5, 5), 0), (w, h), interpolation=cv2.INTER_LINEAR)
        frame[:] = cv2.addWeighted(blurred, 0.85 * k, frame, 1 - 0.85 * k, 0)
        graphics.darken(frame, 0.5 * k)
    key = ("tc", p["title"])
    if key not in cache:
        cache[key] = graphics.text_sprite(r.s, p["title"], size=220, fill=tuple(p.get("color", graphics.YELLOW)),
                                          glow=(255, 190, 0), max_width=int(w * 0.95))
    s = easing.spring(lt - 0.05, 210, 13)
    graphics.blit(frame, cache[key], w / 2, h * 0.27, max(0.0, s) * (0.9 + 0.1 * out), -3, out)
    if p.get("subtitle"):
        sk = ("ts", p["subtitle"])
        if sk not in cache:
            cache[sk] = graphics.text_sprite(r.s, p["subtitle"], size=70, fill=graphics.WHITE, max_width=int(w * 0.9))
        s2 = easing.spring(lt - 0.3, 220, 14)
        graphics.blit(frame, cache[sk], w / 2, h * 0.37, max(0.0, s2), 0, out)
    tvars = p.get("variants") or []
    cards = p.get("cards", [])[:8]
    per_row = 8 if w >= 1400 else 4  # portrait canvas: two rows of four, like the in-game deck
    ch = 150 if per_row == 8 else 230
    step = ch * 0.86
    for j, slug in enumerate(cards):
        var = tvars[j] if j < len(tvars) else "base"
        ck = ("tcc", slug, var, ch)
        if ck not in cache:
            cache[ck] = graphics.card_sprite(r.s, slug, ch, var, glow=(255, 220, 120))
        if cache[ck] is None:
            continue
        row, col = divmod(j, per_row)
        sj = easing.spring(lt - 0.45 - 0.05 * j, 240, 14)
        graphics.blit(frame, cache[ck], w / 2 + (col - (per_row - 1) / 2) * step,
                      h * 0.5 + row * (ch + 30), max(0.0, sj), 0, out)


def draw_stats(r, frame, ov, lt: float, cache: dict) -> None:
    """Outro recap ON the final screen: title + label/value rows + call to action."""
    p = ov.params
    h, w = frame.shape[:2]
    out = easing.out_cubic(min(1.0, (ov.end - ov.start - lt) / 0.4))
    graphics.darken(frame, 0.6 * min(1.0, lt / 0.3) * out)
    key = ("st", p["title"])
    if key not in cache:
        cache[key] = graphics.text_sprite(r.s, p["title"], size=140, fill=graphics.YELLOW, glow=(255, 190, 0),
                                          max_width=int(w * 0.95))
    graphics.blit(frame, cache[key], w / 2, h * 0.2, max(0.0, easing.spring(lt, 210, 13)), -2, out)
    for i, (label, value) in enumerate(p.get("rows", [])):
        rk = ("sr", label, value)
        if rk not in cache:
            cache[rk] = graphics.text_sprite(r.s, f"{label}: {value}", size=68, fill=graphics.WHITE,
                                             max_width=int(w * 0.92), highlight={str(value).upper(): graphics.YELLOW})
        s = easing.spring(lt - 0.4 - 0.18 * i, 230, 14)
        graphics.blit(frame, cache[rk], w / 2, h * 0.34 + i * h * 0.07, max(0.0, s), 0, out)
    if p.get("cta"):
        ck = ("cta", p["cta"])
        if ck not in cache:
            cache[ck] = graphics.text_sprite(r.s, p["cta"], size=96, fill=graphics.RED, glow=(255, 60, 60),
                                             max_width=int(w * 0.95))
        pulse = 1 + 0.04 * math.sin(lt * 6)
        graphics.blit(frame, cache[ck], w / 2, h * 0.7, max(0.0, easing.spring(lt - 1.2, 200, 12)) * pulse, -2, out)
