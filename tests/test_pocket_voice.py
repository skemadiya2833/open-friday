"""Pocket TTS helpers — no torch required."""

from __future__ import annotations

from friday.voice.pocket import is_pocket_voice_id, slugify_voice_name


def test_slugify_voice_name():
    assert slugify_voice_name("Piegi") == "pk_piegi"
    assert slugify_voice_name("  My Voice! ") == "pk_my_voice"
    assert slugify_voice_name("123go").startswith("pk_")


def test_is_pocket_voice_id():
    assert is_pocket_voice_id("pk_piegi")
    assert is_pocket_voice_id("pk_a")
    assert not is_pocket_voice_id("af_heart")
    assert not is_pocket_voice_id("en-US-AvaNeural")
    assert is_pocket_voice_id("voice.safetensors")


def test_prefs_accepts_pk_voice(tmp_path, monkeypatch):
    from friday.runtime import prefs as prefs_mod

    monkeypatch.setattr(prefs_mod, "_path", lambda: tmp_path / "runtime_prefs.json")
    prefs_mod._cache = None
    prefs_mod.update({"tts_voice": "pk_piegi", "tts_engine": "pocket"})
    assert prefs_mod.get("tts_voice") == "pk_piegi"
    assert prefs_mod.get("tts_engine") == "pocket"
