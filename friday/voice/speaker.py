"""Streaming speech output with stop (for barge-in). Engines:

* ``kokoro`` / ``piper`` - LOCAL, run in an isolated worker process (``tts_worker.py``).
* ``edge``              - CLOUD (Microsoft Edge online voices). Text leaves the machine. Opt-in only.

``Speaker.say(text)`` returns immediately with a handle; audio is produced by a background thread and
written to a sink chunk by chunk, so the first audio plays after the first sentence is synthesised.
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

ROOT = Path(__file__).resolve().parents[2]


def default_worker_python() -> Path:
    env = os.getenv("FRIDAY_TTS_PYTHON")
    return Path(env) if env else ROOT / "data" / "voice_lab" / "tts" / "Scripts" / "python.exe"


def default_pocket_python() -> Path:
    env = os.getenv("FRIDAY_POCKET_PYTHON")
    if env:
        return Path(env)
    try:
        from friday.voice.pocket import default_pocket_python as _pp

        return _pp()
    except Exception:  # noqa: BLE001
        return ROOT / "data" / "voice_lab" / "pocket" / "Scripts" / "python.exe"


class Sink(Protocol):
    def write(self, pcm: np.ndarray, sr: int) -> None: ...
    def stop(self) -> None: ...


class SoundDeviceSink:
    """Plays int16 mono PCM through the default output device."""

    def __init__(self) -> None:
        self._stream = None
        self._sr = 0
        self._lock = threading.Lock()

    def write(self, pcm: np.ndarray, sr: int) -> None:
        import sounddevice as sd

        with self._lock:
            if self._stream is None or sr != self._sr:
                if self._stream is not None:
                    self._stream.close()
                self._stream = sd.OutputStream(samplerate=sr, channels=1, dtype="int16")
                self._stream.start()
                self._sr = sr
            s = self._stream
        s.write(pcm.reshape(-1, 1))

    def stop(self) -> None:
        with self._lock:
            s, self._stream = self._stream, None
        if s is not None:
            try:
                s.abort()
                s.close()
            except Exception:  # noqa: BLE001
                pass


class NullSink:
    """Collects audio (used by tests and by the latency benchmark, which must not make noise)."""

    def __init__(self) -> None:
        self.chunks: list[np.ndarray] = []
        self.sr = 0
        self.stopped = False

    def write(self, pcm: np.ndarray, sr: int) -> None:
        self.chunks.append(pcm)
        self.sr = sr

    def stop(self) -> None:
        self.stopped = True


class WorkerEngine:
    """Local engine in an isolated interpreter. One request at a time."""

    def __init__(
        self,
        engine: str,
        voice: str | None = None,
        python: Path | None = None,
        *,
        speed: float = 1.0,
    ) -> None:
        self.engine, self.voice = engine, voice
        self.speed = float(speed) if speed else 1.0
        if python is not None:
            self.python = Path(python)
        elif engine == "pocket":
            self.python = default_pocket_python()
        else:
            self.python = default_worker_python()
        self._p: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def _worker_script(self) -> Path:
        if self.engine == "pocket":
            return Path(__file__).with_name("tts_worker_pocket.py")
        return Path(__file__).with_name("tts_worker.py")

    def start(self) -> None:
        if self._p and self._p.poll() is None:
            return
        if not self.python.is_file():
            hint = (
                "run Systems → Voice → Setup Pocket TTS"
                if self.engine == "pocket"
                else "see docs/VOICE_SAMPLES.md"
            )
            raise FileNotFoundError(
                f"TTS worker interpreter not found: {self.python} ({hint})"
            )
        # Keep enough Windows env for onnxruntime DLLs; still avoid leaking secrets.
        keep = {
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
            "ProgramFiles",
            "ProgramFiles(x86)",
            "ProgramData",
            "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE",
            "CUDA_PATH",
            "FRIDAY_TTS_MODELS",
            "FRIDAY_TTS_PYTHON",
            "FRIDAY_POCKET_PYTHON",
            "FRIDAY_POCKET_LANGUAGE",
            "FRIDAY_POCKET_VOICES",
            "HF_HOME",
            "HUGGINGFACE_HUB_CACHE",
        }
        env = {k: v for k, v in os.environ.items() if k in keep}
        models = Path(os.environ.get("FRIDAY_TTS_MODELS") or (ROOT / "data" / "voice_lab" / "models"))
        env["FRIDAY_TTS_MODELS"] = str(models.resolve())
        voices = Path(
            os.environ.get("FRIDAY_POCKET_VOICES")
            or (ROOT / "data" / "voice_lab" / "voices")
        )
        env["FRIDAY_POCKET_VOICES"] = str(voices.resolve())
        env.setdefault("PYTHONIOENCODING", "utf-8")
        self._p = subprocess.Popen(
            [str(self.python), str(self._worker_script())],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        ready_line = self._p.stdout.readline() if self._p.stdout else b""
        try:
            ready = json.loads(ready_line or b"{}")
        except json.JSONDecodeError:
            ready = {}
        if not ready.get("ready"):
            err = b""
            try:
                if self._p.stderr:
                    err = self._p.stderr.read(800) or b""
            except Exception:  # noqa: BLE001
                pass
            raise RuntimeError(
                f"TTS worker did not start (exit={self._p.poll()}): "
                f"{(err or ready_line or b'').decode(errors='ignore')[:400]}"
            )

    def stop(self) -> None:
        p, self._p = self._p, None
        if p and p.poll() is None:
            p.kill()

    def synth(self, text: str, cancelled: Callable[[], bool] = lambda: False) -> Iterator[tuple[np.ndarray, int]]:
        with self._lock:
            self.start()
            p = self._p
            assert p and p.stdin and p.stdout
            req = {"engine": self.engine, "text": text, "speed": self.speed}
            if self.voice:
                req["voice"] = self.voice
            p.stdin.write((json.dumps(req) + "\n").encode())
            p.stdin.flush()
            head = json.loads(p.stdout.readline() or b"{}")
            if head.get("error"):
                p.stdout.read(4)
                raise RuntimeError(head["error"])
            sr = int(head.get("sr", 0))
            while True:
                n = struct.unpack("<I", p.stdout.read(4) or b"\0\0\0\0")[0]
                if n == 0:
                    return
                data = p.stdout.read(n)
                if cancelled():
                    # drain the rest so the worker stays in sync
                    while struct.unpack("<I", p.stdout.read(4) or b"\0\0\0\0")[0]:
                        pass
                    return
                yield np.frombuffer(data, dtype="<i2"), sr


class EdgeEngine:
    """CLOUD voice. Sends the text to Microsoft's online service. Disabled unless explicitly chosen."""

    LABEL = "cloud: text is sent to Microsoft"

    def __init__(self, voice: str = "en-IE-EmilyNeural") -> None:
        self.voice = voice

    def synth(self, text: str, cancelled: Callable[[], bool] = lambda: False) -> Iterator[tuple[np.ndarray, int]]:
        import asyncio
        import tempfile

        import edge_tts

        with tempfile.TemporaryDirectory() as d:
            mp3 = Path(d) / "o.mp3"
            asyncio.run(edge_tts.Communicate(text, self.voice).save(str(mp3)))
            import av

            c = av.open(str(mp3))
            rs = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=24000)
            for f in c.decode(audio=0):
                for o in rs.resample(f):
                    if cancelled():
                        return
                    yield o.to_ndarray().reshape(-1).astype(np.int16), 24000
            c.close()


@dataclass
class SpeakHandle:
    started: float = field(default_factory=time.perf_counter)
    first_audio_t: float | None = None
    done: threading.Event = field(default_factory=threading.Event)
    stopped: bool = False
    error: str = ""

    @property
    def first_audio_latency(self) -> float | None:
        return None if self.first_audio_t is None else self.first_audio_t - self.started


class Speaker:
    def __init__(self, engine, sink: Sink | None = None) -> None:
        self.engine, self.sink = engine, sink or SoundDeviceSink()
        self._h: SpeakHandle | None = None

    @property
    def speaking(self) -> bool:
        return self._h is not None and not self._h.done.is_set()

    def say(self, text: str) -> SpeakHandle:
        self.stop()
        h = SpeakHandle()
        self._h = h

        def run() -> None:
            try:
                for pcm, sr in self.engine.synth(text, cancelled=lambda: h.stopped):
                    if h.stopped:
                        break
                    if h.first_audio_t is None:
                        h.first_audio_t = time.perf_counter()
                    self.sink.write(pcm, sr)
            except Exception as exc:  # noqa: BLE001
                h.error = f"{type(exc).__name__}: {exc}"
            finally:
                h.done.set()

        threading.Thread(target=run, daemon=True, name="speaker").start()
        return h

    def stop(self) -> None:
        h = self._h
        if h is not None and not h.done.is_set():
            h.stopped = True
            self.sink.stop()
            h.done.wait(2.0)
