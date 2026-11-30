"""Content library + context-aware picker.

All creative variety lives in JSON next to this file (captions, voice lines, text
styles, transitions, SFX, narrator profiles); code never hard-codes a caption.
`Picker` chooses per moment:
  * only templates whose placeholders can be filled from REAL facts,
  * never the same item twice in one video,
  * a per-video seeded rotation, so two shorts of the same deck differ,
  * optional energy matching for transitions (calm vs hard).
"""

from __future__ import annotations

import glob
import json
import re
import zlib
from functools import lru_cache
from pathlib import Path

import numpy as np

_DIR = Path(__file__).resolve().parent
_FIELD = re.compile(r"{(\w+)}")


def _merge(base, extra):
    """User content EXTENDS the library: lists append, dicts merge (user keys win), '_' keys ignored."""
    for k, v in extra.items():
        if k.startswith("_"):
            continue
        if isinstance(v, list) and isinstance(base.get(k), list):
            base[k] = base[k] + [x for x in v if x not in base[k]]
        elif isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v


@lru_cache(maxsize=None)
def load(name: str) -> dict:
    """A library file + everything in motion/library/user/<name>/*.json merged on top.

    Drop new captions, voice lines, effect presets, transitions or styles there - no code
    change, no rebuild. Effects' by-context index is rebuilt so user presets are usable.
    """
    data = json.loads((_DIR / f"{name}.json").read_text(encoding="utf-8"))
    user = _DIR / "user" / name
    if user.is_dir():
        for f in sorted(user.glob("*.json")):
            _merge(data, json.loads(f.read_text(encoding="utf-8")))
        if name == "effects":
            idx: dict[str, list[str]] = {}
            for pname, pre in data["presets"].items():
                for c in pre.get("contexts", []):
                    idx.setdefault(c, []).append(pname)
            data["by_context"] = idx
    return data


def _fill(text: str, facts: dict) -> str | None:
    keys = _FIELD.findall(text)
    if any(facts.get(k) in (None, "") for k in keys):
        return None
    return _FIELD.sub(lambda m: str(facts[m.group(1)]), text)


class Picker:
    def __init__(self, seed_text: str, assets_dir: Path, turbo: bool = False,
                 shared: set[str] | None = None, template: dict | None = None) -> None:
        # a TEMPLATE narrows every choice to its own palette (fonts, colours, animations,
        # transition families, effects per context) - that is what keeps an edit coherent
        self.template = template
        self.seed = zlib.crc32(seed_text.encode())
        self.assets = assets_dir
        self.turbo = turbo
        # `shared` = hooks already used by OTHER videos in the same batch (session-wide variety)
        self.used: set[str] = set(shared or ())
        self.shared = shared
        self._count: dict[str, int] = {}
        self._last: dict[str, str | None] = {}
        self._fam_count: dict[str, dict] = {}

    @staticmethod
    def _family(item) -> str | None:
        """Variety unit: 'squeeze' for any squeeze, 'bloom' for any bloom preset, ..."""
        if isinstance(item, dict):
            return (item.get("params") or {}).get("mix") or item.get("kind")
        if isinstance(item, str) and "_" in item and item.islower():
            return item.split("_")[0]
        return None

    def _rotate(self, key: str, items: list):
        """Per-video SHUFFLED order (picks spread over the whole pool - the library groups
        families together, so a plain rotation clustered them), never the same item twice
        in a video, and never the same family twice in a row."""
        if not items:
            return None
        n = self._count.get(key, 0)
        self._count[key] = n + 1
        rng = np.random.default_rng((self.seed + zlib.crc32(key.encode())) & 0xFFFFFFFF)
        order = [items[i] for i in rng.permutation(len(items))]
        fresh = [i for i in order if json.dumps(i) not in self.used] or order
        last = self._last.get(key)
        fams = self._fam_count.setdefault(key, {})
        # never the same family back-to-back, and at most twice per video (if the pool allows)
        varied = ([i for i in fresh if self._family(i) != last and fams.get(self._family(i), 0) < 2]
                  or [i for i in fresh if last is None or self._family(i) != last] or fresh)
        pick = varied[0]
        self.used.add(json.dumps(pick))
        fam = self._family(pick)
        self._last[key] = fam
        fams[fam] = fams.get(fam, 0) + 1
        return pick

    def caption(self, tag: str, facts: dict) -> str | list | None:
        pick = self._caption(tag, facts)
        if self.shared is not None and tag.startswith("hook") and pick is not None:
            self.shared.add(json.dumps(pick))
        return pick

    def _caption(self, tag: str, facts: dict) -> str | list | None:
        lib = load("captions")
        pool = list(lib.get(tag, []))
        gram = lib.get(f"{tag}@grammar")
        if gram:  # hook grammar: every top x every bottom fragment (distinct pairs only)
            pool += [[t, b] for t in gram["top"] for b in gram["bottom"] if t != b and [t, b] not in pool]
        filled = []
        for item in pool:
            if isinstance(item, list):
                parts = [_fill(x, facts) for x in item]
                if all(p is not None for p in parts):
                    filled.append(parts)
            else:
                f = _fill(item, facts)
                if f is not None:
                    filled.append(f)
        return self._rotate(f"cap:{tag}", filled)

    def line(self, tag: str, facts: dict) -> tuple[str, str] | None:
        pool = []
        for text, emotion in load("lines").get(tag, []):
            if "[" in text and not self.turbo:
                continue  # paralinguistic tags only mean something to Turbo
            f = _fill(text, facts)
            if f is not None:
                pool.append((f, emotion))
        pick = self._rotate(f"line:{tag}", pool)
        return tuple(pick) if pick else None

    def font(self) -> str:
        t = self.template
        return self._rotate("tpl:font", t["fonts"]) if t else "punch"

    def color(self, i: int = 0) -> tuple:
        """Template palette colour (0 = primary, 1 = secondary ...); default yellow/white."""
        if self.template:
            pal = self.template["palette"]
            return tuple(pal[i % len(pal)])
        return ((255, 214, 0), (255, 255, 255), (60, 225, 255))[i % 3]

    def style(self, tag: str) -> dict:
        lib = load("styles")
        if self.template:  # theme typography: its fonts, palette and animations only
            t = self.template
            st = {"style": self._rotate("tpl:sfont", t["fonts"]),
                  "color": list(self._rotate("tpl:scol", [list(c) for c in t["palette"]])),
                  "anim": self._rotate("tpl:sanim", t["anims"]),
                  "angle": self._rotate("tpl:sang", [-5, -3, 3, -6, 4])}
            if t.get("glow"):
                st["glow"] = st["color"]
            return st
        names = lib["by_tag"].get(tag, lib["by_tag"]["default"])
        name = self._rotate(f"style:{tag}", names)
        return dict(lib["styles"][name])

    def transition(self, energy: str = "hard") -> dict:
        """Any of the library's transitions for this energy: single-shot halves AND two-frame
        mixes. Returns {kind, dur, direction, sfx, params} (params = mix preset for kind 'mix')."""
        lib = load("transitions")
        pool = [dict(v, params={}) for v in lib["variants"] if v["energy"] == energy]
        pool += [{"kind": "mix", "dur": m["dur"] / 2, "direction": "", "sfx": m["sfx"], "energy": m["energy"],
                  "params": {"mix": m["mix"], "params": m["params"]}}
                 for m in lib.get("mix", []) if m["energy"] == energy]
        if self.template:  # the THEME's families define the vibe (both energies)
            fams = set(self.template["transitions"])
            allp = [dict(v, params={}) for v in lib["variants"]]
            allp += [{"kind": "mix", "dur": m["dur"] / 2, "direction": "", "sfx": m["sfx"],
                      "energy": m["energy"], "params": {"mix": m["mix"], "params": m["params"]}}
                     for m in lib.get("mix", [])]
            pool = [t for t in allp if self._family(t) in fams] or pool
            return dict(self._rotate("tr:theme", pool))
        return dict(self._rotate(f"tr:{energy}", pool))

    def effect(self, context: str) -> str | None:
        """An effect preset name for a context (impact, slowmo, pause, rewind, replay, speed,
        overtime, finish, hook, intro, look, stylized) - rotated, not repeated within a video."""
        lib = load("effects")
        names = lib["by_context"].get(context, [])
        if self.template:
            if context == "look":
                return "look_" + self.template["look"]
            pats = self.template["fx"].get(context)
            if pats and pats != ["*"]:  # the theme's explicit picks override context tags
                from motion.templates import matches

                chosen = [n for n in lib["presets"] if matches(n, pats)]
                names = chosen or names
        pick = self._rotate(f"fx:{context}", names) if names else None
        if context == "look" and self.shared is not None and pick:  # one look per video in a batch
            self.shared.add(json.dumps(pick))
        return pick

    def sound(self, role: str) -> tuple[str, dict]:
        """(synth name | absolute file path, params) for a sound role."""
        spec = load("sfx")["roles"].get(role, {})
        opts: list = [["synth", s[0], s[1]] for s in spec.get("synth", [])]
        for g in spec.get("files", []):
            opts += [["file", p, {}] for p in sorted(glob.glob(str(self.assets / g)))]
        if not opts:
            return role, {}
        kind, what, params = self._rotate(f"sfx:{role}", opts)
        if kind == "synth" and "seed" in params:  # seeds make synth variety unlimited
            params = {**params, "seed": params["seed"] + self._count[f"sfx:{role}"] * 13}
        if kind == "file" and spec.get("align"):  # land the transient / peak on the cue, not the file start
            params = {"align": spec["align"]}
        return what, dict(params)


def library_stats(assets_dir: Path) -> dict[str, int]:
    capd = load("captions")
    caps = sum(len(v) for k, v in capd.items() if not k.startswith("_") and isinstance(v, list))
    caps += sum(len(v["top"]) * len(v["bottom"]) for k, v in capd.items() if k.endswith("@grammar"))
    card_caps = sum(len(v) for k, v in capd.items() if k.startswith("play_") and isinstance(v, list))
    lines = sum(len(v) for k, v in load("lines").items() if not k.startswith("_"))
    styles = len(load("styles")["styles"])
    trans = len(load("transitions")["variants"]) + len(load("transitions").get("mix", []))
    effects = len(load("effects")["presets"])
    sounds = 0
    for r in load("sfx")["roles"].values():
        sounds += len(r.get("synth", [])) + sum(len(glob.glob(str(assets_dir / g))) for g in r.get("files", []))
    v = load("voices")
    profiles = len(v["timbres"]) * len(v["engines"]) * len(v["fx"])
    from motion.templates import THEMES, catalog

    cat = catalog()
    return {"templates_shorts": sum(1 for t in cat.values() if t["format"] != "longform"),
            "templates_longform": sum(1 for t in cat.values() if t["format"] == "longform"),
            "themes": len(THEMES),
            "captions": caps, "card_captions_x_120_cards": card_caps * 120,
            "voice_lines": lines, "text_styles": styles, "transitions": trans,
            "effects": effects,
            "sound_variants": sounds, "narrator_profiles": profiles}
