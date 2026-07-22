import argparse
import sys
from io import BytesIO
from pathlib import Path

import soundfile as sf

THIS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(THIS_DIR))

import server
from model_registry import resolve_paths


def main():
    parser = argparse.ArgumentParser(description="one-shot TTS using server pipeline")
    parser.add_argument("--text", required=True)
    parser.add_argument("--speaker", default=server.DEFAULT_SPEAKER)
    parser.add_argument("--gpt_epoch", type=int, default=None)
    parser.add_argument("--text_lang", default="zh")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    if args.speaker not in server.MODELS:
        raise SystemExit(f"unknown speaker: {args.speaker}; available: {list(server.MODELS.keys())}")

    gpt_epoch = args.gpt_epoch or server.MODELS[args.speaker]["default_gpt_epoch"]
    paths = resolve_paths(server.MODELS, args.speaker, gpt_epoch)

    with server.INFER_LOCK:
        server._switch_model(args.speaker, gpt_epoch)
        if not paths["ref_audio_path"]:
            raise SystemExit(f"speaker {args.speaker} has no reference audio")
        req = {
            "text": args.text,
            "text_lang": args.text_lang.lower(),
            "ref_audio_path": paths["ref_audio_path"],
            "prompt_text": paths["ref_text"],
            "prompt_lang": paths["ref_lang"],
            "top_k": 5,
            "top_p": 1.0,
            "temperature": 1.0,
            "text_split_method": "cut5",
            "speed_factor": 1.0,
            "return_fragment": False,
        }
        gen = server.TTS_PIPELINE.run(req)
        sr, audio = next(gen)

    sf.write(args.output, audio, sr)
    print(f"saved {args.output} (sr={sr}, samples={len(audio)}, speaker={args.speaker}, gpt_epoch={gpt_epoch})")


if __name__ == "__main__":
    main()