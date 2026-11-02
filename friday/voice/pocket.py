"""Pocket TTS — local CPU voice cloning with cached .safetensors presets.

Clone once from a short WAV → ``data/voice_lab/voices/pk_<id>.safetensors``,
then speak with voice id ``pk_<id>`` (same habit as ``af_heart``).

Runs in an isolated interpreter under ``data/voice_lab/pocket`` so the main
Friday env and the Kokoro/Piper ONNX worker stay free of PyTorch.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

Progress = Callable[[str], None]

_VOICE_ID_RE = re.compile(r"^pk_[a-z][a-z0-9_]{0,31}$")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _data_dir() -> Path:
    try:
        from friday.config import DATA_DIR

        return Path(DATA_DIR)
    except Exception:  # noqa: BLE001
        return Path(__file__).resolve().parents[2] / "data"


def voices_dir() -> Path:
    p = _data_dir() / "voice_lab" / "voices"
    p.mkdir(parents=True, exist_ok=True)
    return p


def samples_dir() -> Path:
    p = voices_dir() / "samples"
    p.mkdir(parents=True, exist_ok=True)
    return p


def pocket_root() -> Path:
    return _data_dir() / "voice_lab" / "pocket"


def default_pocket_python() -> Path:
    env = (os.environ.get("FRIDAY_POCKET_PYTHON") or "").strip()
    if env:
        return Path(env)
    root = pocket_root()
    win = root / "Scripts" / "python.exe"
    if win.is_file():
        return win
    return root / "bin" / "python"


def pocket_language() -> str:
    return (os.environ.get("FRIDAY_POCKET_LANGUAGE") or "english").strip() or "english"


def is_pocket_voice_id(voice: str | None) -> bool:
    v = (voice or "").strip().lower()
    if not v:
        return False
    if _VOICE_ID_RE.match(v):
        return True
    # Absolute / relative cached file
    if v.endswith(".safetensors") or v.endswith(".wav") or v.endswith(".mp3"):
        return True
    return False


def slugify_voice_name(name: str) -> str:
    base = _SLUG_RE.sub("_", (name or "").strip().lower()).strip("_")
    if not base:
        base = "custom"
    if not base[0].isalpha():
        base = "v_" + base
    return f"pk_{base[:28]}"


def voice_path(voice_id: str) -> Path:
    vid = (voice_id or "").strip().lower()
    if not vid.startswith("pk_"):
        vid = slugify_voice_name(vid)
    return voices_dir() / f"{vid}.safetensors"


def resolve_voice_ref(voice: str | None) -> str | None:
    """Return a path/name Pocket's get_state_for_audio_prompt understands."""
    v = (voice or "").strip()
    if not v:
        return None
    if v.endswith((".safetensors", ".wav", ".mp3", ".flac", ".ogg")):
        p = Path(v)
        return str(p.resolve()) if p.is_file() else None
    low = v.lower()
    if _VOICE_ID_RE.match(low):
        p = voice_path(low)
        return str(p.resolve()) if p.is_file() else None
    # Built-in catalog name (alba, anna, …)
    if re.fullmatch(r"[a-z][a-z0-9_]{0,40}", low):
        return low
    return None


def list_cached_voices() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    root = voices_dir()
    for path in sorted(root.glob("pk_*.safetensors")):
        out.append(
            {
                "id": path.stem,
                "path": str(path),
                "bytes": path.stat().st_size,
                "mtime": path.stat().st_mtime,
            }
        )
    return out


def pocket_ready() -> bool:
    py = default_pocket_python()
    if not py.is_file():
        return False
    try:
        r = subprocess.run(
            [str(py), "-c", "import pocket_tts; print('ok')"],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        return r.returncode == 0 and "ok" in (r.stdout or "")
    except Exception:  # noqa: BLE001
        return False


def status() -> dict[str, Any]:
    py = default_pocket_python()
    return {
        "ready": pocket_ready(),
        "python": str(py) if py.is_file() else "",
        "language": pocket_language(),
        "voices": list_cached_voices(),
        "voices_dir": str(voices_dir()),
    }


@dataclass
class BootstrapResult:
    ok: bool
    message: str
    steps: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "message": self.message, "steps": list(self.steps)}


def _which_python312() -> str | None:
    from shutil import which

    py_launcher = which("py")
    if py_launcher:
        for ver in ("3.12", "3.11", "3.13"):
            try:
                out = subprocess.run(
                    [py_launcher, f"-{ver}", "-c", "import sys; print(sys.executable)"],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                if out.returncode == 0 and out.stdout.strip():
                    return out.stdout.strip()
            except Exception:  # noqa: BLE001
                pass
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python"
    for name in ("Python312", "Python311", "Python313"):
        cand = local / name / "python.exe"
        if cand.is_file():
            return str(cand)
    # Reuse Kokoro worker interpreter if present (3.12).
    kokoro_py = _data_dir() / "voice_lab" / "tts" / "Scripts" / "python.exe"
    if kokoro_py.is_file():
        return str(kokoro_py)
    if sys.version_info[:2] >= (3, 10) and sys.version_info[:2] < (3, 14):
        return sys.executable
    return None


def ensure_pocket_env(*, on_progress: Progress | None = None) -> BootstrapResult:
    """Create ``data/voice_lab/pocket`` venv and install ``pocket-tts`` (CPU torch)."""
    log = on_progress or (lambda _m: None)
    steps: list[str] = []
    root = pocket_root()
    py = default_pocket_python()
    try:
        if not py.is_file():
            base = _which_python312()
            if not base:
                return BootstrapResult(
                    False,
                    "Need Python 3.11–3.13 to create the Pocket TTS venv.",
                    steps,
                )
            log(f"Creating Pocket venv with {base}")
            root.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [base, "-m", "venv", str(root)],
                check=True,
                capture_output=True,
                text=True,
            )
            py = default_pocket_python()
            steps.append(f"venv:{py}")
        else:
            steps.append(f"venv-exists:{py}")

        if pocket_ready():
            msg = "Pocket TTS already installed"
            log(msg)
            return BootstrapResult(True, msg, steps)

        log("Installing pocket-tts (first run downloads the model)…")
        # Windows wheels are CPU-only by default; Linux needs the CPU index.
        cmd = [str(py), "-m", "pip", "install", "-U", "pip", "pocket-tts", "safetensors", "scipy"]
        if sys.platform.startswith("linux"):
            cmd.extend(
                ["--extra-index-url", "https://download.pytorch.org/whl/cpu"]
            )
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, check=False)
        steps.append(f"pip-exit:{r.returncode}")
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "")[-600:]
            return BootstrapResult(False, f"pip install failed: {err}", steps)
        if not pocket_ready():
            return BootstrapResult(
                False, "Installed but import pocket_tts still fails", steps
            )
        msg = "Pocket TTS ready"
        log(msg)
        return BootstrapResult(True, msg, steps)
    except Exception as exc:  # noqa: BLE001
        return BootstrapResult(False, f"{type(exc).__name__}: {exc}", steps)


def clone_voice_from_audio(
    audio_path: Path,
    *,
    name: str,
    on_progress: Progress | None = None,
) -> dict[str, Any]:
    """Export a Pocket voice state (.safetensors) from a short audio sample."""
    log = on_progress or (lambda _m: None)
    src = Path(audio_path)
    if not src.is_file():
        return {"ok": False, "error": f"Audio not found: {src}"}
    if src.stat().st_size > 25 * 1024 * 1024:
        return {"ok": False, "error": "Sample too large (limit 25 MB)"}
    if not pocket_ready():
        boot = ensure_pocket_env(on_progress=on_progress)
        if not boot.ok:
            return {"ok": False, "error": boot.message, "setup": boot.as_dict()}

    voice_id = slugify_voice_name(name)
    dest = voice_path(voice_id)
    # Keep a copy of the source sample next to the cache for re-export.
    sample_dest = samples_dir() / f"{voice_id}{src.suffix.lower() or '.wav'}"
    try:
        sample_dest.write_bytes(src.read_bytes())
    except Exception:  # noqa: BLE001
        sample_dest = src

    log(f"Cloning → {voice_id}")
    py = default_pocket_python()
    worker = Path(__file__).with_name("tts_worker_pocket.py")
    req = {
        "engine": "pocket",
        "op": "export",
        "src": str(sample_dest.resolve()),
        "dest": str(dest.resolve()),
        "language": pocket_language(),
    }
    try:
        # One-shot: start worker, send export, read reply, exit.
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            in {
                "PATH",
                "PATHEXT",
                "SystemRoot",
                "SYSTEMROOT",
                "WINDIR",
                "SystemDrive",
                "TEMP",
                "TMP",
                "USERPROFILE",
                "HOME",
                "LOCALAPPDATA",
                "APPDATA",
                "NUMBER_OF_PROCESSORS",
                "PROCESSOR_ARCHITECTURE",
                "FRIDAY_POCKET_LANGUAGE",
                "FRIDAY_POCKET_PYTHON",
                "HF_HOME",
                "HUGGINGFACE_HUB_CACHE",
            }
        }
        env["PYTHONIOENCODING"] = "utf-8"
        env["FRIDAY_POCKET_LANGUAGE"] = pocket_language()
        proc = subprocess.Popen(
            [str(py), str(worker)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        assert proc.stdin and proc.stdout
        ready_line = proc.stdout.readline()
        ready = json.loads(ready_line or b"{}")
        if not ready.get("ready"):
            err = (proc.stderr.read(800) if proc.stderr else b"").decode(errors="ignore")
            proc.kill()
            return {"ok": False, "error": f"Pocket worker failed to start: {err}"}
        proc.stdin.write((json.dumps(req) + "\n").encode())
        proc.stdin.flush()
        head = json.loads(proc.stdout.readline() or b"{}")
        # Drain terminator
        proc.stdout.read(4)
        proc.stdin.close()
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            proc.kill()
        if head.get("error"):
            return {"ok": False, "error": str(head["error"])}
        if not dest.is_file():
            return {"ok": False, "error": "Export finished but cache file missing"}
        return {
            "ok": True,
            "id": voice_id,
            "path": str(dest),
            "sample": str(sample_dest),
            "bytes": dest.stat().st_size,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def delete_voice(voice_id: str) -> dict[str, Any]:
    vid = (voice_id or "").strip().lower()
    if not _VOICE_ID_RE.match(vid):
        return {"ok": False, "error": "Invalid voice id"}
    path = voice_path(vid)
    removed = False
    if path.is_file():
        path.unlink()
        removed = True
    for sample in samples_dir().glob(f"{vid}.*"):
        try:
            sample.unlink()
            removed = True
        except Exception:  # noqa: BLE001
            pass
    return {"ok": removed, "id": vid}
