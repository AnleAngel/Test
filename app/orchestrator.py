"""全流程编排：STT → LLM → TTS，串行调用。"""

from __future__ import annotations

import asyncio
import logging
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .audio_utils import decode_to_pcm16k, write_wav_bytes
from .config import get_config

LOGGER = logging.getLogger(__name__)

ORCH_LOCK = threading.Lock()


@dataclass
class VoiceResult:
    user_text: str
    user_language: Optional[str]
    reply_text: str
    audio_wav: bytes
    speaker: Optional[str] = None
    # New conversation id assigned by the history store (when created lazily).
    # May equal the inbound conversation_id if it already existed.
    conversation_id: Optional[str] = None


async def _stt(audio_bytes: bytes) -> tuple[Optional[str], str]:
    from .stt_server import _do_transcribe, _parse_output

    pcm, sr = decode_to_pcm16k(audio_bytes, suffix=".wav")
    wav_bytes = write_wav_bytes(pcm, sr)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(wav_bytes)
        tmp_path = f.name
    try:
        text = await _do_transcribe(tmp_path, None)
    finally:
        try:
            Path(tmp_path).unlink()
        except OSError:
            pass
    lang, parsed = _parse_output(text) if text else (None, "")
    LOGGER.info("STT -> lang=%s text=%r", lang, parsed)
    return lang, parsed


async def _llm(user_text: str, history: list[dict] | None = None) -> str:
    from . import llm_client

    if not user_text.strip():
        raise ValueError("empty user text from STT")
    reply = await llm_client.chat(user_text, history=history)
    LOGGER.info("LLM -> %r", reply)
    return reply


async def _tts(reply: str) -> bytes:
    from . import tts_client
    cfg = get_config()
    if not reply.strip():
        raise ValueError("empty reply from LLM")
    wav = await tts_client.synthesize(reply, speaker=cfg.tts_default_speaker)
    LOGGER.info("TTS -> %d bytes", len(wav))
    return wav


def _resolve_history_store():
    """Lazy getter; avoids importing main.py (circular)."""
    from .main import HISTORY_STORE
    return HISTORY_STORE


async def process_voice(
    audio_bytes: bytes,
    *,
    conversation_id: Optional[str] = None,
    history: list[dict] | None = None,
) -> VoiceResult:
    """串行调用：STT → LLM → TTS。串行 + 进程内锁防 GPU 争抢。

    Args:
        audio_bytes: WAV bytes from browser.
        conversation_id: 已有对话 id；为空表示"新建对话"（第一条消息发出时创建文件）。
        history: 显式传入的 LLM 历史。优先于 store 加载。一般测试或迁移场景才用。
    """
    cfg = get_config()
    loop = asyncio.get_running_loop()

    def _run_pipeline():
        with ORCH_LOCK:
            return None

    await loop.run_in_executor(None, _run_pipeline)

    lang, user_text = await _stt(audio_bytes)
    if not user_text:
        raise RuntimeError("STT returned empty text")

    store = _resolve_history_store() if cfg.llm_history_enabled else None

    # Determine conversation id + load history
    resolved_cid = conversation_id
    effective_history: list[dict]
    if store is not None and history is None:
        if not resolved_cid or not store.exists(resolved_cid):
            # 懒创建：使用第一条 user 消息的接收时间作为对话起点
            user_ts = time.time()
            resolved_cid = store.create(user_ts)
            LOGGER.info("Created new conversation id=%s", resolved_cid)
            effective_history = []
        else:
            effective_history = store.get(resolved_cid)
    elif history is not None:
        effective_history = history
    else:
        effective_history = []

    reply = await _llm(user_text, history=effective_history or None)
    audio = await _tts(reply)

    # Persist turn
    if store is not None and resolved_cid:
        try:
            store.append(resolved_cid, user_text, reply)
        except Exception as e:
            LOGGER.warning("HistoryStore.append failed for %s: %s", resolved_cid, e)

    return VoiceResult(
        user_text=user_text,
        user_language=lang,
        reply_text=reply,
        audio_wav=audio,
        conversation_id=resolved_cid,
    )