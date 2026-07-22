"""FastAPI 入口：路由 + lifespan + 静态资源。"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.staticfiles import StaticFiles as _StarletteStaticFiles

from . import llm_client, tts_client
from .config import _reload_dotenv, get_config
from .history_store import HistoryStore
from .orchestrator import process_voice
from .stt_server import ROUTER as STT_ROUTER, warmup as stt_warmup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
LOGGER = logging.getLogger(__name__)

# Module-level singleton, populated in lifespan.
HISTORY_STORE: HistoryStore | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global HISTORY_STORE
    cfg = get_config()
    _reload_dotenv()
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key or key == "***":
        LOGGER.warning(
            "DEEPSEEK_API_KEY missing or placeholder at startup: %r. "
            "Edit G:\\Newproject\\.env; the next /chat request will reload.",
            key,
        )
    else:
        masked = f"{key[:4]}***{key[-4:]} (len={len(key)})" if len(key) > 8 else "***"
        LOGGER.info("DEEPSEEK_API_KEY loaded: %s", masked)
    LOGGER.info("Starting backend; tts_proxy=%s:%d", cfg.tts_host, cfg.tts_port)

    # Conversation history store
    if cfg.llm_history_enabled:
        HISTORY_STORE = HistoryStore(
            storage_dir=cfg.llm_history_storage_dir,
            max_turns=cfg.llm_history_max_turns,
            filename_template=cfg.llm_history_filename_template,
            display_template=cfg.llm_history_display_template,
            idle_ttl_days=cfg.llm_history_idle_ttl_days,
        )
        removed = HISTORY_STORE.cleanup_idle()
        if removed:
            LOGGER.info("HistoryStore.cleanup_idle removed %d file(s)", removed)
        LOGGER.info(
            "HistoryStore ready at %s (max_turns=%d, ttl=%dd)",
            cfg.llm_history_storage_dir,
            cfg.llm_history_max_turns,
            cfg.llm_history_idle_ttl_days,
        )
    else:
        HISTORY_STORE = None
        LOGGER.info("Conversation history persistence disabled (llm_history_enabled=false)")

    try:
        await stt_warmup()
    except Exception as e:
        LOGGER.warning("STT warmup failed (will lazy-load on first request): %s", e)
    yield
    LOGGER.info("Shutting down")
    await llm_client.aclose()
    await tts_client.aclose()


APP = FastAPI(title="Voice Chat Backend", lifespan=lifespan)
APP.include_router(STT_ROUTER)

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"


class NoCacheStaticFiles(_StarletteStaticFiles):
    """StaticFiles that disables browser/proxy caching.

    Starlette's default StaticFiles sends ETag + Cache-Control: max-age=...,
    so browsers keep stale JS/CSS across edits during development. This subclass
    forces revalidation on every request.
    """

    def file_response(self, *args, **kwargs):  # type: ignore[override]
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-store, must-revalidate"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
        return resp


@APP.get("/api/health")
async def api_health():
    cfg = get_config()
    tts_ok = await tts_client.ping()
    return {
        "backend": "ok",
        "stt_model_path": str(cfg.qwen_asr_model_path),
        "gpt_sovits_project_root": str(cfg.gpt_sovits_project_root),
        "tts_proxy_ok": tts_ok,
        "tts_url": f"http://{cfg.tts_host}:{cfg.tts_port}",
        "history_enabled": cfg.llm_history_enabled,
    }


@APP.get("/api/speakers")
async def api_speakers():
    try:
        return await tts_client.list_models()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"TTS unavailable: {e}") from e


# ---------- Conversation management API ----------

@APP.get("/api/conversations")
async def api_list_conversations():
    """List all conversations, sorted by most-recently-active first."""
    if HISTORY_STORE is None:
        return JSONResponse([])
    metas = HISTORY_STORE.list_all()
    return JSONResponse(
        [
            {
                "id": m.id,
                "title": m.title,
                "created_at": m.created_at,
                "updated_at": m.updated_at,
                "message_count": m.message_count,
            }
            for m in metas
        ]
    )


@APP.get("/api/conversations/{conversation_id}/messages")
async def api_get_messages(conversation_id: str):
    if HISTORY_STORE is None:
        raise HTTPException(status_code=503, detail="history persistence disabled")
    if not HISTORY_STORE.exists(conversation_id):
        raise HTTPException(status_code=404, detail=f"conversation {conversation_id} not found")
    return JSONResponse(HISTORY_STORE.get(conversation_id))


@APP.delete("/api/conversations/{conversation_id}")
async def api_delete_conversation(conversation_id: str):
    if HISTORY_STORE is None:
        raise HTTPException(status_code=503, detail="history persistence disabled")
    ok = HISTORY_STORE.clear(conversation_id)
    return JSONResponse({"deleted": ok, "id": conversation_id})


# ---------- /chat ----------

@APP.post("/chat")
async def chat_endpoint(
    request: Request,
    audio: UploadFile = File(..., description="WAV 音频文件 (16 kHz mono 推荐)"),
):
    cfg = get_config()
    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=400, detail="empty audio file")
    if len(raw) > cfg.max_audio_bytes:
        raise HTTPException(status_code=413, detail="audio too large")

    conversation_id = request.headers.get("X-Conversation-Id") or None

    try:
        result = await process_voice(raw, conversation_id=conversation_id)
    except Exception as e:
        LOGGER.exception("chat pipeline failed")
        raise HTTPException(status_code=500, detail=f"pipeline failed: {e}") from e

    # HTTP header values must be latin-1 encodable. STT/LLM outputs are
    # Chinese by default, so percent-encode UTF-8 bytes. The frontend
    # decodes with decodeURIComponent().
    headers = {
        "X-User-Text": quote(result.user_text or "", safe=""),
        "X-User-Language": quote(result.user_language or "", safe=""),
        "X-Reply-Text": quote(result.reply_text or "", safe=""),
    }
    if result.speaker:
        headers["X-Speaker"] = quote(result.speaker, safe="")
    if result.conversation_id:
        # Echo the (possibly newly-created) conversation id so the frontend
        # can persist it to localStorage.
        headers["X-Conversation-Id"] = quote(result.conversation_id, safe="")
    return Response(
        content=result.audio_wav,
        media_type="audio/wav",
        headers=headers,
    )


if STATIC_DIR.exists():
    APP.mount("/static", NoCacheStaticFiles(directory=str(STATIC_DIR)), name="static")

    @APP.get("/", response_class=HTMLResponse)
    async def index():
        idx = STATIC_DIR / "index.html"
        if not idx.exists():
            return HTMLResponse("<h1>static/index.html not found</h1>", status_code=500)
        return FileResponse(str(idx))

    @APP.get("/favicon.ico")
    async def favicon():
        f = STATIC_DIR / "favicon.ico"
        if f.exists():
            return FileResponse(str(f))
        return JSONResponse(status_code=204, content=None)


def main() -> None:
    import uvicorn

    cfg = get_config()
    host = cfg.backend_host
    port = cfg.backend_port
    LOGGER.info("uvicorn will serve on http://%s:%d (root=%s)", host, port, ROOT)
    uvicorn.run(
        "app.main:APP",
        host=host,
        port=port,
        log_level="info",
        reload=False,
    )


if __name__ == "__main__":
    main()