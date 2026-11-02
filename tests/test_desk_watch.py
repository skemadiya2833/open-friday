"""Idle desk-watch policy — when to speak, and how a glance line is read."""

from friday.presence.desk_watch import classify_nudge, should_speak
from friday.presence.smol_glance import Glance, parse_glance


def _g(**kw) -> Glance:
    base = dict(person=True, posture="ok", activity="working", mood="neutral", note="")
    base.update(kw)
    return Glance(**base)


def test_parse_labeled_line():
    g = parse_glance(
        "person: yes; posture: slouch; activity: scrolling; mood: sad; note: chin on hand"
    )
    assert g.person is True
    assert g.posture == "slouch"
    assert g.activity == "scrolling"
    assert g.mood == "sad"
    assert "chin" in g.note


def test_parse_empty_room():
    g = parse_glance("person: no; posture: unclear; activity: away; mood: unclear; note: empty chair")
    assert g.person is False


def test_slouch_and_scroll_are_worth_a_word():
    assert classify_nudge(_g(posture="slouch")) == "posture"
    assert classify_nudge(_g(activity="scrolling")) == "drift"
    assert classify_nudge(_g(mood="sad")) == "mood"
    assert classify_nudge(_g()) is None
    assert classify_nudge(_g(person=False, activity="away")) is None


def test_cooldown_and_mood_change():
    now = 1_000.0
    slouch = _g(posture="slouch")
    assert should_speak(
        slouch, now=now, last_spoken_at=0, last_kind="", last_kind_at=0, last_spoken_mood=""
    ) == "posture"
    assert should_speak(
        slouch, now=now + 30, last_spoken_at=now, last_kind="posture", last_kind_at=now, last_spoken_mood=""
    ) is None
    happy = _g(mood="happy")
    assert should_speak(
        happy, now=now + 400, last_spoken_at=now, last_kind="posture", last_kind_at=now, last_spoken_mood=""
    ) == "mood"
    assert should_speak(
        happy,
        now=now + 900,
        last_spoken_at=now + 400,
        last_kind="mood",
        last_kind_at=now + 400,
        last_spoken_mood="happy",
    ) is None
