"""Depth sidecar: image -> normalised depth map (.npy, float32, near = 1, far = 0).

Runs in the TTS environment (.venv-chatterbox: torch + transformers already installed), never
in the main venv. Model: Depth Anything V2 SMALL (Apache-2.0 - the only V2 size licensed for
commercial use; Base/Large/Giant are CC-BY-NC). First run downloads ~100 MB to the HF cache.

    python ai_worker/depth_worker.py in.png out.npy
"""

import sys

import numpy as np
from PIL import Image
from transformers import pipeline

MODEL = "depth-anything/Depth-Anything-V2-Small-hf"


def main(src: str, dst: str) -> None:
    pipe = pipeline("depth-estimation", model=MODEL, device="cpu")
    img = Image.open(src).convert("RGB")
    out = pipe(img)["predicted_depth"]  # relative inverse depth: larger = nearer
    d = out.squeeze().float().numpy()
    d = np.array(Image.fromarray(d).resize(img.size, Image.BILINEAR), np.float32)
    d = (d - d.min()) / (np.ptp(d) or 1.0)
    np.save(dst, d.astype(np.float32))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
