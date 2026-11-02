"""Isolated Pocket TTS worker (``data/voice_lab/pocket`` Python).

Same streaming PCM protocol as ``tts_worker.py``, plus ``op: export`` to cache a
voice prompt as ``.safetensors`` (kv-cache) for fast reload.

Protocol (stdin, one JSON object per line):
  synth:  {"engine":"pocket","text":"...","voice":"<path|name|pk_*>","speed":1.0}
  export: {"engine":"pocket","op":"export","src":"<audio>","dest":"<out.safetensors>"}

Stdout for synth: ``{"sr": N}\\n`` then <uint32 LE n><n bytes int16 PCM>… n==0.
Stdout for export: ``{"ok": true, "path": "..."}\\n`` then n==0.
"""

from __future__ import annotations

import json
import os
import struct
import sys
from pathlib import Path

import numpy as np

_model = None
_states: dict[str, object] = {}


def _out(b: bytes) -> None:
    sys.stdout.buffer.write(b)
    sys.stdout.buffer.flush()


def _i16(x: np.ndarray) -> bytes:
    return (np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _language() -> str:
    return (os.environ.get("FRIDAY_POCKET_LANGUAGE") or "english").strip() or "english"


def _get_model():
    global _model
    if _model is None:
        from pocket_tts import TTSModel

        lang = _language()
        try:
            _model = TTSModel.load_model(language=lang)
        except TypeError:
            # Older pocket-tts may not take language=
            _model = TTSModel.load_model()
    return _model


def _resolve_voice_arg(voice: str | None) -> str:
    v = (voice or "").strip() or "alba"
    # pk_* → look next to voices dir via FRIDAY_POCKET_VOICES
    if v.lower().startswith("pk_") and not v.endswith(".safetensors"):
        root = Path(
            os.environ.get(
                "FRIDAY_POCKET_VOICES",
                Path(__file__).resolve().parents[2] / "data" / "voice_lab" / "voices",
            )
        )
        cand = root / f"{v.lower()}.safetensors"
        if cand.is_file():
            return str(cand.resolve())
    return v


def _get_state(voice_ref: str):
    key = voice_ref
    if key not in _states:
        model = _get_model()
        _states[key] = model.get_state_for_audio_prompt(voice_ref)
    return _states[key]


def _synth(req: dict) -> None:
    model = _get_model()
    voice_ref = _resolve_voice_arg(req.get("voice"))
    state = _get_state(voice_ref)
    text = str(req.get("text") or "").strip()
    if not text:
        raise ValueError("empty text")
    audio = model.generate_audio(state, text)
    # torch Tensor → numpy float
    if hasattr(audio, "detach"):
        audio = audio.detach().cpu().numpy()
    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    sr = int(getattr(model, "sample_rate", 24000) or 24000)
    speed = float(req.get("speed") or 1.0)
    if speed and abs(speed - 1.0) > 0.02:
        # Crude resample for rate prefs (Pocket has no native speed knob).
        n = max(1, int(len(samples) / speed))
        samples = np.interp(
            np.linspace(0, len(samples) - 1, n),
            np.arange(len(samples)),
            samples,
        ).astype(np.float32)
    _out((json.dumps({"sr": sr}) + "\n").encode())
    # Stream in ~0.25s chunks so the parent can start WAV assembly early.
    hop = max(sr // 4, 1)
    for i in range(0, len(samples), hop):
        chunk = samples[i : i + hop]
        b = _i16(chunk)
        _out(struct.pack("<I", len(b)) + b)


def _export(req: dict) -> None:
    from pocket_tts import export_model_state

    src = Path(str(req.get("src") or ""))
    dest = Path(str(req.get("dest") or ""))
    if not src.is_file():
        raise FileNotFoundError(f"sample missing: {src}")
    if not dest.parent.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
    model = _get_model()
    state = model.get_state_for_audio_prompt(str(src.resolve()))
    export_model_state(state, str(dest.resolve()))
    # Prefer the exported file for later synths
    _states[str(dest.resolve())] = state
    if dest.stem.startswith("pk_"):
        _states[dest.stem] = state
    _out((json.dumps({"ok": True, "path": str(dest.resolve()), "sr": 0}) + "\n").encode())


def main() -> int:
    _out(
        (
            json.dumps(
                {
                    "ready": True,
                    "engines": ["pocket"],
                    "language": _language(),
                }
            )
            + "\n"
        ).encode()
    )
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            op = str(req.get("op") or "synth").strip().lower()
            if op == "export":
                _export(req)
            elif req.get("engine") in (None, "pocket"):
                _synth(req)
            else:
                raise ValueError("unknown engine")
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"pocket worker error: {type(exc).__name__}: {exc}\n")
            sys.stderr.flush()
            _out((json.dumps({"sr": 0, "error": str(exc)[:300]}) + "\n").encode())
        _out(struct.pack("<I", 0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
