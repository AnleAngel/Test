"""本地 STT 服务：基于 Qwen3-ASR (transformers 后端)。"""

from __future__ import annotations

import asyncio
import logging
import tempfile
import threading
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

from .audio_utils import decode_to_pcm16k, write_wav_bytes
from .config import get_config

LOGGER = logging.getLogger(__name__)
INFER_LOCK = threading.Lock()

ROUTER = APIRouter()

_MODEL = None
_MODEL_LOCK = asyncio.Lock()
_LANGUAGE_FROM_TEXT = None


class ASRResponse(BaseModel):
    language: str | None = None
    text: str


def _parse_output(raw: str) -> tuple[Optional[str], str]:
    if _LANGUAGE_FROM_TEXT is None:
        return None, raw.strip()
    try:
        lang, text = _LANGUAGE_FROM_TEXT(raw)
        return lang, (text or "").strip()
    except Exception:
        return None, raw.strip()


async def _ensure_model_loaded():
    global _MODEL, _LANGUAGE_FROM_TEXT
    if _MODEL is not None:
        return
    async with _MODEL_LOCK:
        if _MODEL is not None:
            return
        cfg = get_config()
        if not cfg.qwen_asr_model_path.exists():
            raise RuntimeError(
                f"qwen_asr_model_path not found: {cfg.qwen_asr_model_path}. "
                f"请在 config.yaml 中填写正确的模型路径。"
            )
        try:
            import torch
            from qwen_asr import Qwen3ASRModel
            from qwen_asr import parse_asr_output as _parse
        except ImportError as e:
            raise RuntimeError(f"缺少依赖 qwen-asr / torch: {e}") from e

        dtype_map = {
            "float16": torch.float16,
            "bfloat16": torch.bfloat16,
            "float32": torch.float32,
        }
        dtype = dtype_map.get(cfg.asr_dtype.lower(), torch.bfloat16)
        device = cfg.device if cfg.device in ("cuda", "cpu") else "cuda"
        if device == "cuda":
            try:
                device_map = "cuda:0" if torch.cuda.is_available() else "cpu"
            except Exception:
                device_map = "cpu"
        else:
            device_map = "cpu"

        LOGGER.info("Loading Qwen3-ASR model from %s (dtype=%s, device=%s)",
                    cfg.qwen_asr_model_path, cfg.asr_dtype, device_map)

        loop = asyncio.get_running_loop()
        _MODEL = await loop.run_in_executor(
            None,
            lambda: Qwen3ASRModel.from_pretrained(
                str(cfg.qwen_asr_model_path),
                dtype=dtype,
                device_map=device_map,
                max_inference_batch_size=cfg.asr_max_batch_size,
                max_new_tokens=cfg.asr_max_new_tokens,
            ),
        )
        _LANGUAGE_FROM_TEXT = _parse
        LOGGER.info("Qwen3-ASR model loaded")


async def _do_transcribe(audio_path: str, language: Optional[str]) -> str:
    await _ensure_model_loaded()
    loop = asyncio.get_running_loop()

    def _run():
        with INFER_LOCK:
            results = _MODEL.transcribe(audio=audio_path, language=language)
            return results

    results = await loop.run_in_executor(None, _run)
    if not results:
        return ""
    r = results[0]
    text = getattr(r, "text", "")
    return text or ""


@ROUTER.post("/asr", response_model=ASRResponse)
async def asr_endpoint(
    audio: UploadFile = File(..., description="WAV/MP3/... 音频文件"),
    language: Optional[str] = None,
) -> ASRResponse:
    cfg = get_config()
    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=400, detail="empty audio file")
    if len(raw) > cfg.max_audio_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"audio too large (>{cfg.max_audio_bytes} bytes)",
        )

    suffix = Path(audio.filename or "audio.bin").suffix or ".wav"
    if suffix.lower() not in (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".webm", ".opus"):
        suffix = ".wav"

    try:
        pcm, sr = decode_to_pcm16k(raw, suffix=suffix)
    except Exception as e:
        LOGGER.exception("audio decode failed")
        raise HTTPException(status_code=400, detail=f"audio decode failed: {e}") from e

    if pcm.size == 0:
        raise HTTPException(status_code=400, detail="decoded audio is empty")

    wav_bytes = write_wav_bytes(pcm, sr)

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(wav_bytes)
        tmp_path = f.name
    try:
        text = await _do_transcribe(tmp_path, language)
    except Exception as e:
        LOGGER.exception("ASR inference failed")
        raise HTTPException(status_code=500, detail=f"ASR failed: {e}") from e
    finally:
        try:
            Path(tmp_path).unlink()
        except OSError:
            pass

    lang, parsed_text = _parse_output(text) if text else (None, "")
    return ASRResponse(language=lang or language, text=parsed_text)


async def warmup() -> None:
    try:
        await _ensure_model_loaded()
    except Exception as e:
        LOGGER.warning("STT warmup skipped: %s", e)