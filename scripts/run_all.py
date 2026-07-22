"""一键启动编排器。

- 读 config.yaml，解析 ${var} 占位符
- 用配置的 tts_python 启动 tts_service/server.py（后台，日志→logs/tts.log）
- 等待 TTS /health 返回 ok（最多 60s）
- 在前台启动 uvicorn（app.main:APP，日志→logs/backend.log）
- Ctrl-C 时关闭两者
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import yaml
import httpx

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"
LOGS.mkdir(exist_ok=True)


_PLACEHOLDER_RE = re.compile(r"\$\{([a-zA-Z_][a-zA-Z_0-9]*)\}")


def expand(node, ctx):
    """Iteratively expand ${var} placeholders until stable.

    Mirrors app.config._expand_placeholders. Single-pass fails when a key's
    value contains another placeholder (e.g. tts_python=${gpt_sovits_project_root}/...
    where gpt_sovits_project_root itself starts with ${__root__}). We loop until
    stable and propagate expanded values back into ctx.
    """
    max_iter = 16
    current = node
    for _ in range(max_iter):
        if isinstance(current, str):
            next_value = _PLACEHOLDER_RE.sub(
                lambda m: str(ctx.get(m.group(1), m.group(0))), current)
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


def load_config(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    data["__root__"] = str(ROOT)
    return expand(data, data)


def resolve_tts_python(cfg: dict) -> str:
    val = cfg.get("tts_python", "").strip()
    if val:
        p = Path(val)
        if not p.is_absolute():
            p = (ROOT / p).resolve()
        return str(p)
    raise RuntimeError("config.yaml 缺少 tts_python 字段")


def resolve_backend_python(cfg: dict) -> str:
    val = cfg.get("backend_python", "").strip()
    if val:
        p = Path(val)
        if not p.is_absolute():
            p = (ROOT / p).resolve()
        return str(p)
    venv_py = ROOT / ".venv" / "Scripts" / "python.exe"
    if venv_py.exists():
        return str(venv_py)
    return sys.executable


def wait_health(url: str, timeout: float = 90.0) -> bool:
    start = time.time()
    while time.time() - start < timeout:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(1.0)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-tts", action="store_true", help="跳过 TTS 启动（用于调试）")
    args = ap.parse_args()

    cfg_path = ROOT / "config.yaml"
    if not cfg_path.exists():
        cfg_path = ROOT / "config.example.yaml"
        print(f"[run_all] config.yaml 不存在，使用 {cfg_path.name} 作为模板")
    cfg = load_config(cfg_path)

    backend_py = resolve_backend_python(cfg)
    tts_py = resolve_tts_python(cfg)
    backend_host = cfg.get("backend_host", "127.0.0.1")
    backend_port = int(cfg.get("backend_port", 8000))
    tts_host = cfg.get("tts_host", "127.0.0.1")
    tts_port = int(cfg.get("tts_port", 9881))

    print(f"[run_all] project root: {ROOT}")
    print(f"[run_all] backend python: {backend_py}")
    print(f"[run_all] tts python:     {tts_py}")
    print(f"[run_all] gpt_sovits_project_root: {cfg['gpt_sovits_project_root']}")
    print(f"[run_all] backend http://{backend_host}:{backend_port}")
    print(f"[run_all] tts     http://{tts_host}:{tts_port}")

    tts_proc: subprocess.Popen | None = None
    backend_log = open(LOGS / "backend.log", "ab", buffering=0)

    if not args.skip_tts:
        if not Path(tts_py).exists():
            print(f"[run_all] 找不到 TTS 解释器: {tts_py}")
            return 2

        tts_log = open(LOGS / "tts.log", "ab", buffering=0)
        tts_cmd = [tts_py, "-B", str(ROOT / "tts_service" / "server.py")]

        # Make ffmpeg reachable for the TTS subprocess. The GPT-SoVITS
        # project ships ffmpeg.exe at its root; tools/my_utils.load_audio
        # shells out to it.
        tts_env = os.environ.copy()
        gpt_root = Path(cfg["gpt_sovits_project_root"])
        ffmpeg_exe = gpt_root / "ffmpeg.exe"
        ffprobe_exe = gpt_root / "ffprobe.exe"
        path_addons = []
        if ffmpeg_exe.exists():
            path_addons.append(str(gpt_root))
        tts_env["PATH"] = ";".join(path_addons + [tts_env.get("PATH", "")]) if path_addons else tts_env.get("PATH", "")

        print(f"[run_all] launching TTS: {' '.join(tts_cmd)}")
        # IMPORTANT: TTS must run with CWD = GPT-SoVITS parent. The bundled
        # GPT-SoVITS code hard-codes many relative paths like
        # "GPT_SoVITS/text/G2PWModel" in chinese2.py / inference_webui.py /
        # TTS.py (23 occurrences) that resolve relative to that parent dir.
        # Without this, chinese2 tries to download G2PWModel from a now-404
        # Baidu BCE URL and /tts returns 500.
        tts_proc = subprocess.Popen(
            tts_cmd,
            cwd=str(gpt_root),
            stdout=tts_log,
            stderr=subprocess.STDOUT,
            env=tts_env,
        )
        (LOGS / "tts.pid").write_text(str(tts_proc.pid), encoding="utf-8")

        print("[run_all] waiting for TTS /health ...")
        if not wait_health(f"http://{tts_host}:{tts_port}/health", timeout=120.0):
            print("[run_all] TTS 启动超时。查看 logs/tts.log")
            if tts_proc.poll() is None:
                tts_proc.terminate()
            return 3
        print("[run_all] TTS ready")

    backend_cmd = [
        backend_py, "-m", "uvicorn", "app.main:APP",
        "--host", backend_host, "--port", str(backend_port), "--log-level", "info",
    ]
    print(f"[run_all] launching backend: {' '.join(backend_cmd)}")
    try:
        backend_proc = subprocess.Popen(
            backend_cmd,
            cwd=str(ROOT),
            stdout=backend_log,
            stderr=subprocess.STDOUT,
            env={**os.environ},
        )
        (LOGS / "backend.pid").write_text(str(backend_proc.pid), encoding="utf-8")
    except FileNotFoundError as e:
        print(f"[run_all] 无法启动后端: {e}")
        if tts_proc:
            tts_proc.terminate()
        return 4

    def shutdown(_signum, _frame):
        print("\n[run_all] shutting down ...")
        if backend_proc.poll() is None:
            try:
                backend_proc.terminate()
            except Exception:
                pass
        if tts_proc and tts_proc.poll() is None:
            try:
                tts_proc.terminate()
            except Exception:
                pass

    if sys.platform == "win32":
        signal.signal(signal.SIGINT, shutdown)
        signal.signal(signal.SIGBREAK, shutdown)

    try:
        rc = backend_proc.wait()
        return rc
    finally:
        shutdown(None, None)
        try:
            (LOGS / "tts.pid").unlink(missing_ok=True)
        except Exception:
            pass
        try:
            (LOGS / "backend.pid").unlink(missing_ok=True)
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())