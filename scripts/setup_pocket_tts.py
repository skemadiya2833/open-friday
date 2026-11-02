"""Create data/voice_lab/pocket venv and install pocket-tts (CPU).

Usage (from repo root):
  friday_env\\Scripts\\python.exe scripts\\setup_pocket_tts.py
  friday_env\\Scripts\\python.exe scripts\\setup_pocket_tts.py --clone path\\to\\sample.wav --name Piegi
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description="Setup Pocket TTS + optional voice clone")
    ap.add_argument("--clone", type=Path, help="Audio sample to clone (wav/mp3)")
    ap.add_argument("--name", default="custom", help="Voice name → pk_<slug>")
    args = ap.parse_args()

    from friday.voice.pocket import clone_voice_from_audio, ensure_pocket_env, status

    def log(msg: str) -> None:
        print(msg, flush=True)

    boot = ensure_pocket_env(on_progress=log)
    print(boot.message)
    if not boot.ok:
        return 1
    print(status())
    if args.clone:
        result = clone_voice_from_audio(args.clone, name=args.name, on_progress=log)
        print(result)
        return 0 if result.get("ok") else 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
