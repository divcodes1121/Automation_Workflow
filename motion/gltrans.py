"""gl-transitions on the GPU: 123 GLSL A->B transitions (MIT/BSD) via moderngl.

Each transition is the gl-transitions contract: a GLSL function ``vec4 transition(vec2 uv)``
that reads ``getFromColor(uv)`` / ``getToColor(uv)`` at ``progress`` 0..1. We wrap it in a
fragment shader, upload the two frames as textures, draw one quad into an offscreen
framebuffer and read the pixels back - on this laptop's AMD iGPU (headless OpenGL 3.3), so a
transition costs the GPU a few ms instead of the CPU. No custom FFmpeg build is needed.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

_LIB = Path(__file__).resolve().parent / "library" / "gl_transitions.json"

_VERT = """
#version 330
in vec2 in_pos;
out vec2 uv;
void main() { uv = in_pos * 0.5 + 0.5; gl_Position = vec4(in_pos, 0.0, 1.0); }
"""

_FRAG = """
#version 330
uniform sampler2D from_tex;
uniform sampler2D to_tex;
uniform float progress;
uniform float ratio;
in vec2 uv;
out vec4 fragColor;
vec4 getFromColor(vec2 p) { return texture(from_tex, p); }
vec4 getToColor(vec2 p) { return texture(to_tex, p); }
%s
void main() { fragColor = transition(uv); }
"""


@lru_cache(maxsize=1)
def catalog() -> dict[str, dict]:
    data = json.loads(_LIB.read_text(encoding="utf-8"))
    return {t["name"]: t for t in data["transitions"]}


class _GL:
    def __init__(self) -> None:
        import moderngl

        self.ctx = moderngl.create_standalone_context()
        self.progs: dict[str, object] = {}
        self.size = None

    def _prog(self, name: str):
        if name not in self.progs:
            src = catalog()[name]["glsl"]
            prog = self.ctx.program(vertex_shader=_VERT, fragment_shader=_FRAG % src)
            quad = self.ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], np.float32).tobytes())
            self.progs[name] = (prog, self.ctx.vertex_array(prog, [(quad, "2f", "in_pos")]))
        return self.progs[name]

    def _targets(self, w: int, h: int):
        if self.size != (w, h):
            self.tex_a = self.ctx.texture((w, h), 3)
            self.tex_b = self.ctx.texture((w, h), 3)
            for t in (self.tex_a, self.tex_b):
                t.repeat_x = t.repeat_y = False  # clamp: transitions sample just outside 0..1
            self.fbo = self.ctx.simple_framebuffer((w, h), components=3)
            self.size = (w, h)

    def render(self, a: np.ndarray, b: np.ndarray, p: float, name: str, params: dict | None) -> np.ndarray:
        h, w = a.shape[:2]
        self._targets(w, h)
        prog, vao = self._prog(name)
        # OpenGL's origin is bottom-left: flip on the way in and out; BGR <-> RGB likewise
        self.tex_a.write(np.ascontiguousarray(a[::-1, :, ::-1]).tobytes())
        self.tex_b.write(np.ascontiguousarray(b[::-1, :, ::-1]).tobytes())
        self.tex_a.use(0)
        self.tex_b.use(1)
        prog["from_tex"].value, prog["to_tex"].value = 0, 1
        if "progress" in prog:
            prog["progress"].value = float(p)
        if "ratio" in prog:
            prog["ratio"].value = w / h
        defaults = catalog()[name].get("defaultParams") or {}
        for k, v in {**defaults, **(params or {})}.items():
            if k in prog:
                prog[k].value = tuple(v) if isinstance(v, list) else v
        self.fbo.use()
        vao.render(mode=5)  # triangle strip
        out = np.frombuffer(self.fbo.read(components=3), np.uint8).reshape(h, w, 3)
        return np.ascontiguousarray(out[::-1, :, ::-1])


_gl: _GL | None = None


def available() -> bool:
    try:
        _get()
        return True
    except Exception:
        return False


def _get() -> _GL:
    global _gl
    if _gl is None:
        _gl = _GL()
    return _gl


def transition(a: np.ndarray, b: np.ndarray, p: float, name: str, params: dict | None = None) -> np.ndarray:
    """Frame A -> frame B at progress p (0..1) with the named gl-transition."""
    return _get().render(a, b, min(max(p, 0.0), 1.0), name, params)
