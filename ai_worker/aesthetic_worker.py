"""Aesthetic sidecar: frames -> LAION aesthetic score (about 1..10, most photos 4.5-6.5).

Runs in .venv-chatterbox (torch + transformers live there), never in the main venv - like the
depth worker. Model: OpenAI CLIP ViT-B/32 image embeddings (MIT) + the LAION-Aesthetics linear
head `sa_0_4_vit_b_32_linear.pth` (LAION-AI/aesthetic-predictor, MIT): the predictor LAION used
to build LAION-Aesthetics. The head is a plain state dict, loaded with weights_only=True (no
pickled code runs). First run downloads ~600 MB of CLIP to the HF cache.

    python ai_worker/aesthetic_worker.py list.txt out.json head.pth
    (list.txt: one image path per line; out.json: [score, ...] in the same order)
"""

import json
import sys

import torch
from PIL import Image
from transformers import CLIPModel, CLIPProcessor

MODEL = "openai/clip-vit-base-patch32"


def main(list_path: str, out_path: str, head_path: str) -> None:
    paths = [p.strip() for p in open(list_path, encoding="utf-8") if p.strip()]
    model = CLIPModel.from_pretrained(MODEL).eval()
    proc = CLIPProcessor.from_pretrained(MODEL)
    sd = torch.load(head_path, map_location="cpu", weights_only=True)
    w, b = sd["weight"], sd["bias"]  # Linear(512 -> 1)
    scores = []
    with torch.no_grad():
        for i in range(0, len(paths), 16):
            imgs = [Image.open(p).convert("RGB") for p in paths[i:i + 16]]
            px = proc(images=imgs, return_tensors="pt")["pixel_values"]
            out = model.get_image_features(pixel_values=px)
            emb = out if torch.is_tensor(out) else out.pooler_output
            emb = emb / emb.norm(dim=-1, keepdim=True)
            scores += (emb @ w.T + b).squeeze(-1).tolist()
    json.dump([round(float(s), 3) for s in scores], open(out_path, "w"))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
