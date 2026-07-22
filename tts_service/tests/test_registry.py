"""Sanity test: scan models without loading weights."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "newproject"))

import yaml
from model_registry import scan_models, resolve_paths

cfg = yaml.safe_load(open(ROOT / "newproject" / "config.yaml", "r", encoding="utf-8"))
models = scan_models(
    ROOT,
    weight_subdir=cfg["weight_subdir"],
    sovits_subdir=cfg["sovits_subdir"],
    ref_audio_dirname=cfg["ref_audio_dirname"],
    ref_text_filename=cfg["ref_text_filename"],
    ref_min_seconds=cfg["ref_audio_min_seconds"],
    ref_max_seconds=cfg["ref_audio_max_seconds"],
)

print(f"discovered {len(models)} paired speaker(s):")
for spk, info in models.items():
    print(f"  - {spk}")
    print(f"      GPT epochs: {[c['epoch'] for c in info['gpt_checkpoints']]}")
    print(f"      SoVITS epochs: {[c['epoch'] for c in info['sovits_checkpoints']]}")
    print(f"      default gpt_epoch: {info['default_gpt_epoch']}")
    print(f"      ref_audio: {info['ref_audio_path']}")
    print(f"      ref_text : {(info['ref_text'] or '').strip()[:60]!r}")
    paths = resolve_paths(models, spk, info["default_gpt_epoch"])
    for key in ("gpt_path", "sovits_path", "ref_audio_path"):
        assert Path(paths[key]).exists(), f"missing: {paths[key]}"
    print("      [ok] all files exist")

if not models:
    raise SystemExit("no paired models; check GPT_weights_v2 + SoVITS_weights_v2 naming")