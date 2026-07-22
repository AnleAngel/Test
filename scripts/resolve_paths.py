"""Print config.yaml keys as KEY=VALUE lines for batch files to consume.

Usage from .bat:

    for /f "usebackq tokens=1,* delims==" %%a in (^
        `python scripts\resolve_paths.py`^) do set "%%a=%%b"

Output keys (only the ones actually set in config):
    tts_python
    backend_python
    backend_host
    backend_port
    tts_host
    tts_port
    qwen_asr_model_path
    gpt_sovits_project_root

Empty / missing values are omitted. Paths are normalized to absolute
Windows backslash form.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError as e:
    print(f"[resolve_paths] PyYAML missing: {e}", file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
PLACE = re.compile(r"\$\{([a-zA-Z_][a-zA-Z_0-9_]*)\}")

KEYS = (
    "tts_python",
    "backend_python",
    "backend_host",
    "backend_port",
    "tts_host",
    "tts_port",
    "qwen_asr_model_path",
    "gpt_sovits_project_root",
)


def expand(node, ctx):
    """Iteratively expand ${var} placeholders. Mirrors app.config._expand_placeholders.

    Single-pass fails when a key's value contains another placeholder
    (e.g. tts_python=${gpt_sovits_project_root}/..., where gpt_sovits_project_root
    itself starts with ${__root__}). We loop until stable and propagate
    expanded values back into ctx.
    """
    max_iter = 16
    current = node
    for _ in range(max_iter):
        if isinstance(current, str):
            next_value = PLACE.sub(lambda m: str(ctx.get(m.group(1), m.group(0))), current)
        elif isinstance(current, dict):
            next_value = {k: expand(v, ctx) for k, v in current.items()}
        elif isinstance(current, list):
            next_value = [expand(v, ctx) for v in current]
        else:
            return current
        if next_value == current:
            break
        current = next_value
        if isinstance(current, dict):
            for k, v in current.items():
                if isinstance(v, str) and k in ctx:
                    ctx[k] = v
    return current


def _normalize(value, root: Path) -> str:
    p = Path(str(value))
    if not p.is_absolute():
        p = (root / p).resolve()
    return str(p).replace("/", "\\")


def main() -> int:
    cfg_path = ROOT / "config.yaml"
    if not cfg_path.exists():
        cfg_path = ROOT / "config.example.yaml"
    if not cfg_path.exists():
        print(f"[resolve_paths] no config found under {ROOT}", file=sys.stderr)
        return 1
    with open(cfg_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    data["__root__"] = str(ROOT)
    data = expand(data, data)

    for key in KEYS:
        val = data.get(key)
        if val is None or val == "":
            continue
        if key.endswith("_path") or key in ("tts_python", "backend_python"):
            try:
                s = _normalize(val, ROOT)
            except Exception:
                s = str(val)
        else:
            s = str(val)
        sys.stdout.write(f"{key}={s}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())