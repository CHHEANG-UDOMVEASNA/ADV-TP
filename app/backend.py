import io
import json
import os
import re
import sys
import threading
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from fastapi import FastAPI, HTTPException, Response
from huggingface_hub import HfApi, snapshot_download
from pydantic import BaseModel, Field

app = FastAPI(title="Khmer Spark TTS")
DEVICE = os.getenv("MODEL_DEVICE", "cuda:0" if torch.cuda.is_available() else "cpu")
MAX_GENERATION_ATTEMPTS = 5
_engine = {}
_engine_lock = threading.Lock()
MODEL_ID = os.getenv("HF_MODEL_ID", "Jizzyme/Khmer-Spark-TTS")
BASE_ID = os.getenv("HF_BASE_MODEL_ID", "SparkAudio/Spark-TTS-0.5B")
MODEL_DIR = Path(os.getenv("MODEL_DIR", "/models/Khmer-Spark-TTS"))
BASE_FILES = [
    "config.yaml",
    "BiCodec/config.yaml",
    "BiCodec/model.safetensors",
    "wav2vec2-large-xlsr-53/config.json",
    "wav2vec2-large-xlsr-53/preprocessor_config.json",
    "wav2vec2-large-xlsr-53/pytorch_model.bin",
]
TOKENIZER_FILES = {
    "config.json", "generation_config.json", "tokenizer.json",
    "tokenizer_config.json", "special_tokens_map.json", "added_tokens.json",
    "vocab.json", "merges.txt", "vocab.txt", "tokenizer.model",
    "chat_template.jinja", "model.safetensors.index.json",
}


def select_llm_files(files):
    # Support checkpoints exported at repository root or under LLM/.
    for prefix in ("", "LLM/"):
        names = {f[len(prefix):] for f in files
                 if f.startswith(prefix) and "/" not in f[len(prefix):]}
        weights = {f for f in names if f.endswith(".safetensors")}
        if "config.json" in names and weights:
            selected = sorted(prefix + f for f in (names & TOKENIZER_FILES) | weights)
            return prefix, selected
    raise RuntimeError("No complete Safetensors LLM layout found. Inspect the repository files.")


def files_present():
    llm = MODEL_DIR / "LLM"
    required = [MODEL_DIR / f for f in BASE_FILES] + [llm / "config.json"]
    if not all(p.is_file() and p.stat().st_size > 0 for p in required):
        return False
    index = llm / "model.safetensors.index.json"
    if index.is_file():
        try:
            shards = set(json.loads(index.read_text())["weight_map"].values())
            weights_ok = bool(shards) and all((llm / s).is_file() and (llm / s).stat().st_size > 0 for s in shards)
        except (OSError, ValueError, KeyError, TypeError):
            return False
    else:
        weight = llm / "model.safetensors"
        weights_ok = weight.is_file() and weight.stat().st_size > 0
    tokenizer_ok = ((llm / "tokenizer.json").is_file() or
                    ((llm / "vocab.json").is_file() and (llm / "merges.txt").is_file()) or
                    (llm / "tokenizer.model").is_file())
    return weights_ok and tokenizer_ok


def download_models():
    api = HfApi()
    MODEL_DIR.mkdir(parents=True, exist_ok=True)

    # Resolve immutable revisions for each download.
    base = api.model_info(BASE_ID)
    base_files = {f.rfilename for f in base.siblings}
    if not set(BASE_FILES).issubset(base_files):
        raise RuntimeError("Original audio repository layout has changed.")

    khmer = api.model_info(MODEL_ID)
    prefix, selected = select_llm_files([f.rfilename for f in khmer.siblings])
    print("Khmer revision:", khmer.sha, flush=True)
    print("Original revision:", base.sha, flush=True)
    print("Selected Khmer files:", selected, flush=True)

    # No download of the original LLM.
    snapshot_download(repo_id=BASE_ID, revision=base.sha,
                      local_dir=str(MODEL_DIR), allow_patterns=BASE_FILES,
                      max_workers=2)
    snapshot_download(repo_id=MODEL_ID, revision=khmer.sha,
                      local_dir=str(MODEL_DIR if prefix else MODEL_DIR / "LLM"),
                      allow_patterns=selected, max_workers=2)

    if not files_present():
        raise RuntimeError("Model files incomplete. Check checkpoint and tokenizer filenames.")

    # Check tokenizer and configuration only; do not load model weights.
    from transformers import AutoConfig, AutoTokenizer
    llm_path = str(MODEL_DIR / "LLM")
    config = AutoConfig.from_pretrained(llm_path, local_files_only=True, trust_remote_code=False)
    tokenizer = AutoTokenizer.from_pretrained(llm_path, local_files_only=True, trust_remote_code=False)
    print("Architecture:", config.model_type)
    print("Tokenizer size:", len(tokenizer))
    print("MODEL FILES AND TOKENIZER VERIFIED:", MODEL_DIR)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "cuda_available": torch.cuda.is_available(),
        "model_id": MODEL_ID,
        "base_model_id": BASE_ID,
        "model_downloaded": files_present(),
        "model_loaded": bool(_engine),
    }


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    temperature: float = Field(0.8, gt=0, le=2.0)
    top_k: int = Field(50, ge=1, le=500)
    top_p: float = Field(1.0, gt=0, le=1.0)
    max_new_tokens: int = Field(2048, ge=64, le=4096)


def load_engine():
    if _engine:
        return _engine
    if not files_present():
        raise HTTPException(503, "Model files are not downloaded yet. Run: python backend.py download")
    from sparktts.models.audio_tokenizer import BiCodecTokenizer
    from transformers import AutoModelForCausalLM, AutoTokenizer

    llm_path = str(MODEL_DIR / "LLM")
    dtype = torch.bfloat16 if DEVICE.startswith("cuda") else torch.float32
    tokenizer = AutoTokenizer.from_pretrained(llm_path, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(
        llm_path, local_files_only=True, torch_dtype=dtype
    ).to(DEVICE).eval()
    audio_tokenizer = BiCodecTokenizer(MODEL_DIR, torch.device(DEVICE))
    _engine.update(tokenizer=tokenizer, model=model, audio=audio_tokenizer)
    return _engine


def synthesize(req: TTSRequest):
    eng = load_engine()
    tokenizer, model, audio = eng["tokenizer"], eng["model"], eng["audio"]
    prompt = ("<|task_tts|><|start_content|>" + req.text +
              "<|end_content|><|start_global_token|>")
    inputs = tokenizer([prompt], return_tensors="pt").to(DEVICE)

    # The codec needs a fixed number of global tokens; sampling can miss it, so retry.
    for _ in range(MAX_GENERATION_ATTEMPTS):
        with torch.inference_mode():
            out = model.generate(
                **inputs,
                max_new_tokens=req.max_new_tokens,
                do_sample=True,
                temperature=req.temperature,
                top_k=req.top_k,
                top_p=req.top_p,
                eos_token_id=tokenizer.eos_token_id,
                pad_token_id=tokenizer.pad_token_id,
            )
        text = tokenizer.batch_decode(out[:, inputs.input_ids.shape[1]:],
                                      skip_special_tokens=False)[0]
        semantic = re.findall(r"<\|bicodec_semantic_(\d+)\|>", text)
        if not semantic:
            continue
        global_ids = re.findall(r"<\|bicodec_global_(\d+)\|>", text)
        sem = torch.tensor([int(t) for t in semantic]).long().unsqueeze(0).to(DEVICE)
        glob = torch.tensor([int(t) for t in global_ids] or [0]).long().unsqueeze(0).to(DEVICE)
        try:
            with torch.inference_mode():
                wav = audio.detokenize(glob, sem)
        except RuntimeError as exc:
            if "mat1 and mat2 shapes cannot be multiplied" not in str(exc):
                raise
            continue
        return wav.astype(np.float32), int(audio.config.get("sample_rate", 16000))
    raise HTTPException(500, "The model did not produce valid audio tokens. Try again.")


@app.post("/tts")
def tts(req: TTSRequest):
    if not req.text.strip():
        raise HTTPException(422, "Text is empty.")
    with _engine_lock:
        try:
            wav, rate = synthesize(req)
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            raise HTTPException(507, "GPU out of memory. Use shorter text or fewer max tokens.")
    buf = io.BytesIO()
    sf.write(buf, wav, rate, format="WAV")
    return Response(buf.getvalue(), media_type="audio/wav",
                    headers={"X-Audio-Seconds": f"{len(wav) / rate:.2f}"})


if __name__ == "__main__":
    if sys.argv[1:] != ["download"]:
        raise SystemExit("Usage: python backend.py download")
    download_models()
