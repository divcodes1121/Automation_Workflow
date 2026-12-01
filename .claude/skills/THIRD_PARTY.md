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
| `photo-composition-critic` | github.com/erichowens/some_claude_skills (`.claude/skills/photo-composition-critic`, installed 2026-11-30; plugin.json left out) | f368881 | MIT |

Libraries and models used by the Reels tools (motion/reel.py, captions, subject, depth, gltrans):

| What | Source | Licence | Where |
|---|---|---|---|
| gl-transitions (123 shaders) | npm gl-transitions@1.76.1 | MIT (121), BSD 3/2-Clause (2) - per entry in the JSON | motion/library/gl_transitions.json |
| YuNet face detector | opencv_zoo face_detection_yunet_2023mar | MIT | downloaded to motion/cache/models |
| U^2-Net person segmentation | rembg (pip) | MIT (rembg), models via rembg | ~/.u2net cache |
| Depth Anything V2 Small | HF depth-anything/Depth-Anything-V2-Small-hf | Apache-2.0 (Small only; Base/Large/Giant are NC) | HF cache |
| faster-whisper | pip faster-whisper | MIT; Whisper weights MIT | HF cache |
| LAION aesthetic predictor (ViT-B/32 linear head) | github.com/LAION-AI/aesthetic-predictor sa_0_4_vit_b_32_linear.pth | MIT | motion/cache/models (ai_worker/aesthetic_worker.py) |
| CLIP ViT-B/32 | HF openai/clip-vit-base-patch32 | MIT | HF cache (.venv-chatterbox) |
| RapidOCR (rapidocr-onnxruntime 1.2.3, PP-OCR ONNX models) | pip, installed --no-deps (keeps opencv-python-headless) | Apache-2.0 | .venv (motion/reference.text_style) |
| DM Serif Display, Instrument Serif, Poppins, Great Vibes, Bebas Neue | github.com/google/fonts (ofl/) | SIL OFL 1.1 | assets/fonts (+ licenses/) |
| librosa, PySceneDetect, moderngl | pip | ISC, BSD-3, MIT | .venv |
| rife-ncnn-vulkan 20221029 | github.com/nihui/rife-ncnn-vulkan | MIT | motion/cache/tools (not yet run) |
| Mixkit test clips (scratch only) | mixkit.co | Mixkit Stock Video Free License | not in repo |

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

Also reviewed 2026-11-30: ecliptic-ai/skills beat-sync-video-editing (no licence file - read for ideas only, not installed);
erichowens video-processing-editing (generic FFmpeg scripts we already cover) and color-theory-palette-harmony-expert
(palette generation, not footage) - not installed.
