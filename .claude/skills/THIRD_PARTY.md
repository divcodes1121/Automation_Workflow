# Third-party skills

Installed 2026-11-30 from the index at https://github.com/zhuyansen/awesome-claude-video-skills.
Each folder keeps its upstream LICENSE. Pinned commits:

| Skill | Upstream | Commit | Licence |
|---|---|---|---|
| `editing-videos` | github.com/kmilo93sd/agent-video-editor (`skills/editing-videos`) | 8e32c0a | MIT (text, code); CC0-1.0 (audio in `library/`, graphics in `graphics/`) |
| `short-form-video` | github.com/iart-ai/tiktok-video-skills (`skills/short-form-video` + `scripts/`) | 88e7152 | MIT |
| `caption-animation` | github.com/iart-ai/tiktok-video-skills (`skills/caption-animation` + `scripts/`) | 88e7152 | MIT |
| `kinetic-typography` | github.com/iart-ai/kinetic-typography-skills (`skills/kinetic-typography` + `scripts/`) | 2b79c81 | MIT |
| `motion-designer` | github.com/hughminhphan/motion-kit (`skills/motion-designer`) | 6173e5c | MIT |
| `video-design` | github.com/digitalsamba/claude-code-video-toolkit (`.claude/skills/video-design`) | fb13fbd | MIT |

Reviewed and NOT installed (2026-11-30): browser-use/video-use, social-media-skills/video-editing-skill,
6missedcalls/video-editing-skill (talking-head transcript editors - no speech in gameplay; video-use's
production rules are folded into cr-video-editor instead); appariciojunior/video-editor-skills
(CC BY-NC 4.0 = non-commercial, the channel is monetized; also DaVinci Resolve Studio + Epidemic
Sound); the rest of digitalsamba's toolkit (paid APIs / GPU models; its Remotion transitions already
exist in motion/mixlib.py); jeremylongshore/claude-code-plugins-plus-skills (general SaaS marketplace;
its youtube-strategy plugin plans scripted videos - youtube_dataset already measures titles offline);
the 7 repos of the GitHub topic `claude-video-editing` (talking-head, hosted services or one-off films).

`cr-video-editor` is this project's own skill and wins on anything Clash Royale specific
(honesty rules, deck display, safe zones over the game HUD, the motion/ pipeline).

The audio files under `editing-videos/library/sfx/` and `library/music/` (52 MB, CC0) are
gitignored; re-copy them from the upstream commit above on a fresh clone.

Most of these skills write HTML/GSAP or Remotion. Their output reaches our Python compositor
through the renderer bridge (`motion/clips.py`, overlay kind `clip`) - see the
"Renderer bridge" section of `cr-video-editor/SKILL.md`.
