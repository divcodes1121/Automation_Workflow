"""Overlay layer: draws every active `Overlay` onto a canvas frame.

Each overlay kind is one function `draw_<kind>(frame, ov, local_t, sprites)`;
sprites are built lazily once per overlay and cached on the renderer.
Coordinates are canvas pixels (1080x1920 reference), times are seconds since
the overlay started.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from motion import easing, graphics
from motion.config import MotionSettings
from motion.timeline import Overlay

_OUT_S = 0.18  # standard exit time


def _chip(settings: MotionSettings, text: str, bg_bgr) -> np.ndarray:
    """Rounded translucent pill with white text (HUD element)."""
    txt = graphics.text_sprite(settings, text, size=54, style="punch", shadow=0, stroke_w=5)
    h, w = txt.shape[0] + 4, txt.shape[1] + 40
    pill = np.zeros((h, w, 4), np.uint8)
    cv2.rectangle(pill, (h // 2, 0), (w - h // 2, h - 1), (*bg_bgr, 200), -1)
    cv2.circle(pill, (h // 2, h // 2), h // 2 - 1, (*bg_bgr, 200), -1, cv2.LINE_AA)
    cv2.circle(pill, (w - h // 2, h // 2), h // 2 - 1, (*bg_bgr, 200), -1, cv2.LINE_AA)
    graphics.blit(pill, txt, w / 2, h / 2)
    return pill


def _exit(ov: Overlay, lt: float) -> float:
    """1 while visible, easing to 0 over the last _OUT_S seconds."""
    left = (ov.end - ov.start) - lt
    return easing.out_cubic(left / _OUT_S) if left < _OUT_S else 1.0


class OverlayRenderer:
    def __init__(self, settings: MotionSettings, width: int, height: int) -> None:
        self.s = settings
        self.w, self.h = width, height
        self._cache: dict[tuple, object] = {}

    def _sprite(self, key: tuple, build):
        if key not in self._cache:
            self._cache[key] = build()
        return self._cache[key]

    def prepare(self, overlays: list[Overlay], fps: int, log=print) -> None:
        """Render every `clip` overlay up front (cached by content), so a broken page fails
        before the frame loop instead of mid-render."""
        self._clip_fps = fps
        for i, ov in enumerate(overlays):
            if ov.kind == "clip":
                self._clip(i, ov, log)

    def _clip(self, i: int, ov: Overlay, log=print):
        from motion import clips

        k = ("clip", i)
        if k not in self._cache:
            fps = getattr(self, "_clip_fps", self.s.fps)
            folder = clips.ensure(ov.params, self.w, self.h, fps, ov.end - ov.start, self.s, log)
            self._cache[k] = clips.ClipFrames(folder)
        return self._cache[k]

    def draw(self, frame: np.ndarray, overlays: list[Overlay], t: float, total: float,
             src_t: float | None = None) -> None:
        self._src_t = src_t
        active = [(i, ov) for i, ov in enumerate(overlays) if ov.start <= t < ov.end]
        behind = [(i, ov) for i, ov in active if ov.params.get("behind")]
        if behind:  # CapCut "text behind subject": draw these, then paste the person back over them
            from motion import subject

            orig = frame.copy()
            mask = subject.cached_matte(self._cache.setdefault(("subject",), {}), orig, t)
            front = []
            for i, ov in behind:
                fn = getattr(self, f"_draw_{ov.kind}", None)
                if not fn:
                    continue
                if not mask.any():  # nobody in this frame: just draw it
                    front.append((i, ov))
                    continue
                layer = frame.copy()
                fn(layer, ov, t - ov.start, i, t, total)
                ink = cv2.absdiff(layer, frame).max(axis=2) > 12  # the word's own pixels
                if ink.any() and float((mask[ink] > 0.5).mean()) > 0.4:
                    front.append((i, ov))  # more than 40 % hidden = unreadable: keep it in front
                    continue
                frame[:] = layer
            frame[:] = subject.composite(orig, frame, mask)
            for i, ov in front:
                getattr(self, f"_draw_{ov.kind}")(frame, ov, t - ov.start, i, t, total)
        for i, ov in active:
            if ov.params.get("behind"):
                continue
            fn = getattr(self, f"_draw_{ov.kind}", None)
            if fn:
                fn(frame, ov, t - ov.start, i, t, total)

    def _draw_clock(self, frame, ov, lt, i, *_):
        """Match-clock chip driven by the analyzer's clock readings (source time)."""
        if self._src_t is None:
            return
        states = ov.params["states"]  # [[src_t, "M:SS", phase], ...] sorted
        best = None
        for st in states:
            if st[0] > self._src_t + 0.5:
                break
            best = st  # hold the last readable value through unreadable gaps
        if best is None:
            return
        ot = best[2] == "overtime"
        text = f"OT {best[1]}" if ot else best[1]
        spr = self._sprite(("clock", text), lambda: _chip(self.s, text, (40, 40, 220) if ot else (40, 30, 20)))
        graphics.blit(frame, spr, ov.params.get("x", 0.13) * self.w, ov.params.get("y", 0.05) * self.h,
                      1.0, 0, min(1, lt / 0.2) * _exit(ov, lt))

    # -- kinds --------------------------------------------------------------- #

    def _draw_clip(self, frame, ov, lt, i, *_):
        """A frame of an externally rendered clip (motion/clips.py), centred at (x, y).
        The clip owns its own entrance/exit; `opacity` and `scale` are plain multipliers."""
        p = ov.params
        spr = self._clip(i, ov).at(lt)
        graphics.blit(frame, spr, p.get("x", 0.5) * self.w, p.get("y", 0.5) * self.h,
                      p.get("scale", 1.0), p.get("angle", 0.0), p.get("opacity", 1.0))

    def _text_sprite(self, i: int, p: dict, text: str | None = None):
        text = text if text is not None else p["text"]
        return self._sprite(("text", i, text), lambda: graphics.text_sprite(
            self.s, text, size=p.get("size", 120), style=p.get("style", "punch"),
            fill=tuple(p.get("color", graphics.WHITE)), glow=tuple(p["glow"]) if p.get("glow") else None,
            max_width=p.get("max_width", 940), max_lines=p.get("max_lines", 2),
            highlight={k: tuple(v) for k, v in p.get("highlight", {}).items()},
            stroke_w=p.get("stroke"), shadow=p.get("shadow", 10), shadow_a=p.get("shadow_alpha", 170),
            tracking=p.get("tracking", 0.0)))

    def _draw_text(self, frame, ov, lt, i, *_):
        p = ov.params
        x = p.get("x", 0.5) * self.w
        y = p.get("y", 0.25) * self.h
        angle = p.get("angle", 0.0)
        anim = p.get("anim", "pop")
        out = _exit(ov, lt)
        if anim == "fade":  # calm vlog captions: fade + a small rise, no pop
            spr = self._text_sprite(i, p)
            k = easing.out_cubic(min(1.0, lt / 0.35))
            graphics.blit(frame, spr, x, y + (1 - k) * 18, 1.0, angle, k * out)
            return
        if anim == "karaoke":  # whole phrase on screen, the word being spoken lights up
            words = p["text"].split()
            wt = p.get("word_times") or [0.0] * len(words)
            n = max(0, sum(1 for w in wt if w <= lt + 0.02) - 1)
            key = words[n].upper().strip(".,!?;:") if words else ""
            spr = self._sprite(("karaoke", i, n), lambda: graphics.text_sprite(
                self.s, p["text"], size=p.get("size", 92), style=p.get("style", "punch"),
                fill=tuple(p.get("color", graphics.WHITE)), max_width=p.get("max_width", 940),
                max_lines=p.get("max_lines", 2), highlight={key: tuple(p.get("accent", graphics.YELLOW))}))
            since = lt - (wt[n] if wt else 0.0)
            pop = 1 + 0.06 * (1 - easing.out_cubic(min(1.0, since / 0.12)))
            k_in = easing.out_back(min(1.0, lt / 0.16))
            graphics.blit(frame, spr, x, y, max(0.01, k_in) * pop, angle, min(1.0, lt / 0.06) * out)
            return
        if anim == "words":
            words = p["text"].split()
            wt = p.get("word_times")  # spoken-word onsets from the voice-over
            if wt and len(wt) == len(words):
                n = sum(1 for w in wt if w <= lt + 0.02)
                if n == 0:
                    return
                since = lt - wt[n - 1]
            else:
                stagger = p.get("stagger", 0.16)
                n = min(len(words), int(lt / stagger) + 1)
                since = lt - (n - 1) * stagger
            spr = self._text_sprite(i, p, " ".join(words[:n]))
            scale = 1 + 0.12 * (1 - easing.out_cubic(since / 0.12))
            graphics.blit(frame, spr, x, y, scale * (0.9 + 0.1 * out), angle, out)
            return
        spr = self._text_sprite(i, p)
        if anim == "slam":
            k = easing.out_expo(lt / 0.22)
            scale = easing.lerp(2.4, 1.0, k)
            graphics.blit(frame, spr, x, y, scale * (0.85 + 0.15 * out), angle, min(1, lt / 0.08) * out)
        elif anim == "rise":
            k = easing.out_back(lt / 0.35)
            graphics.blit(frame, spr, x, y + (1 - k) * 160, 1.0, angle, min(1, lt / 0.15) * out)
        elif anim == "slide":  # lyric word: slides in from its side and settles (kinetic lyric edits)
            k = easing.out_cubic(min(1.0, lt / 0.14))
            d = -1 if p.get("from", "left") == "left" else 1
            graphics.blit(frame, spr, x + d * (1 - k) * 0.22 * self.w, y, 1.0, angle, min(1, lt / 0.06) * out)
        else:  # pop
            k = easing.spring(lt, 260, 13)
            graphics.blit(frame, spr, x, y, max(0.0, k) * (0.8 + 0.2 * out), angle * k, out)

    def _draw_card(self, frame, ov, lt, i, *_):
        p = ov.params
        spr = self._sprite(("card", i), lambda: graphics.card_sprite(
            self.s, p["slug"], p.get("height", 330), p.get("variant", "base"),
            tuple(p.get("glow", graphics.WHITE))))
        if spr is None:
            return
        side = p.get("side", "left")
        tx = p.get("x", 0.21 if side == "left" else 0.79) * self.w
        ty = p.get("y", 0.70) * self.h
        k = easing.spring(lt, 190, 15)
        start_x = -260 if side == "left" else self.w + 260
        x = easing.lerp(start_x, tx, k)
        wobble = 9 * math.sin(lt * 9) * math.exp(-lt * 3)
        out = _exit(ov, lt)
        base_angle = -7 if side == "left" else 7
        graphics.blit(frame, spr, x, ty, 0.75 + 0.25 * out, base_angle + wobble, out)
        if p.get("label"):
            lab = self._text_sprite(i, {"text": p["label"], "size": p.get("label_size", 78),
                                        "style": p.get("label_style", "punch"),
                                        "color": p.get("label_color", graphics.YELLOW),
                                        "max_width": p.get("label_max_width", 940)}, p["label"])
            lk = easing.spring(lt - 0.12, 240, 14)
            half = lab.shape[1] / 2 + 16  # keep the whole label on screen
            lx = min(max(tx, half), self.w - half)
            graphics.blit(frame, lab, lx, ty + spr.shape[0] / 2 + 10, max(0, lk), base_angle * 0.4, out)

    def _draw_deck(self, frame, ov, lt, i, *_):
        p = ov.params
        out = _exit(ov, lt)
        fade = min(1.0, lt / 0.2) * out
        if fade > 0.02:  # defocus the game behind the reveal (also hides replay UI)
            small = cv2.resize(frame, (self.w // 12, self.h // 12), interpolation=cv2.INTER_AREA)
            blurred = cv2.resize(cv2.GaussianBlur(small, (5, 5), 0), (self.w, self.h),
                                 interpolation=cv2.INTER_LINEAR)
            frame[:] = cv2.addWeighted(blurred, fade, frame, 1 - fade, 0)
        graphics.darken(frame, 0.5 * fade)
        title = self._text_sprite(i, {"text": p.get("title", "MY DECK"), "size": 104,
                                      "color": p.get("color", graphics.YELLOW),
                                      "style": p.get("style", "punch")}, p.get("title", "MY DECK"))
        tk = easing.spring(lt, 220, 14)
        graphics.blit(frame, title, self.w / 2, 0.245 * self.h, tk * (0.85 + 0.15 * out), -3, out)
        cards = p.get("cards", [])[:8]
        cw, ch = 220, 270
        variants = p.get("variants") or ["base"] * len(cards)
        for j, slug in enumerate(cards):
            var = variants[j] if j < len(variants) else "base"
            spr = self._sprite(("deckcard", slug, var), lambda s=slug, v=var: graphics.card_sprite(
                self.s, s, ch, v, glow=(255, 230, 120)))
            if spr is None:
                continue
            row, col = divmod(j, 4)
            cx = self.w / 2 + (col - 1.5) * (cw + 18)
            cy = 0.39 * self.h + row * (ch + 26)
            k = easing.spring(lt - 0.12 - j * 0.06, 230, 13)
            graphics.blit(frame, spr, cx, cy + (1 - min(k, 1)) * 60, max(0, k) * (0.9 + 0.1 * out), 0, out)
        if p.get("subtitle"):
            sub = self._text_sprite(i, {"text": p["subtitle"], "size": 70, "color": graphics.WHITE},
                                    p["subtitle"])
            sk = easing.spring(lt - 0.7, 220, 14)
            graphics.blit(frame, sub, self.w / 2, 0.39 * self.h + 2 * (ch + 26) + 30, max(0, sk), 0, out)

    def _draw_banner(self, frame, ov, lt, i, *_):
        p = ov.params
        icon = None
        if p.get("icon"):
            icon = graphics.image_sprite(self.s.assets / p["icon"], 120)
        spr = self._sprite(("banner", i), lambda: graphics.banner_sprite(
            self.s, p["text"], tuple(p.get("color", graphics.PURPLE)), icon=icon))
        dur = ov.end - ov.start
        k_in = easing.spring(lt, 200, 16)
        k_out = easing.in_expo((lt - (dur - 0.25)) / 0.25) if lt > dur - 0.25 else 0.0
        x = easing.lerp(-self.w * 0.7, self.w / 2, k_in) + k_out * self.w * 1.2
        graphics.blit(frame, spr, x, p.get("y", 0.30) * self.h, 0.92, -4)

    def _draw_defocus(self, frame, ov, lt, i, *_):
        """Blur + darken the game behind a title card (also hides replay UI)."""
        k = ov.params.get("amount", 0.8) * min(1.0, lt / 0.15) * _exit(ov, lt)
        if k < 0.02:
            return
        small = cv2.resize(frame, (self.w // 12, self.h // 12), interpolation=cv2.INTER_AREA)
        blurred = cv2.resize(cv2.GaussianBlur(small, (5, 5), 0), (self.w, self.h), interpolation=cv2.INTER_LINEAR)
        frame[:] = cv2.addWeighted(blurred, k, frame, 1 - k, 0)
        graphics.darken(frame, 0.45 * k)

    def _draw_letterbox(self, frame, ov, lt, i, *_):
        size = ov.params.get("size", 170)
        dur = ov.end - ov.start
        k = min(easing.out_cubic(lt / 0.25), easing.out_cubic((dur - lt) / 0.25))
        bar = int(size * k)
        if bar > 0:
            frame[:bar] = 0
            frame[-bar:] = 0

    def _draw_progress(self, frame, ov, lt, i, t, total):
        h = ov.params.get("height", 9)
        w = int(self.w * min(1.0, t / max(total, 1e-6)))
        frame[:h] = (frame[:h].astype(np.float32) * 0.45).astype(np.uint8)
        if w > 0:
            frame[:h, :w] = (0, 214, 255)  # BGR yellow
            frame[h - 2:h, :w] = (0, 150, 220)

    def _draw_tag(self, frame, ov, lt, i, *_):
        p = ov.params
        spr = self._sprite(("tag", i), lambda: graphics.text_sprite(
            self.s, p["text"], size=p.get("size", 64), style=p.get("style", "punch"),
            fill=tuple(p.get("color", graphics.WHITE)), shadow=4))
        blink = 0.75 + 0.25 * math.sin(lt * 12)
        k = easing.out_back(lt / 0.2)
        graphics.blit(frame, spr, p.get("x", 0.5) * self.w, p.get("y", 0.12) * self.h, k,
                      p.get("angle", 0), blink * _exit(ov, lt))

    # -- long-form broadcast kinds (motion/broadcast.py) ---------------------- #

    def _hud(self, ov):
        from motion.broadcast import HudState

        key = ("hud", id(ov.params.get("analysis_ref")) if ov.params.get("analysis_ref") else ov.params["analysis"])
        if key not in self._cache:
            import json
            from pathlib import Path

            self._cache[key] = HudState(json.loads(Path(ov.params["analysis"]).read_text(encoding="utf-8")))
        return self._cache[key]

    def _draw_hud(self, frame, ov, lt, i, *_):
        """Scoreboard + elixir + play feed, all from analyzer state at the source time."""
        from motion import broadcast as B

        if self._src_t is None:
            return
        hud = self._hud(ov)
        B.draw_scoreboard(self, frame, hud, self._src_t, self._cache)
        B.draw_elixir(self, frame, hud, self._src_t, self._cache)
        B.draw_feed(self, frame, hud, self._src_t, self._cache)

    def _draw_replay(self, frame, ov, lt, i, *_):
        from motion import broadcast as B

        B.draw_replay_bug(self, frame, lt, self._cache)

    def _draw_pause(self, frame, ov, lt, i, *_):
        from motion import broadcast as B

        B.draw_pause(self, frame, lt, self._cache)

    def _draw_titlecard(self, frame, ov, lt, i, *_):
        from motion import broadcast as B

        B.draw_title_card(self, frame, ov, lt, self._cache)

    def _draw_stats(self, frame, ov, lt, i, *_):
        from motion import broadcast as B

        B.draw_stats(self, frame, ov, lt, self._cache)

    def _draw_vignette(self, frame, ov, lt, i, *_):
        p = ov.params
        pulse = 0.5 + 0.5 * math.sin(lt * p.get("rate", 6.0))
        amount = p.get("amount", 0.45) * (0.55 + 0.45 * pulse) * min(1, lt / 0.3) * _exit(ov, lt)
        graphics.tint_edges(frame, tuple(p.get("color", graphics.RED)), amount)
