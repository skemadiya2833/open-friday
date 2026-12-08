"""The 2 Nov voice chat: identity dump, stranger captions, CAD promises."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MOBIUS = (
    "Hey listen I want you to design a morbius strip kind of that is basically "
    "a printable use measurement of your own uh Like I have the printer of 180 "
    "180 180 So you need to think of that as of your own"
)


def test_which_model_is_not_identity():
    from friday.presence.identity import is_identity_ask

    assert not is_identity_ask(
        "Which model are you using right now for this image identification"
    )
    assert is_identity_ask("which mode are you in")


def test_asking_which_model_is_status_not_a_switch():
    from friday.assistant.intent import classify_intent
    from friday.presence.modelswitch import is_model_status_ask, looks_like_model_switch

    asks = (
        "Which model are you using right now for this image identification",
        "No I was thinking about the A model AI model you are using like are you "
        "actually passing it to the saluki or in you using the other model that I "
        "passed on your MCP instead like which one was that",
    )
    for msg in asks:
        assert is_model_status_ask(msg), msg
        assert not looks_like_model_switch(msg), msg
        intent = classify_intent(msg)
        assert intent.skill_id == "presence", (msg, intent.skill_id, intent.reason)

    assert looks_like_model_switch("switch to saluki")
    assert looks_like_model_switch("saluki")


def test_mobius_for_a_printer_is_cad_not_chat(tmp_path, monkeypatch):
    import friday.runtime.prefs as prefs

    monkeypatch.setattr(prefs, "_path", lambda: tmp_path / "runtime_prefs.json")
    prefs.clear_cache()
    prefs.update({"sculta_enabled": False})

    from friday.assistant.intent import classify_intent

    intent = classify_intent(MOBIUS)
    assert intent.mode == "cad"
    assert intent.skill_id == "cad", (intent.skill_id, intent.reason)

    again = (
        "Yeah I know free CD free cat is running I want you to create the "
        "morbius strip for me I want to make a keychain out of it and sell"
    )
    intent = classify_intent(again)
    # ASR "free CD" / "free cat" → FreeCAD backend even if Sculta is available.
    assert intent.skill_id == "cad", (intent.skill_id, intent.reason)


def test_did_you_and_try_again_rerun_the_part(tmp_path, monkeypatch):
    import friday.runtime.prefs as prefs

    monkeypatch.setattr(prefs, "_path", lambda: tmp_path / "runtime_prefs.json")
    prefs.clear_cache()
    prefs.update({"sculta_enabled": False})

    from friday.assistant.intent import classify_intent

    history = [
        {"role": "user", "content": MOBIUS},
        {"role": "assistant", "content": "I'll model it in FreeCAD now."},
    ]
    for msg in ("Did you do that", "Yeah put that on", "Editing try again"):
        intent = classify_intent(msg, history=history)
        assert intent.skill_id in {"cad", "sculta"}, (msg, intent.skill_id, intent.reason)
        assert intent.mode == "cad"
        assert "morbius" in intent.objective.lower()


def test_freecad_promise_is_a_fake_action(tmp_path, monkeypatch):
    import friday.runtime.prefs as prefs

    monkeypatch.setattr(prefs, "_path", lambda: tmp_path / "runtime_prefs.json")
    prefs.clear_cache()
    prefs.update({"sculta_enabled": False})

    from friday.assistant.orchestrator import _fake_action_promise, _recover_action_objective

    reply = "I'll model it in FreeCAD now."
    assert _fake_action_promise(reply, MOBIUS)
    goal, skill = _recover_action_objective(MOBIUS, [], reply)
    assert skill in {"cad", "sculta"}
    assert "morbius" in goal.lower()
    assert _fake_action_promise("FreeCAD is running now, honey.", "Yeah put that on")
    assert _fake_action_promise("I'll run the CAD skill again.", "try again")


def test_camera_captions_address_the_owner():
    from friday.camera.describe import address_owner_in_frame

    samples = (
        "A man with a beard and dark hair is visible wearing a white t-shirt "
        "while seated in a black chair. He appears to be looking off-camera.",
        "A bearded man wearing a white t-shirt sits upright in a black office chair, "
        "looking directly forward at the camera.",
        "A man with dark hair and a beard sits in a black chair against a plain white wall, "
        "holding a smartphone to his ear.",
    )
    for raw in samples:
        spoken = address_owner_in_frame(raw)
        low = spoken.lower()
        assert "a man" not in low, spoken
        assert low.startswith("you"), spoken
        assert " he " not in f" {low} ", spoken
