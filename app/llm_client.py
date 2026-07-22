"""DeepSeek API 异步客户端（OpenAI 兼容协议）。

每次 chat() 都会强制从 .env 重新加载 DEEPSEEK_API_KEY（override=True），
这样用户在启动后端后编辑 .env 也无需重启即可生效。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Iterable

from openai import AsyncOpenAI

from .config import _reload_dotenv, get_config

LOGGER = logging.getLogger(__name__)

_PLACEHOLDER_VALUE = "***"


def _mask_key(key: str) -> str:
    if not key or key == _PLACEHOLDER_VALUE:
        return repr(key)
    if len(key) <= 8:
        return f"{key[:2]}***{key[-2:]}"
    return f"{key[:4]}***{key[-4:]} (len={len(key)})"


def _current_api_key() -> str:
    """强制 reload .env,然后返回当前 os.environ 中的 DEEPSEEK_API_KEY。"""
    _reload_dotenv()
    raw = os.environ.get("DEEPSEEK_API_KEY", "")
    return raw.strip()


def _normalize_messages(
    user_text: str,
    system: str | None,
    history: Iterable[dict] | None,
) -> list[dict]:
    cfg = get_config()
    sys_prompt = system if system is not None else cfg.llm_system_prompt
    msgs: list[dict] = []
    if sys_prompt:
        msgs.append({"role": "system", "content": sys_prompt})
    if history:
        msgs.extend(history)
    msgs.append({"role": "user", "content": user_text})
    return msgs


async def chat(
    user_text: str,
    *,
    system: str | None = None,
    history: list[dict] | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> str:
    api_key = _current_api_key()
    if not api_key or api_key == _PLACEHOLDER_VALUE:
        raise RuntimeError(
            "DEEPSEEK_API_KEY 未配置或仍为占位符 '***'。\n"
            f"  当前值: {_mask_key(api_key)}\n"
            "  请编辑 G:\\Newproject\\.env,把 'DEEPSEEK_API_KEY=***' 改成 'DEEPSEEK_API_KEY=sk-你的真值',然后再次点击录音。\n"
            "  无需重启后端 —— 下一次请求会自动重新读取 .env。"
        )

    cfg = get_config()
    messages = _normalize_messages(user_text, system, history)

    # Log the full message list (incl. system prompt) so config issues are
    # easy to spot. Truncated if too long.
    try:
        preview = json.dumps(messages, ensure_ascii=False)
        if len(preview) > 800:
            preview = preview[:800] + "...(truncated)"
        LOGGER.info("LLM request (%d msgs): %s", len(messages), preview)
    except Exception:
        LOGGER.info("LLM request: <unprintable>")

    last_err: Exception | None = None
    for attempt in range(3):
        client = AsyncOpenAI(
            api_key=api_key,
            base_url=cfg.llm_base_url,
            timeout=60.0,
        )
        try:
            resp = await client.chat.completions.create(
                model=cfg.llm_model,
                messages=messages,
                temperature=temperature if temperature is not None else cfg.llm_temperature,
                max_tokens=max_tokens if max_tokens is not None else cfg.llm_max_tokens,
            )
            content = resp.choices[0].message.content or ""
            LOGGER.info("LLM call ok (key=%s, model=%s, attempt=%d)",
                        _mask_key(api_key), cfg.llm_model, attempt + 1)
            return content.strip()
        except Exception as e:
            last_err = e
            LOGGER.warning("LLM call attempt %d failed: %s", attempt + 1, e)
            await asyncio.sleep(0.5 * (2 ** attempt))
        finally:
            try:
                await client.close()
            except Exception:
                pass
    raise RuntimeError(f"LLM call failed after retries: {last_err}")


async def aclose() -> None:
    """保留向后兼容的空函数（不再持有全局客户端）。"""
    return None