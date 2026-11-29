"""Motion: a frame-accurate motion-graphics compositor for gameplay edits.

A small, code-first "Remotion in Python": an edit is DATA (an `EditDecisionList`
of shots, overlays and sound cues), and the compositor renders it frame by frame
with numpy/OpenCV/Pillow, piping raw frames into FFmpeg for the encode.

Why frame-by-frame instead of one big FFmpeg filtergraph: camera moves that
FOLLOW the action, spring-animated graphics, speed ramps, freezes and rewinds all
need per-frame state. Video and audio are driven by the SAME time-map, so a speed
ramp or a freeze can never drift out of sync.

Isolation rule (same as analyzer/ and asset_manager/): this package never imports
`backend` or `analyzer`. The only coupling is the `gameplay_analysis.json` file,
read as a plain dict by `motion.director`.
"""
