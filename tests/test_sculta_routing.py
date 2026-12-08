"""Sculta vs FreeCAD intent routing and planner heuristics."""

from __future__ import annotations

import pytest

import friday.runtime.prefs as prefs


@pytest.fixture(autouse=True)
def _isolate_prefs(tmp_path, monkeypatch):
    monkeypatch.setattr(prefs, "_path", lambda: tmp_path / "runtime_prefs.json")
    prefs.clear_cache()
    yield
    prefs.clear_cache()


def test_sculta_key_in_schema():
    assert "sculta_enabled" in prefs.SCHEMA
    assert prefs.SCHEMA["sculta_enabled"]["group"] == "cad"


def test_plate_goes_freecad_when_sculta_off(tmp_path, monkeypatch):
    prefs.update({"sculta_enabled": False})

    from friday.assistant.intent import classify_intent

    intent = classify_intent("make a 40x30x10 plate with a 6mm hole")
    assert intent.mode == "cad"
    assert intent.skill_id == "cad"


def test_plate_goes_sculta_when_enabled(tmp_path, monkeypatch):
    prefs.update({"sculta_enabled": True})

    from friday.assistant.intent import classify_intent

    intent = classify_intent("make a 40x30x10 plate with a 6mm hole")
    assert intent.mode == "cad"
    assert intent.skill_id == "sculta", (intent.skill_id, intent.reason)


def test_freecad_explicit_stays_cad_even_if_sculta_on(tmp_path, monkeypatch):
    prefs.update({"sculta_enabled": True})

    from friday.assistant.intent import classify_intent

    for msg in (
        "build a 40x30x10 plate in FreeCAD",
        "save an fcstd of a bracket",
        "launch taiga server",
        "enable freecad",
    ):
        intent = classify_intent(msg)
        assert intent.skill_id == "cad", (msg, intent.skill_id, intent.reason)


def test_sculta_named_routes_even_when_off(tmp_path, monkeypatch):
    prefs.update({"sculta_enabled": False})

    from friday.assistant.intent import classify_intent

    intent = classify_intent("enable sculta")
    assert intent.skill_id == "sculta"


def test_export_stl_prefers_sculta_when_on(tmp_path, monkeypatch):
    prefs.update({"sculta_enabled": True})

    from friday.assistant.intent import classify_intent

    intent = classify_intent("export an stl of a 20mm cube")
    assert intent.skill_id == "sculta"


def test_heuristic_plate_pipe():
    from friday.sculta.planner import _heuristic_plan

    plan = _heuristic_plan("make a 40x30x10 plate with a 6mm hole and 1mm fillet")
    assert plan is not None
    assert plan.code
    assert 'units("mm")' in plan.code
    assert "box(40, 30, 10)" in plan.code
    assert "cut(cyl(3" in plan.code


def test_cad_followup_uses_sculta_when_on(tmp_path, monkeypatch):
    prefs.update({"sculta_enabled": True})

    from friday.assistant.intent import classify_intent

    history = [
        {"role": "user", "content": "make a 40x30x10 flange"},
        {"role": "assistant", "content": "Building it."},
    ]
    intent = classify_intent("try again", history=history)
    assert intent.skill_id == "sculta"
    assert "flange" in intent.objective.lower()
