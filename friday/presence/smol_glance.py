"""One desk-camera frame through local SmolVLM2. Does not unload the chat model.

The small VLM only reports what it sees. It does not invent the spoken line.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

DEFAULT_PRESENCE_VLM = "ahmadwaqar/smolvlm2-256m-video:q8_0"

_GLANCE_ASK = (
    "This is one frame from the owner's desk camera. "
    "Answer in one line, exactly like this: "
    "person: yes or no; posture: ok or slouch or unclear; "
    "activity: working or scrolling or idle or away or unclear; "
    "mood: happy or sad or neutral or focused or unclear; "
    "note: one short visual fact. "
    "If nobody is in frame, person: no. Do not give advice."
)


@dataclass(frozen=True)
class Glance:
    person: bool
    posture: str
    activity: str
    mood: str
    note: str
    raw: str = ""

    def summary(self) -> str:
        if not self.person:
            return "No person in frame."
        note = f" {self.note}" if self.note else ""
        return (
            f"Posture {self.posture}. Activity {self.activity}. "
            f"Mood {self.mood}.{note}"
        )


def presence_vlm_tag() -> str:
    try:
        from friday.runtime.prefs import get as pref

        tag = str(pref("presence_vlm") or "").strip()
        if tag:
            return tag
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_PRESENCE_VLM


def parse_glance(text: str) -> Glance:
    """Pull a structured read out of a small VLM's one-liner (or a loose paragraph)."""
    raw = re.sub(r"\s+", " ", (text or "").strip())
    low = raw.lower()

    def _field(name: str, options: tuple[str, ...], default: str) -> str:
        m = re.search(rf"\b{name}\s*[:=]\s*([a-z]+)", low)
        if m and m.group(1) in options:
            return m.group(1)
        for opt in options:
            if re.search(rf"\b{opt}\b", low):
                return opt
        return default

    person = True
    pm = re.search(r"\bperson\s*[:=]\s*(yes|no|true|false)", low)
    if pm:
        person = pm.group(1) in {"yes", "true"}
    elif re.search(r"\b(no one|nobody|no person|empty chair|not visible)\b", low):
        person = False

    posture = _field("posture", ("ok", "slouch", "unclear"), "unclear")
    if posture == "unclear" and re.search(
        r"\b(slouch|hunch|hunched|crooked|slumped)\b", low
    ):
        posture = "slouch"
    elif posture == "unclear" and re.search(r"\b(upright|sitting straight|good posture)\b", low):
        posture = "ok"

    activity = _field(
        "activity", ("working", "scrolling", "idle", "away", "unclear"), "unclear"
    )
    if activity == "unclear" and re.search(
        r"\b(scroll|scrolling|phone|doomscroll|distracted)\b", low
    ):
        activity = "scrolling"
    elif activity == "unclear" and re.search(r"\b(away|left the|empty desk|not there)\b", low):
        activity = "away"
        person = False

    mood = _field("mood", ("happy", "sad", "neutral", "focused", "unclear"), "unclear")
    if mood == "unclear" and re.search(r"\b(sad|down|upset|frown|tearful)\b", low):
        mood = "sad"
    elif mood == "unclear" and re.search(r"\b(smile|smiling|happy|grin|laugh)\b", low):
        mood = "happy"
    elif mood == "unclear" and re.search(r"\b(focused|concentrat)\b", low):
        mood = "focused"

    note = ""
    nm = re.search(r"\bnote\s*[:=]\s*(.+)$", raw, flags=re.I)
    if nm:
        note = nm.group(1).strip(" .")[:180]
    return Glance(
        person=person,
        posture=posture,
        activity=activity,
        mood=mood,
        note=note,
        raw=raw[:400],
    )


def _tag_installed(tag: str) -> bool:
    import httpx

    from friday.config import OLLAMA_HOST

    try:
        resp = httpx.get(f"{OLLAMA_HOST}/api/tags", timeout=5.0)
        resp.raise_for_status()
        names = {
            str(m.get("name") or "")
            for m in (resp.json().get("models") or [])
            if isinstance(m, dict)
        }
    except Exception:  # noqa: BLE001
        return False
    want = tag.strip()
    if want in names:
        return True
    base = want.split(":", 1)[0]
    return any(n == want or n.startswith(base + ":") for n in names)


_pulling = False


def ensure_presence_vlm(tag: str | None = None) -> str:
    """Return the tag. Pull the small VLM once if Ollama does not have it yet."""
    global _pulling
    name = (tag or presence_vlm_tag()).strip()
    if _tag_installed(name):
        return name
    if _pulling:
        return name
    _pulling = True
    try:
        print(f"[Desk] pulling presence model {name} (one time)…")
        subprocess.run(
            ["ollama", "pull", name],
            check=False,
            timeout=900,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[Desk] presence model pull skipped: {exc}")
    finally:
        _pulling = False
    return name


def glance_frame(jpeg_b64: str, *, tag: str | None = None) -> Glance:
    """Run SmolVLM2 on one JPEG. Leaves the chat resident alone."""
    import httpx

    from friday.config import OLLAMA_HOST

    model = ensure_presence_vlm(tag)
    payload = {
        "model": model,
        "messages": [
            {"role": "user", "content": _GLANCE_ASK, "images": [jpeg_b64]},
        ],
        "stream": False,
        "keep_alive": "10m",
        "options": {"num_predict": 80, "temperature": 0.1, "num_ctx": 2048},
    }
    try:
        resp = httpx.post(f"{OLLAMA_HOST}/api/chat", json=payload, timeout=90.0)
        resp.raise_for_status()
        content = str((resp.json().get("message") or {}).get("content") or "")
    except Exception as exc:  # noqa: BLE001
        print(f"[Desk] glance failed: {exc}")
        return Glance(False, "unclear", "unclear", "unclear", "", raw=str(exc)[:200])
    return parse_glance(content)
