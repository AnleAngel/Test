"""集中配置加载。

优先级：环境变量 > config.yaml > config.example.yaml
所有路径均相对项目根目录解析；支持 ${var} 形式的占位符向后引用本文件其他键。
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore

LOGGER = logging.getLogger(__name__)


_PLACEHOLDER_RE = re.compile(r"\$\{([a-zA-Z_][a-zA-Z_0-9]*)\}")


def _resolve_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _env_path() -> Path:
    return _resolve_project_root() / ".env"


def _reload_dotenv(override: bool = True) -> bool:
    """从 G:\\Newproject\\.env 强制重新加载到 os.environ。

    - override=True（默认）会用 .env 的值覆盖 os.environ 中的同名变量，
      这样用户在启动后端后编辑 .env 也能立即生效，无需重启。
    - 文件不存在或 python-dotenv 未安装时返回 False。
    """
    if load_dotenv is None:
        LOGGER.warning("python-dotenv not installed; .env will not be loaded")
        return False
    path = _env_path()
    if not path.exists():
        LOGGER.warning(".env not found at %s", path)
        return False
    load_dotenv(path, override=override, encoding="utf-8")
    return True


def _expand_placeholders(node: Any, ctx: dict[str, Any]) -> Any:
    """Iteratively expand ${var} placeholders until stable.

    Single-pass is not enough when one placeholder's value itself contains
    another placeholder (e.g. tts_python=${gpt_sovits_project_root}/... where
    gpt_sovits_project_root=${__root__}/...). We loop until no further
    substitutions happen, also propagating expanded values back into ctx so
    later keys can reference earlier keys.
    """
    max_iter = 16

    def _one_pass(value: Any) -> Any:
        if isinstance(value, str):
            def repl(m: re.Match) -> str:
                key = m.group(1)
                val = ctx.get(key)
                return str(val) if val is not None else m.group(0)
            return _PLACEHOLDER_RE.sub(repl, value)
        if isinstance(value, dict):
            return {k: _one_pass(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_one_pass(v) for v in value]
        return value

    current = node
    for _ in range(max_iter):
        next_value = _one_pass(current)
        if next_value == current:
            break
        current = next_value
        # Propagate expanded string values back into ctx so subsequent
        # placeholders that reference this key see the expanded form.
        if isinstance(current, dict):
            for k, v in current.items():
                if isinstance(v, str) and k in ctx:
                    ctx[k] = v
    return current


@dataclass
class AppConfig:
    root: Path
    qwen_asr_model_path: Path
    gpt_sovits_project_root: Path
    backend_python: str
    tts_python: str
    backend_host: str = "127.0.0.1"
    backend_port: int = 8000
    tts_host: str = "127.0.0.1"
    tts_port: int = 9881
    tts_default_speaker: str | None = None
    tts_default_gpt_epoch: int | None = None
    tts_text_lang: str = "zh"
    tts_split_method: str = "cut5"
    llm_model: str = "deepseek-chat"
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_temperature: float = 0.7
    llm_max_tokens: int = 2048
    llm_system_prompt: str = "你是一个友好的中文语音助手，回答简洁、口语化，控制在 80 字以内。"
    # Conversation history persistence
    llm_history_enabled: bool = True
    llm_history_max_turns: int = 10
    llm_history_storage_dir: Path = field(default_factory=lambda: Path("logs/history"))
    llm_history_idle_ttl_days: int = 30
    llm_history_filename_template: str = "{month}-{day}_{hour:02d}-{minute:02d}-{second:02d}"
    llm_history_display_template: str = "{month}/{day} {hour:02d}:{minute:02d}"
    device: str = "cuda"
    asr_dtype: str = "bfloat16"
    tts_is_half: bool = True
    asr_max_new_tokens: int = 512
    asr_max_batch_size: int = 4
    max_audio_seconds: int = 60
    max_audio_bytes: int = 20 * 1024 * 1024
    raw: dict = field(default_factory=dict)


_CONFIG: AppConfig | None = None


def _to_path(root: Path, value: str) -> Path:
    p = Path(value)
    if not p.is_absolute():
        p = (root / p).resolve()
    return p


def _load_yaml(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"config.yaml root must be a mapping, got {type(data).__name__}")
    return data


def _apply_env_overrides(cfg: AppConfig, data: dict) -> None:
    env_map = {
        "QWEN_ASR_MODEL_PATH": "qwen_asr_model_path",
        "GPT_SOVITS_PROJECT_ROOT": "gpt_sovits_project_root",
        "BACKEND_PORT": "backend_port",
        "TTS_PORT": "tts_port",
        "TTS_PYTHON": "tts_python",
        "BACKEND_PYTHON": "backend_python",
    }
    for env_key, attr in env_map.items():
        v = os.environ.get(env_key)
        if v is None or v == "":
            continue
        if attr.endswith("_path") or attr == "qwen_asr_model_path" or attr == "gpt_sovits_project_root":
            setattr(cfg, attr, _to_path(cfg.root, v))
        elif attr in ("backend_port", "tts_port"):
            setattr(cfg, attr, int(v))
        else:
            setattr(cfg, attr, v)
        data[attr] = v


def get_config() -> AppConfig:
    global _CONFIG
    if _CONFIG is not None:
        return _CONFIG

    root = _resolve_project_root()

    # Note: .env is loaded explicitly by callers that need fresh secrets
    # (see _reload_dotenv in app.llm_client and app.main lifespan).
    # We deliberately do NOT call load_dotenv here so that LLM api_key
    # edits made after startup take effect on the next request without
    # requiring a backend restart.

    cfg_path = root / "config.yaml"
    if not cfg_path.exists():
        cfg_path = root / "config.example.yaml"

    data = _load_yaml(cfg_path)

    placeholders_ctx = dict(data)
    placeholders_ctx["__root__"] = str(root)
    expanded = _expand_placeholders(data, placeholders_ctx)

    cfg = AppConfig(
        root=root,
        qwen_asr_model_path=_to_path(root, expanded.get("qwen_asr_model_path", "")),
        gpt_sovits_project_root=_to_path(root, expanded.get("gpt_sovits_project_root", "")),
        backend_python=expanded.get("backend_python", "") or "",
        tts_python=expanded.get("tts_python", "") or "",
        backend_host=expanded.get("backend_host", "127.0.0.1"),
        backend_port=int(expanded.get("backend_port", 8000)),
        tts_host=expanded.get("tts_host", "127.0.0.1"),
        tts_port=int(expanded.get("tts_port", 9881)),
        tts_default_speaker=expanded.get("tts_default_speaker"),
        tts_default_gpt_epoch=expanded.get("tts_default_gpt_epoch"),
        tts_text_lang=expanded.get("tts_text_lang", "zh"),
        tts_split_method=expanded.get("tts_split_method", "cut5"),
        llm_model=expanded.get("llm_model", "deepseek-chat"),
        llm_base_url=expanded.get("llm_base_url", "https://api.deepseek.com/v1"),
        llm_temperature=float(expanded.get("llm_temperature", 0.7)),
        llm_max_tokens=int(expanded.get("llm_max_tokens", 2048)),
        llm_system_prompt=expanded.get(
            "llm_system_prompt",
            "你是一个友好的中文语音助手，回答简洁、口语化，控制在 80 字以内。",
        ),
        # Conversation history persistence
        llm_history_enabled=bool(expanded.get("llm_history_enabled", True)),
        llm_history_max_turns=int(expanded.get("llm_history_max_turns", 10)),
        llm_history_storage_dir=_to_path(
            root, str(expanded.get("llm_history_storage_dir", "logs/history"))),
        llm_history_idle_ttl_days=int(expanded.get("llm_history_idle_ttl_days", 30)),
        llm_history_filename_template=expanded.get(
            "llm_history_filename_template", "{month}-{day}_{hour:02d}-{minute:02d}-{second:02d}"),
        llm_history_display_template=expanded.get(
            "llm_history_display_template", "{month}/{day} {hour:02d}:{minute:02d}"),
        device=expanded.get("device", "cuda"),
        asr_dtype=expanded.get("asr_dtype", "bfloat16"),
        tts_is_half=bool(expanded.get("tts_is_half", True)),
        asr_max_new_tokens=int(expanded.get("asr_max_new_tokens", 512)),
        asr_max_batch_size=int(expanded.get("asr_max_batch_size", 4)),
        max_audio_seconds=int(expanded.get("max_audio_seconds", 60)),
        max_audio_bytes=int(expanded.get("max_audio_bytes", 20 * 1024 * 1024)),
        raw=expanded,
    )

    _apply_env_overrides(cfg, expanded)
    _CONFIG = cfg
    return cfg


def reload_config() -> AppConfig:
    global _CONFIG
    _CONFIG = None
    return get_config()