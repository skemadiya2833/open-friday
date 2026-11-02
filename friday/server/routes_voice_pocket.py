"""Pocket TTS — setup, list, clone, delete cached custom voices."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

router = APIRouter(tags=["voice-pocket"])

_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9 _-]{0,40}$")


@router.get("/api/voice/pocket/status")
def pocket_status() -> dict[str, Any]:
    from friday.voice.pocket import status

    return {"ok": True, **status()}


@router.post("/api/voice/pocket/setup")
def pocket_setup() -> dict[str, Any]:
    from friday.voice.pocket import ensure_pocket_env, status

    steps: list[str] = []

    def on_progress(msg: str) -> None:
        steps.append(msg)

    result = ensure_pocket_env(on_progress=on_progress)
    out = result.as_dict()
    out["status"] = status()
    out["progress"] = steps
    if not result.ok:
        raise HTTPException(503, result.message)
    return out


@router.get("/api/voice/pocket/voices")
def pocket_voices() -> dict[str, Any]:
    from friday.voice.pocket import list_cached_voices, pocket_ready

    return {
        "ok": True,
        "ready": pocket_ready(),
        "voices": list_cached_voices(),
    }


@router.post("/api/voice/pocket/clone")
async def pocket_clone(
    file: UploadFile = File(...),
    name: str = Form("custom"),
) -> dict[str, Any]:
    """Upload a short clean speech sample → cached ``pk_*`` .safetensors voice."""
    from friday.voice.pocket import clone_voice_from_audio

    label = (name or "custom").strip()
    if not _NAME_RE.match(label):
        raise HTTPException(
            400, "Name must start with a letter (letters, digits, space, _-)."
        )
    max_bytes = 25 * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(400, "Empty audio upload")
    if len(data) > max_bytes:
        raise HTTPException(413, "Sample too large (limit 25 MB)")
    suffix = Path(file.filename or "sample.wav").suffix.lower() or ".wav"
    if suffix not in {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".webm"}:
        suffix = ".wav"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"sample{suffix}"
        src.write_bytes(data)
        result = clone_voice_from_audio(src, name=label)
    if not result.get("ok"):
        raise HTTPException(503, result.get("error") or "Clone failed")
    return result


@router.delete("/api/voice/pocket/voices/{voice_id}")
def pocket_delete(voice_id: str) -> dict[str, Any]:
    from friday.voice.pocket import delete_voice

    result = delete_voice(voice_id)
    if not result.get("ok"):
        raise HTTPException(404, result.get("error") or "Voice not found")
    return result
