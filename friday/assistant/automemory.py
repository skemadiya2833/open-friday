"""Automatic long-term memory — only durable facts, one store policy.

Chat turns stay in the session JSON. This module never dumps whole messages.

Where a kept line goes:
* **SQLite ``owner_facts``** — source of truth. Memory Core, forget, and the
  chat prompt read this. Profile lines and explicit notes both land here.
* **Chroma ``memories``** — semantic mirror of that same row (same id), so
  "what do you remember about …" can match by meaning. Never a second copy
  with a different id, and never the only copy.
* Skip ephemeral chatter, questions, secrets, and reminder-shaped lines
  ("remember to …" is a task, not a fact).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

Store = Literal["sqlite", "both"]

_SECRET = re.compile(
    r"(password|passcode|pin\b|otp|cvv|card number|credit card|api[_ -]?key|secret|token|"
    r"ssn|aadhaar|\b\d{12,19}\b)",
    re.I,
)
_QUESTION = re.compile(r"^\s*(what|who|where|when|why|how|do you|can you|did|are you)\b|\?\s*$", re.I)
# "remember to buy milk" is a task, not a fact.
_REMEMBER_TASK = re.compile(r"\b(?:remember|don'?t forget)\s+to\b", re.I)
_EPHEMERAL = re.compile(
    r"\b("
    r"tired|hungry|thirsty|busy|late|sick|bored|stressed|angry|upset|"
    r"going|leaving|heading|about to|right now|for now|at the moment|"
    r"today|tonight|this (morning|afternoon|evening|week)|"
    r"that (idea|one|thing|option)|this (one|thing|option)|the other one"
    r")\b",
    re.I,
)
_DEICTIC_OBJ = re.compile(
    r"^(?:that|this|it|one|him|her|them|you|these|those)\b",
    re.I,
)
_DURABLE_ROLE = re.compile(
    r"\bi(?:'m| am) (?:a|an)\s+("
    r"(?:software |web |senior |junior |full[- ]?stack |backend |frontend )?"
    r"(?:engineer|developer|designer|student|teacher|doctor|lawyer|founder|ceo|"
    r"manager|writer|artist|musician|researcher|consultant|freelancer|founder)"
    r"[\w &'’.-]{0,40}"
    r")",
    re.I,
)


@dataclass(frozen=True)
class MemoryCandidate:
    text: str
    store: Store
    kind: str = "fact"  # fact | note


# Explicit patterns → (template, default store). store may be overridden by filters.
_PATTERNS: list[tuple[re.Pattern[str], str, Store]] = [
    (re.compile(r"\b(?:remember|note|keep in mind|don'?t forget)(?: that)?[,:]?\s+(.{8,200})", re.I), "{0}", "both"),
    (re.compile(r"\bmy name(?: is|'s)\s+([A-Za-z][\w'’ -]{1,40})", re.I), "The owner's name is {0}", "both"),
    (re.compile(r"\b(?:call me|you can call me)\s+([A-Za-z][\w'’-]{1,30})", re.I), "The owner likes to be called {0}", "both"),
    (re.compile(r"\bi (?:live|stay|am based) in\s+([A-Za-z][\w ,'’-]{1,60})", re.I), "The owner lives in {0}", "both"),
    (re.compile(r"\bi work (at|for|as)\s+([\w &.'’-]{2,60})", re.I), "The owner works {0} {1}", "both"),
    (
        re.compile(
            r"\bi (love|like|enjoy|hate|dislike|prefer)\s+([^.!?\n]{3,80})",
            re.I,
        ),
        "The owner {0}s {1}",
        "both",
    ),
    (
        re.compile(
            r"\bmy (favou?rite [\w ]{2,25}|birthday|wife|husband|partner|girlfriend|boyfriend|"
            r"mother|mom|father|dad|brother|sister|dog|cat|boss|manager|email|phone|"
            r"timezone|editor|browser|os|laptop|pc) (?:is|are)\s+([^.!?\n]{2,80})",
            re.I,
        ),
        "The owner's {0} is {1}",
        "both",
    ),
]


def _worth_keeping(text: str, *, store: Store) -> Store | None:
    """Return the store to use, or None to discard."""
    t = (text or "").strip()
    if len(t) < 8 or len(t) > 400:
        return None
    if _SECRET.search(t) or _EPHEMERAL.search(t):
        return None
    # Short unstructured notes are still kept; SQLite is the row, Chroma the mirror.
    if store == "both" and len(t) < 24 and not re.search(r"\b(is|in|at|near|called)\b", t, re.I):
        # Very short "remember that X" without structure — still allow if not ephemeral.
        pass
    return store


def _from_like(verb: str, obj: str) -> MemoryCandidate | None:
    obj = obj.strip(" .,!;:")
    if not obj or _DEICTIC_OBJ.search(obj) or _EPHEMERAL.search(obj):
        return None
    # "I like that" / "I prefer this approach for now" already filtered; keep durable prefs.
    fact = f"The owner {verb}s {obj}"[:240]
    store = _worth_keeping(fact, store="both")
    if not store:
        return None
    return MemoryCandidate(text=fact, store=store, kind="fact")


def extract_candidates(message: str) -> list[MemoryCandidate]:
    msg = (message or "").strip()
    if not msg or len(msg) > 600:
        return []
    if _SECRET.search(msg) or _QUESTION.search(msg) or _REMEMBER_TASK.search(msg):
        return []

    out: list[MemoryCandidate] = []

    role = _DURABLE_ROLE.search(msg)
    if role:
        fact = f"The owner is a {role.group(1).strip(' .,!;:')}"[:240]
        store = _worth_keeping(fact, store="both")
        if store:
            out.append(MemoryCandidate(text=fact, store=store, kind="fact"))

    for pat, tmpl, default_store in _PATTERNS:
        m = pat.search(msg)
        if not m:
            continue
        groups = [g.strip(" .,!;:") for g in m.groups()]
        if tmpl == "The owner {0}s {1}" and len(groups) >= 2:
            cand = _from_like(groups[0].lower(), groups[1])
            if cand:
                out.append(cand)
            continue
        fact = tmpl.format(*groups)[:240]
        # Explicit remember-notes are freeform → both (if worth it).
        store = _worth_keeping(fact, store=default_store)
        if store:
            kind = "note" if default_store == "both" else "fact"
            out.append(MemoryCandidate(text=fact, store=store, kind=kind))

    # Dedupe by normalized text, prefer "both" over sqlite-only.
    ranked: dict[str, MemoryCandidate] = {}
    for c in out:
        key = re.sub(r"\W+", " ", c.text.lower()).strip()
        prev = ranked.get(key)
        if prev is None or (prev.store == "sqlite" and c.store == "both"):
            ranked[key] = c
    return list(ranked.values())


def extract(message: str) -> list[str]:
    """Backward-compatible: texts only."""
    return [c.text for c in extract_candidates(message)]


_CALL_ME = re.compile(
    r"\b(?:call me|you can call me|address me as|prefer(?: to be)? called)\s+"
    r"([A-Za-z][\w'’-]{1,30})",
    re.I,
)


def _apply_preferred_address(message: str) -> str | None:
    """Only \"call me …\" changes spoken address — \"my name is …\" stays a memory fact."""
    m = _CALL_ME.search(message or "")
    if not m:
        return None
    name = m.group(1).strip(" .,!;:")
    if not name or len(name) > 32:
        return None
    # Keep cinematic defaults lower-case when short nicknames; title-case real names.
    if name.lower() in {"boss", "chief", "sir", "ma'am", "maam", "captain", "commander"}:
        name = name.lower()
        if name == "maam":
            name = "ma'am"
    else:
        name = name[:1].upper() + name[1:]
    try:
        from friday.runtime.prefs import update as prefs_update

        prefs_update({"owner_name": name})
        return name
    except Exception as exc:  # noqa: BLE001
        print(f"[Memory] preferred address update skipped: {exc}")
        return None


def remember(message: str, *, background: bool = True) -> list[str]:
    """Store worth-keeping facts. SQLite commits before this returns.

    ``background`` only defers the Chroma mirror. The HUD must not say
    "Remembered" for a write that has not landed in SQLite.
    Same text always upserts one row (``add_fact`` id), whether the line
    came from this extractor or an explicit "remember that".
    """
    _apply_preferred_address(message)
    cands = extract_candidates(message)
    if not cands:
        return []
    stored: list[str] = []
    try:
        from friday.store.facts import add_fact

        for c in cands:
            add_fact(
                c.text,
                source="auto",
                kind=c.kind,
                mirror_chroma=True,
                chroma_async=background,
            )
            stored.append(c.text)
    except Exception as exc:  # noqa: BLE001 - memory must never break chat
        print(f"[Memory] auto-remember skipped: {exc}")
    return stored


def owner_facts(limit: int = 12) -> list[str]:
    """Most recent stored facts about the owner — SQLite only, no embedding call."""
    try:
        from friday.store.facts import list_facts

        return list_facts(limit=limit)
    except Exception:  # noqa: BLE001
        return []
