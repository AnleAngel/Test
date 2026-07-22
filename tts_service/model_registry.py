import re
import wave
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union


def _wav_duration(path: Path) -> Optional[float]:
    try:
        with wave.open(str(path), "rb") as w:
            frames = w.getnframes()
            rate = w.getframerate()
            if rate <= 0:
                return None
            return frames / float(rate)
    except Exception:
        return None


def _parse_transcripts(text_file: Path) -> Dict[str, str]:
    transcripts: Dict[str, str] = {}
    if not text_file.exists():
        return transcripts
    with open(text_file, "r", encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 4:
                transcripts[parts[0]] = parts[3]
    return transcripts


def _pick_reference(
    speaker_logs: Path,
    wav_dirname: str,
    text_filename: str,
    min_seconds: float,
    max_seconds: float,
) -> Tuple[Optional[str], str, str]:
    if not speaker_logs.exists():
        return None, "", "zh"
    wav_dir = speaker_logs / wav_dirname
    text_file = speaker_logs / text_filename
    transcripts = _parse_transcripts(text_file)
    if not wav_dir.exists():
        return None, "", "zh"

    candidates: List[Tuple[Path, float, str]] = []
    for wav_path in sorted(wav_dir.glob("*.wav")):
        duration = _wav_duration(wav_path)
        if duration is None:
            continue
        if duration < min_seconds or duration > max_seconds:
            continue
        text = transcripts.get(wav_path.name, "").strip()
        candidates.append((wav_path, duration, text))

    for path, _, text in candidates:
        if text:
            return str(path), text, "zh"

    if candidates:
        path, _, text = candidates[0]
        return str(path), text, "zh"

    return None, "", "zh"


def scan_models(
    project_root: Path,
    weight_subdir: str,
    sovits_subdir: str,
    logs_subdir: str = "logs",
    ref_audio_dirname: str = "5-wav32k",
    ref_text_filename: str = "2-name2text.txt",
    ref_min_seconds: float = 3.0,
    ref_max_seconds: float = 10.0,
) -> Dict[str, Dict]:
    gpt_dir = project_root / weight_subdir
    sovits_dir = project_root / sovits_subdir
    logs_dir = project_root / logs_subdir

    gpt_by_speaker: Dict[str, List[Tuple[int, str]]] = {}
    if gpt_dir.exists():
        for f in gpt_dir.glob("*.ckpt"):
            m = re.match(r"^(.+)-e(\d+)\.ckpt$", f.name)
            if not m:
                continue
            speaker = m.group(1)
            epoch = int(m.group(2))
            gpt_by_speaker.setdefault(speaker, []).append((epoch, str(f.resolve())))

    sovits_by_speaker: Dict[str, List[Tuple[int, int, str]]] = {}
    if sovits_dir.exists():
        for f in sovits_dir.glob("*.pth"):
            m = re.match(r"^(.+)_e(\d+)_s(\d+)\.pth$", f.name)
            if not m:
                continue
            speaker = m.group(1)
            epoch = int(m.group(2))
            step = int(m.group(3))
            sovits_by_speaker.setdefault(speaker, []).append((epoch, step, str(f.resolve())))

    speakers = set(gpt_by_speaker.keys()) & set(sovits_by_speaker.keys())

    models: Dict[str, Dict] = {}
    for speaker in speakers:
        gpt_sorted = sorted(gpt_by_speaker[speaker], key=lambda x: x[0])
        sovits_sorted = sorted(sovits_by_speaker[speaker], key=lambda x: (x[0], x[1]))
        default_gpt_epoch = max(e for e, _ in gpt_sorted)
        default_sovits_epoch, default_sovits_step, _ = sovits_sorted[-1]
        ref_audio, ref_text, ref_lang = _pick_reference(
            logs_dir / speaker,
            ref_audio_dirname,
            ref_text_filename,
            ref_min_seconds,
            ref_max_seconds,
        )
        models[speaker] = {
            "gpt_checkpoints": [
                {"epoch": e, "path": p} for e, p in gpt_sorted
            ],
            "sovits_checkpoints": [
                {"epoch": e, "step": s, "path": p} for e, s, p in sovits_sorted
            ],
            "default_gpt_epoch": default_gpt_epoch,
            "default_sovits_epoch": default_sovits_epoch,
            "default_sovits_step": default_sovits_step,
            "ref_audio_path": ref_audio,
            "ref_text": ref_text,
            "ref_lang": ref_lang,
        }
    return models


def pick_speaker(models: Dict[str, Dict], preferred: Optional[str] = None) -> str:
    if preferred and preferred in models:
        return preferred
    if preferred:
        for spk in models:
            if spk == preferred:
                return spk
    best = max(
        models.items(),
        key=lambda kv: (len(kv[1]["gpt_checkpoints"]), len(kv[1]["sovits_checkpoints"]), kv[0]),
    )
    return best[0]


def resolve_request(
    models: Dict[str, Dict],
    speaker: str,
    gpt_epoch: Optional[int],
) -> Tuple[str, int, int, str, str]:
    if speaker not in models:
        raise KeyError(f"unknown speaker: {speaker}")
    info = models[speaker]
    gpt_epochs = [c["epoch"] for c in info["gpt_checkpoints"]]
    if gpt_epoch is None:
        gpt_epoch = info["default_gpt_epoch"]
    if gpt_epoch not in gpt_epochs:
        raise KeyError(f"speaker {speaker} has no GPT epoch {gpt_epoch}; available {gpt_epochs}")
    gpt_path = next(c["path"] for c in info["gpt_checkpoints"] if c["epoch"] == gpt_epoch)
    sovits_entry = info["sovits_checkpoints"][-1]
    sovits_epoch = sovits_entry["epoch"]
    sovits_path = sovits_entry["path"]
    return gpt_path, sovits_path, sovits_epoch, info["ref_audio_path"], info["ref_text"], info["ref_lang"]


def resolve_paths(models: Dict[str, Dict], speaker: str, gpt_epoch: Optional[int]):
    gpt_path, sovits_path, sovits_epoch, ref_audio, ref_text, ref_lang = resolve_request(
        models, speaker, gpt_epoch
    )
    return {
        "gpt_path": gpt_path,
        "sovits_path": sovits_path,
        "sovits_epoch": sovits_epoch,
        "ref_audio_path": ref_audio,
        "ref_text": ref_text,
        "ref_lang": ref_lang,
    }