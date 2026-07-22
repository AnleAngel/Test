"""TTS 子服务客户端：转发到 GPT-SoVITS newproject (端口 9881)。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from .config import get_config

LOGGER = logging.getLogger(__name__)

_CLIENT: httpx.AsyncClient | None = None


def _base_url() -> str:
    cfg = get_config()
    return f"http://{cfg.tts_host}:{cfg.tts_port}"


async def _get_client() -> httpx.AsyncClient:
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = httpx.AsyncClient(base_url=_base_url(), timeout=httpx.Timeout(120.0))
    return _CLIENT


async def aclose() -> None:
    global _CLIENT
    if _CLIENT is not None:
        await _CLIENT.aclose()
        _CLIENT = None


async def ping(timeout: float = 2.0) -> bool:
    try:
        client = await _get_client()
        r = await client.get("/health", timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False


async def list_models() -> dict[str, Any]:
    client = await _get_client()
    r = await client.get("/models")
    r.raise_for_status()
    return r.json()


async def synthesize(text: str, speaker: str | None = None) -> bytes:
    cfg = get_config()
    payload: dict[str, Any] = {
        "text": text,
        "text_lang": cfg.tts_text_lang,
        "text_split_method": cfg.tts_split_method,
    }
    if speaker:
        payload["speaker"] = speaker
    elif cfg.tts_default_speaker:
        payload["speaker"] = cfg.tts_default_speaker
    if cfg.tts_default_gpt_epoch is not None:
        payload["gpt_epoch"] = cfg.tts_default_gpt_epoch

    client = await _get_client()
    r = await client.post("/tts", json=payload)
    if r.status_code != 200:
        raise RuntimeError(f"TTS {r.status_code}: {r.text[:300]}")
    return r.content