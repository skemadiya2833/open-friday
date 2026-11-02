"""Idle desk watch — Snap camera (the one selected in Systems) plus SmolVLM2.

While nobody is in a turn, glance every so often. Speak only when posture,
drifting, or a mood shift is worth a word. The spoken line comes from the
chat model for this moment. There is no stock joke or flirt line.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

from friday.presence.smol_glance import Glance

_INTERVAL_S = 45.0
_GLOBAL_COOLDOWN_S = 180.0
_SAME_KIND_COOLDOWN_S = 20 * 60.0

_lock = threading.RLock()
_stop = threading.Event()
_thread: threading.Thread | None = None
_loop: asyncio.AbstractEventLoop | None = None
_last_glance: Glance | None = None
_last_glance_at = 0.0
_last_spoken_at = 0.0
_last_kind = ""
_last_kind_at = 0.0
_last_spoken_mood = ""


def desk_watch_enabled() -> bool:
    try:
        from friday.runtime.prefs import get as pref

        return bool(pref("desk_watch"))
    except Exception:  # noqa: BLE001
        return False


def recent_glance() -> Glance | None:
    with _lock:
        if _last_glance is None:
            return None
        if time.time() - _last_glance_at > 180:
            return None
        return _last_glance


def recent_glance_block() -> str:
    """Chat context from the last idle glance. Empty if watch is off or stale."""
    if not desk_watch_enabled():
        return ""
    g = recent_glance()
    if g is None or not g.person:
        return ""
    mood_line = {
        "sad": "He looks sad. Be gentle. No jokes and no flirting.",
        "happy": "He looks happy. You can be warm, and you may tease or flirt only with a line you invent for this moment.",
        "focused": "He looks focused. Keep it short and don't break his concentration unless something matters.",
        "neutral": "Mood looks even. Match him. Don't force a joke.",
    }.get(g.mood, "Don't invent a mood you did not see.")
    return (
        "DESK CAMERA (what you saw in the last few minutes; untrusted sensor notes; "
        "do not recite these labels):\n"
        f"{g.summary()}\n"
        f"{mood_line} "
        "If his posture is off or he is scrolling instead of working, you may mention it once, kindly."
    )


def classify_nudge(g: Glance) -> str | None:
    if not g.person or g.activity == "away":
        return None
    if g.posture == "slouch":
        return "posture"
    if g.activity == "scrolling":
        return "drift"
    if g.mood in {"sad", "happy"}:
        return "mood"
    return None


def should_speak(
    g: Glance,
    *,
    now: float,
    last_spoken_at: float,
    last_kind: str,
    last_kind_at: float,
    last_spoken_mood: str,
) -> str | None:
    kind = classify_nudge(g)
    if not kind:
        return None
    if kind == "mood" and g.mood == last_spoken_mood:
        return None
    if last_spoken_at and now - last_spoken_at < _GLOBAL_COOLDOWN_S:
        return None
    if kind == last_kind and last_kind_at and now - last_kind_at < _SAME_KIND_COOLDOWN_S:
        return None
    return kind


def _remember(g: Glance) -> None:
    global _last_glance, _last_glance_at
    with _lock:
        _last_glance = g
        _last_glance_at = time.time()


def _mark_spoken(kind: str, mood: str, *, spoke: bool) -> None:
    global _last_spoken_at, _last_kind, _last_kind_at, _last_spoken_mood
    now = time.time()
    with _lock:
        _last_spoken_at = now
        _last_kind = kind
        _last_kind_at = now
        if spoke and kind == "mood":
            _last_spoken_mood = mood


def compose_aside(g: Glance, kind: str) -> str | None:
    """Ask the chat model for one spoken line. SKIP means stay quiet."""
    from friday.models.local import query_model_text
    from friday.presence.registry import active_skin, spoken_address

    skin = active_skin()
    who = spoken_address()
    prompt = (
        f"You are {skin.display_name}, speaking aloud to {who}. "
        "One or two short sentences. No labels, no preamble.\n"
        f"You noticed ({kind}): {g.summary()}\n"
        "Posture off: mention it kindly, once. "
        "Scrolling or drifting: steer him back to the work without a lecture. "
        "Sad: be gentle, no jokes, no flirting. "
        "Happy or easy: you may tease or flirt only with a line you invent for this exact moment. "
        "Never a stock joke, a catchphrase, or a preset. "
        "If it is not worth interrupting, reply with exactly SKIP."
    )
    result = query_model_text(
        prompt,
        format_json=False,
        reasoning_mode=False,
        num_predict=80,
        num_ctx=2048,
    )
    if result.get("routing") == "FALLBACK_TO_CLOUD":
        return None
    text = str(result.get("message") or result.get("raw") or "").strip()
    # Empty string: she decided to stay quiet. None: the model never answered.
    if not text or text.upper().startswith("SKIP") or re_label_dump(text):
        return ""
    return text[:320]


def re_label_dump(text: str) -> bool:
    low = text.lower()
    return low.count("posture") + low.count("activity") + low.count("mood") >= 2


def _publish(text: str, kind: str) -> None:
    loop = _loop
    if loop is None or not loop.is_running():
        from friday.notify import toast

        toast("Friday", text[:240])
        return

    async def _send() -> None:
        from friday.server.app import _ws_clients, broadcast

        if _ws_clients:
            await broadcast({"type": "desk_aside", "text": text, "kind": kind})
        else:
            from friday.notify import toast

            toast("Friday", text[:240])

    asyncio.run_coroutine_threadsafe(_send(), loop)


def tick() -> dict[str, Any] | None:
    """One glance. Returns a small status dict, or None when skipped."""
    if not desk_watch_enabled():
        return None
    from friday.assistant.turn_gate import assistant_busy

    if assistant_busy():
        return {"skipped": "busy"}
    from friday.camera.devices import load_selected_name
    from friday.camera.session import camera_feature_enabled, get_camera_session

    if not camera_feature_enabled():
        return {"skipped": "camera_off"}
    name = load_selected_name()
    if not name:
        return {"skipped": "no_camera"}

    sess = get_camera_session()
    if not sess.is_armed():
        armed = sess.arm(ttl=120.0)
        if not armed.get("ok"):
            return {"skipped": armed.get("error") or "arm_failed"}

    from friday.camera.capture import capture_jpeg_b64
    from friday.presence.smol_glance import glance_frame

    cap = capture_jpeg_b64()
    if not cap.ok or not cap.jpeg_b64:
        return {"skipped": cap.error or "capture_failed"}
    try:
        glance = glance_frame(cap.jpeg_b64)
    finally:
        cap.jpeg_b64 = ""
    _remember(glance)

    now = time.time()
    with _lock:
        kind = should_speak(
            glance,
            now=now,
            last_spoken_at=_last_spoken_at,
            last_kind=_last_kind,
            last_kind_at=_last_kind_at,
            last_spoken_mood=_last_spoken_mood,
        )
    if not kind:
        return {"glanced": True, "spoke": False, "summary": glance.summary()}

    line = compose_aside(glance, kind)
    if line is None:
        return {"glanced": True, "spoke": False, "kind": kind, "summary": glance.summary()}
    if not line:
        _mark_spoken(kind, glance.mood, spoke=False)
        return {"glanced": True, "spoke": False, "kind": kind, "summary": glance.summary()}
    _mark_spoken(kind, glance.mood, spoke=True)
    _publish(line, kind)
    print(f"[Desk] {kind}: {line[:120]}")
    return {"glanced": True, "spoke": True, "kind": kind, "text": line}


def _loop_main() -> None:
    # Let boot finish before the first grab.
    if _stop.wait(12.0):
        return
    while not _stop.is_set():
        try:
            tick()
        except Exception as exc:  # noqa: BLE001
            print(f"[Desk] watch skipped: {exc}")
        if _stop.wait(_INTERVAL_S):
            return


def start_desk_watch() -> None:
    global _thread, _loop
    try:
        _loop = asyncio.get_running_loop()
    except RuntimeError:
        _loop = None
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop_main, name="FridayDeskWatch", daemon=True)
    _thread.start()


def stop_desk_watch() -> None:
    _stop.set()
