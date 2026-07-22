import argparse
import os
import sys
import threading
from io import BytesIO
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import yaml

RUNTIME_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(RUNTIME_DIR))
from model_registry import pick_speaker, resolve_paths, scan_models

PRESET_DIR = RUNTIME_DIR / "_runtime"
PRESET_DIR.mkdir(exist_ok=True)

_arg_parser = argparse.ArgumentParser(add_help=False)
_arg_parser.add_argument("--config", default=None)
_arg_parser.add_argument("--host", default=None)
_arg_parser.add_argument("--port", type=int, default=None)
_args, _remaining = _arg_parser.parse_known_args()

if _args.config:
    _cfg_path = Path(_args.config).resolve()
else:
    _cfg_path = RUNTIME_DIR / "config.yaml"
with open(_cfg_path, "r", encoding="utf-8") as _f:
    CONFIG = yaml.safe_load(_f)

PROJECT_ROOT = Path(CONFIG["project_root"]).resolve()
if not PROJECT_ROOT.exists():
    raise FileNotFoundError(f"project_root not found: {PROJECT_ROOT}")

sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "GPT_SoVITS"))

# IMPORTANT: install the fast_langdetect compatibility shim BEFORE importing
# any GPT_SoVITS module, otherwise split_lang (loaded transitively via
# GPT_SoVITS.TTS_infer_pack.TTS) will call a removed API and /tts will 500
# with "detect() got an unexpected keyword argument 'low_memory'".
import _shim_fast_langdetect  # noqa: F401

import torch
import soundfile as sf
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn

from GPT_SoVITS.TTS_infer_pack.TTS import TTS, TTS_Config


MODELS = scan_models(
    PROJECT_ROOT,
    weight_subdir=CONFIG.get("weight_subdir", "GPT_weights_v2"),
    sovits_subdir=CONFIG.get("sovits_subdir", "SoVITS_weights_v2"),
    ref_audio_dirname=CONFIG.get("ref_audio_dirname", "5-wav32k"),
    ref_text_filename=CONFIG.get("ref_text_filename", "2-name2text.txt"),
    ref_min_seconds=float(CONFIG.get("ref_audio_min_seconds", 3.0)),
    ref_max_seconds=float(CONFIG.get("ref_audio_max_seconds", 10.0)),
)
if not MODELS:
    raise RuntimeError(
        "no paired models found in GPT_weights_v2 + SoVITS_weights_v2; "
        "speaker names must match across both directories"
    )

DEFAULT_SPEAKER = pick_speaker(MODELS, CONFIG.get("default_speaker"))
DEFAULT_GPT_EPOCH = CONFIG.get("default_gpt_epoch")

PRESET_PATH = PROJECT_ROOT / "GPT_SoVITS" / "pretrained_models"
BERT_PATH = PRESET_PATH / "chinese-roberta-wwm-ext-large"
CNHUBERT_PATH = PRESET_PATH / "chinese-hubert-base"
V1_GPT = PRESET_PATH / "s1bert25hz-2kh-longer-epoch=68e-step=50232.ckpt"
V1_SOVITS = PRESET_PATH / "s2G488k.pth"
V2_GPT = PRESET_PATH / "gsv-v2final-pretrained" / "s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt"
V2_SOVITS = PRESET_PATH / "gsv-v2final-pretrained" / "s2G2333k.pth"

TTS_CONFIG_PATH = PRESET_DIR / "tts_infer.yaml"


def _resolve_device() -> str:
    cfg_device = str(CONFIG.get("device", "cuda")).lower()
    if cfg_device == "cuda" and not torch.cuda.is_available():
        return "cpu"
    return cfg_device


DEVICE = _resolve_device()
IS_HALF = bool(CONFIG.get("is_half", True)) and DEVICE != "cpu"


def _write_tts_config(gpt_path: str, sovits_path: str, version: str = "v2") -> None:
    cfg = {
        "custom": {
            "device": DEVICE,
            "is_half": IS_HALF,
            "version": version,
            "t2s_weights_path": str(Path(gpt_path).resolve()),
            "vits_weights_path": str(Path(sovits_path).resolve()),
            "bert_base_path": str(BERT_PATH.resolve()),
            "cnhuhbert_base_path": str(CNHUBERT_PATH.resolve()),
        },
        "default": {
            "device": "cpu",
            "is_half": False,
            "version": "v1",
            "t2s_weights_path": str(V1_GPT.resolve()),
            "vits_weights_path": str(V1_SOVITS.resolve()),
            "bert_base_path": str(BERT_PATH.resolve()),
            "cnhuhbert_base_path": str(CNHUBERT_PATH.resolve()),
        },
        "default_v2": {
            "device": "cpu",
            "is_half": False,
            "version": "v2",
            "t2s_weights_path": str(V2_GPT.resolve()),
            "vits_weights_path": str(V2_SOVITS.resolve()),
            "bert_base_path": str(BERT_PATH.resolve()),
            "cnhuhbert_base_path": str(CNHUBERT_PATH.resolve()),
        },
    }
    with open(TTS_CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.dump(cfg, f, allow_unicode=True, sort_keys=False)


_init = resolve_paths(MODELS, DEFAULT_SPEAKER, DEFAULT_GPT_EPOCH)
_write_tts_config(_init["gpt_path"], _init["sovits_path"], version="v2")

print(f"[newproject] initial model: speaker={DEFAULT_SPEAKER}, "
      f"gpt_epoch={DEFAULT_GPT_EPOCH or MODELS[DEFAULT_SPEAKER]['default_gpt_epoch']}, "
      f"sovits_epoch={_init['sovits_epoch']}")
print(f"[newproject] TTS_Config -> {TTS_CONFIG_PATH}")
print(f"[newproject] device={DEVICE}, is_half={IS_HALF}")

tts_config = TTS_Config(str(TTS_CONFIG_PATH))
print(tts_config)
TTS_PIPELINE = TTS(tts_config)

CURRENT = {
    "speaker": DEFAULT_SPEAKER,
    "gpt_epoch": MODELS[DEFAULT_SPEAKER]["default_gpt_epoch"] if DEFAULT_GPT_EPOCH is None else DEFAULT_GPT_EPOCH,
    "sovits_epoch": _init["sovits_epoch"],
    "ref_audio_path": _init["ref_audio_path"],
}

if _init["ref_audio_path"]:
    print(f"[newproject] preloading reference audio: {_init['ref_audio_path']}")
    TTS_PIPELINE.set_ref_audio(_init["ref_audio_path"])

INFER_LOCK = threading.Lock()


def _switch_model(speaker: str, gpt_epoch: int) -> dict:
    paths = resolve_paths(MODELS, speaker, gpt_epoch)
    switched = (
        speaker != CURRENT["speaker"]
        or gpt_epoch != CURRENT["gpt_epoch"]
        or paths["sovits_epoch"] != CURRENT["sovits_epoch"]
    )
    if switched:
        print(f"[newproject] switching -> speaker={speaker}, gpt_epoch={gpt_epoch}, "
              f"sovits_epoch={paths['sovits_epoch']}")
        TTS_PIPELINE.init_t2s_weights(paths["gpt_path"])
        TTS_PIPELINE.init_vits_weights(paths["sovits_path"])
        CURRENT["speaker"] = speaker
        CURRENT["gpt_epoch"] = gpt_epoch
        CURRENT["sovits_epoch"] = paths["sovits_epoch"]
    if paths["ref_audio_path"] and paths["ref_audio_path"] != CURRENT["ref_audio_path"]:
        print(f"[newproject] setting reference audio: {paths['ref_audio_path']}")
        TTS_PIPELINE.set_ref_audio(paths["ref_audio_path"])
        CURRENT["ref_audio_path"] = paths["ref_audio_path"]
    elif not paths["ref_audio_path"]:
        CURRENT["ref_audio_path"] = None
    return paths


APP = FastAPI(title="GPT-SoVITS TTS (newproject)")

APP.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class TTSRequest(BaseModel):
    text: str
    speaker: Optional[str] = None
    gpt_epoch: Optional[int] = None
    text_lang: str = "zh"
    top_k: int = 5
    top_p: float = 1.0
    temperature: float = 1.0
    speed_factor: float = 1.0
    text_split_method: str = "cut5"


@APP.get("/health")
async def health():
    return {
        "status": "ok",
        "device": str(TTS_PIPELINE.configs.device),
        "is_half": TTS_PIPELINE.configs.is_half,
        "current": CURRENT,
    }


@APP.get("/models")
async def list_models():
    out = {}
    for spk, info in MODELS.items():
        out[spk] = {
            "gpt_epochs": [c["epoch"] for c in info["gpt_checkpoints"]],
            "sovits_epochs": [c["epoch"] for c in info["sovits_epochs"]] if "sovits_epochs" in info else [c["epoch"] for c in info["sovits_checkpoints"]],
            "default_gpt_epoch": info["default_gpt_epoch"],
            "default_sovits_epoch": info["default_sovits_epoch"],
            "ref_audio_path": info["ref_audio_path"],
            "ref_text_preview": (info["ref_text"][:60] + "...") if len(info["ref_text"]) > 60 else info["ref_text"],
            "ref_lang": info["ref_lang"],
        }
    return out


@APP.post("/tts")
async def synthesize(req: TTSRequest):
    if not req.text or not req.text.strip():
        raise HTTPException(status_code=400, detail="text is required")

    speaker = req.speaker or DEFAULT_SPEAKER
    if speaker not in MODELS:
        raise HTTPException(
            status_code=404,
            detail=f"unknown speaker: {speaker}; available: {list(MODELS.keys())}",
        )

    text_lang = req.text_lang.lower()
    if text_lang not in TTS_PIPELINE.configs.languages:
        raise HTTPException(
            status_code=400,
            detail=f"text_lang '{text_lang}' not supported; available: {TTS_PIPELINE.configs.languages}",
        )

    gpt_epoch = req.gpt_epoch
    if gpt_epoch is None:
        gpt_epoch = MODELS[speaker]["default_gpt_epoch"]

    try:
        paths = resolve_paths(MODELS, speaker, gpt_epoch)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))

    with INFER_LOCK:
        try:
            _switch_model(speaker, gpt_epoch)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"model switch failed: {e}")

        if not paths["ref_audio_path"]:
            raise HTTPException(
                status_code=500,
                detail=f"speaker {speaker} has no reference audio in logs/{speaker}/5-wav32k",
            )

        run_req = {
            "text": req.text,
            "text_lang": text_lang,
            "ref_audio_path": paths["ref_audio_path"],
            "prompt_text": paths["ref_text"],
            "prompt_lang": paths["ref_lang"],
            "top_k": req.top_k,
            "top_p": req.top_p,
            "temperature": req.temperature,
            "text_split_method": req.text_split_method,
            "speed_factor": req.speed_factor,
            "return_fragment": False,
        }
        try:
            gen = TTS_PIPELINE.run(run_req)
            sr, audio = next(gen)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"TTS failed: {e}")

    buf = BytesIO()
    sf.write(buf, audio, sr, format="wav")
    # X-Speaker may contain non-ASCII (e.g. "伊薇特"); HTTP header values must
    # be latin-1 encodable, so percent-encode UTF-8 bytes. Decode with
    # urllib.parse.unquote on the receiver.
    headers = {
        "X-Speaker": quote(speaker, safe=""),
        "X-GPT-Epoch": str(gpt_epoch),
        "X-Sample-Rate": str(int(sr)),
    }
    return Response(
        content=buf.getvalue(),
        media_type="audio/wav",
        headers=headers,
    )


def main():
    host = _args.host or CONFIG.get("host", "127.0.0.1")
    port = _args.port or int(CONFIG.get("port", 9881))
    print(f"[newproject] starting TTS server at http://{host}:{port}")
    print(f"[newproject] speakers: {list(MODELS.keys())}, default: {DEFAULT_SPEAKER}")
    uvicorn.run(APP, host=host, port=port, workers=1)


if __name__ == "__main__":
    main()