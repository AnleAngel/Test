"""音频格式兜底工具：读取任意 ffmpeg/sox 可解码的音频 → 16 kHz mono float32。"""

from __future__ import annotations

import io
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

LOGGER = logging.getLogger(__name__)

TARGET_SR = 16000


def _have_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def decode_to_pcm16k(audio_bytes: bytes, suffix: str = ".bin") -> tuple[np.ndarray, int]:
    """把任意格式音频字节流转成 (float32 ndarray, 16000)。"""
    if not audio_bytes:
        raise ValueError("empty audio bytes")

    if not _have_ffmpeg():
        try:
            import soundfile as sf
        except ImportError as e:
            raise RuntimeError(
                "ffmpeg not found and soundfile not available; install ffmpeg or soundfile"
            ) from e
        data, sr = sf.read(io.BytesIO(audio_bytes), dtype="float32", always_2d=False)
    else:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(audio_bytes)
            tmp = Path(f.name)
        try:
            cmd = [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(tmp),
                "-ac", "1", "-ar", str(TARGET_SR),
                "-f", "f32le", "-acodec", "pcm_f32le", "pipe:1",
            ]
            proc = subprocess.run(cmd, capture_output=True, check=True)
            data = np.frombuffer(proc.stdout, dtype=np.float32)
            sr = TARGET_SR
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"ffmpeg decode failed: {e.stderr.decode('utf-8', 'ignore')}") from e
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    if data.ndim > 1:
        data = data.mean(axis=1)

    if sr != TARGET_SR:
        try:
            import librosa
            data = librosa.resample(data, orig_sr=sr, target_sr=TARGET_SR)
            sr = TARGET_SR
        except Exception:
            pass

    return data.astype(np.float32), sr


def write_wav_bytes(pcm: np.ndarray, sr: int) -> bytes:
    """把 PCM ndarray 编码成 16-bit PCM WAV 字节流。"""
    import soundfile as sf
    buf = io.BytesIO()
    sf.write(buf, pcm, sr, format="wav", subtype="PCM_16")
    return buf.getvalue()