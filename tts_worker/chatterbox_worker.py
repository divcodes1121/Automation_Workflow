"""Chatterbox expressive-TTS worker - runs in the isolated .venv-chatterbox (Py 3.11).

Executed as a subprocess by motion.voice (never imported by the 3.13 code), same
sidecar pattern as kokoro_worker.py. Chatterbox (Resemble AI, MIT licence) has an
emotion-intensity dial (`exaggeration`) and a pacing control (`cfg_weight`), which
is what makes hype lines sound performed rather than read.

    python chatterbox_worker.py <request.json> <response.json>

Request:  {"output_dir": "...", "audio_prompt": null | "ref.wav", "model": "standard"|"turbo",
           "segments": [{"index": 1, "text": "...", "exaggeration": 0.8, "cfg_weight": 0.3,
                         "temperature": 0.8, "seed": 7}, ...]}
Response: {"provider": "chatterbox", "sample_rate": 24000,
           "segments": [{"index": 1, "audio_file": ".../001.wav", "duration_seconds": 1.9,
                         "synthesis_seconds": 6.1}, ...]}

Output audio carries Resemble's imperceptible Perth watermark (responsible-AI
default of the library); it does not affect listening.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path


def _log(msg: str) -> None:
    print(f"[chatterbox_worker] {msg}", file=sys.stderr, flush=True)


def _stream_into(module, path: Path) -> list[str]:
    """Load a .safetensors file INTO ``module``'s existing parameters, tensor by tensor.

    Why: safetensors' load_file memory-maps copy-on-write, which on Windows charges
    the whole file to the commit limit, and load_state_dict then holds a second full
    copy. On a 7-8 GB machine the 2.1 GB T3 checkpoint fails with "paging file too
    small" (os error 1455). Reading straight into the parameter storage keeps the
    peak at ONE copy of the model.
    """
    import struct

    import torch

    dtypes = {"F32": torch.float32, "F16": torch.float16, "BF16": torch.bfloat16,
              "I64": torch.int64, "I32": torch.int32, "BOOL": torch.bool, "U8": torch.uint8}
    targets = module.state_dict(keep_vars=True)
    unexpected = []
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        header = json.loads(f.read(n))
        base = 8 + n
        for name, info in header.items():
            if name == "__metadata__":
                continue
            t = targets.get(name)
            if t is None:
                unexpected.append(name)
                continue
            a, b = info["data_offsets"]
            f.seek(base + a)
            src_dtype = dtypes[info["dtype"]]
            dst = t.data
            if src_dtype == dst.dtype == torch.float32 and dst.is_contiguous() and list(dst.shape) == info["shape"]:
                f.readinto(memoryview(dst.numpy()).cast("B"))  # zero-copy fill
            else:
                buf = bytearray(b - a)
                f.readinto(buf)
                dst.copy_(torch.frombuffer(buf, dtype=src_dtype).reshape(info["shape"]))
    missing = [k for k in targets if k not in header]
    _log(f"{path.name}: {len(header) - 1 - len(unexpected)} tensors loaded, "
         f"{len(unexpected)} unexpected, {len(missing)} missing {missing[:4]}")
    return unexpected


def _load_standard(device: str = "cpu"):
    """ChatterboxTTS.from_pretrained, rebuilt around the low-memory loader."""
    from huggingface_hub import hf_hub_download

    import chatterbox.tts as ct

    for fname in ["ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors", "tokenizer.json", "conds.pt"]:
        local = Path(hf_hub_download(repo_id=ct.REPO_ID, filename=fname))
    ckpt = local.parent
    ve = ct.VoiceEncoder()
    _stream_into(ve, ckpt / "ve.safetensors")
    ve.to(device).eval()
    t3 = ct.T3()
    _stream_into(t3, ckpt / "t3_cfg.safetensors")
    t3.to(device).eval()
    s3gen = ct.S3Gen()
    _stream_into(s3gen, ckpt / "s3gen.safetensors")  # upstream loads this one strict=False too
    s3gen.to(device).eval()
    tok = ct.EnTokenizer(str(ckpt / "tokenizer.json"))
    conds = ct.Conditionals.load(ckpt / "conds.pt", map_location="cpu").to(device)
    return ct.ChatterboxTTS(t3, s3gen, ve, tok, device, conds=conds)


def _load_turbo(device: str = "cpu"):
    """ChatterboxTurboTTS.from_pretrained with the same low-memory loader."""
    import os

    from huggingface_hub import snapshot_download

    import chatterbox.tts_turbo as tt

    ckpt = Path(snapshot_download(repo_id=tt.REPO_ID, token=os.getenv("HF_TOKEN") or None,
                                  allow_patterns=["*.safetensors", "*.json", "*.txt", "*.pt", "*.model"]))
    ve = tt.VoiceEncoder()
    _stream_into(ve, ckpt / "ve.safetensors")
    ve.to(device).eval()
    hp = tt.T3Config(text_tokens_dict_size=50276)
    hp.llama_config_name = "GPT2_medium"
    hp.speech_tokens_dict_size = 6563
    hp.input_pos_emb = None
    hp.speech_cond_prompt_len = 375
    hp.use_perceiver_resampler = False
    hp.emotion_adv = False
    t3 = tt.T3(hp)
    _stream_into(t3, ckpt / "t3_turbo_v1.safetensors")
    del t3.tfmr.wte
    t3.to(device).eval()
    s3gen = tt.S3Gen(meanflow=True)
    _stream_into(s3gen, ckpt / "s3gen_meanflow.safetensors")
    s3gen.to(device).eval()
    tok = tt.AutoTokenizer.from_pretrained(ckpt)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    conds = None
    if (ckpt / "conds.pt").exists():
        conds = tt.Conditionals.load(ckpt / "conds.pt", map_location="cpu").to(device)
    return tt.ChatterboxTurboTTS(t3, s3gen, ve, tok, device, conds=conds)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        _log("usage: chatterbox_worker.py <request.json> <response.json>")
        return 2
    req = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    out_dir = Path(req["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    import torch
    import torchaudio as ta

    torch.set_num_threads(max(1, (torch.get_num_threads() or 4)))
    started = time.perf_counter()
    turbo = req.get("model") == "turbo"
    model = _load_turbo("cpu") if turbo else _load_standard("cpu")
    _log(f"model loaded in {time.perf_counter() - started:.1f}s")
    current_prompt = None

    segs = []
    for seg in req["segments"]:
        t0 = time.perf_counter()
        torch.manual_seed(int(seg.get("seed", 7)))
        kwargs = {}
        prompt = seg.get("audio_prompt", req.get("audio_prompt"))
        if prompt and prompt != current_prompt:  # condition on a voice only when it changes
            if turbo:
                model.prepare_conditionals(prompt)
            else:
                model.prepare_conditionals(prompt, exaggeration=float(seg.get("exaggeration", 0.5)))
            current_prompt = prompt
        if not turbo:
            kwargs.update(exaggeration=float(seg.get("exaggeration", 0.5)),
                          cfg_weight=float(seg.get("cfg_weight", 0.5)),
                          temperature=float(seg.get("temperature", 0.8)))
        with torch.inference_mode():
            wav = model.generate(seg["text"], **kwargs)
        path = out_dir / f"{int(seg['index']):03d}.wav"
        ta.save(str(path), wav.cpu(), model.sr, encoding="PCM_S", bits_per_sample=16)
        dur = wav.shape[-1] / model.sr
        segs.append({"index": seg["index"], "audio_file": str(path), "duration_seconds": round(dur, 3),
                     "synthesis_seconds": round(time.perf_counter() - t0, 2)})
        _log(f"{path.name}: {dur:.2f}s audio in {segs[-1]['synthesis_seconds']}s - {seg['text']!r}")
    Path(argv[2]).write_text(json.dumps({"provider": "chatterbox", "sample_rate": model.sr,
                                         "segments": segs}, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv))
    except Exception as exc:  # noqa: BLE001 - surface any failure to the caller
        _log(f"ERROR: {type(exc).__name__}: {exc}")
        raise
