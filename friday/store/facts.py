"""Owner facts in SQLite (source of truth) with a same-id Chroma mirror for semantic recall."""

from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

from friday.store.db import connect, ensure_schema

# Cosine similarity below this is a nearest-neighbor miss, not a memory.
CHROMA_MIN_SCORE = 0.34

_STOP = frozenset(
    """
    a an the and or of to for in on at my your you me myself i we
    what who where when why how do does did remember recall know knew
    about from with that this those these please just
    memory memories note notes search check scan look looking dig query
    friday piegi boss dear honey sir
    """.split()
)
def _fact_id(text: str, *, prefix: str = "fact") -> str:
    digest = hashlib.sha1(re.sub(r"\W+", " ", text.lower()).strip().encode()).hexdigest()[:20]
    return f"{prefix}-{digest}"


def add_fact(
    text: str,
    *,
    source: str = "manual",
    kind: str = "fact",
    fact_id: str | None = None,
    mirror_chroma: bool = True,
    chroma_async: bool = False,
) -> dict[str, Any]:
    """Write SQLite first (source of truth), then mirror the same id into Chroma.

    One normalized text is one row, whatever called this. Restating a fact
    bumps ``created_at`` so it stays in the prompt window.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("text required")
    ensure_schema()
    fid = fact_id or _fact_id(text, prefix="fact")
    now = time.time()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO owner_facts (id, text, source, kind, created_at, chroma_id)
            VALUES (?, ?, ?, ?, ?, NULL)
            ON CONFLICT(id) DO UPDATE SET
                text = excluded.text,
                source = excluded.source,
                kind = excluded.kind,
                created_at = excluded.created_at
            """,
            (fid, text[:500], source, kind, now),
        )
        conn.commit()
    chroma_id: str | None = None
    if mirror_chroma:
        def _mirror() -> None:
            try:
                from friday.memory import get_memory

                cid = get_memory().add(
                    text[:500],
                    metadata={"source": source, "kind": kind, "fact_id": fid},
                    doc_id=fid,
                )
                with connect() as conn:
                    conn.execute(
                        "UPDATE owner_facts SET chroma_id = ? WHERE id = ?",
                        (cid, fid),
                    )
                    conn.commit()
            except Exception as exc:  # noqa: BLE001
                print(f"[Facts] chroma mirror skipped: {exc}")

        if chroma_async:
            threading.Thread(target=_mirror, daemon=True, name="FridayFactMirror").start()
        else:
            _mirror()
            with connect() as conn:
                row = conn.execute(
                    "SELECT chroma_id FROM owner_facts WHERE id = ?",
                    (fid,),
                ).fetchone()
            chroma_id = (row["chroma_id"] if row else None) or None
    return {"id": fid, "text": text[:500], "source": source, "kind": kind, "chroma_id": chroma_id}


def list_facts(limit: int = 12, *, exclude_sources: tuple[str, ...] = ("computer_use",)) -> list[str]:
    ensure_schema()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT text, source, created_at FROM owner_facts
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (max(limit * 3, 40),),
        ).fetchall()
    out: list[str] = []
    for r in rows:
        if (r["source"] or "") in exclude_sources:
            continue
        out.append(r["text"])
        if len(out) >= limit:
            break
    return out


@dataclass(frozen=True)
class RecallHit:
    text: str
    score: float
    source: str  # chroma | sqlite


def recall(query: str, *, limit: int = 5, min_score: float = CHROMA_MIN_SCORE) -> list[RecallHit]:
    """Owner memory for a question.

    Chroma supplies meaning matches above ``min_score``. SQLite supplies the
    same facts when the question names them, and the recent profile when the
    question is broad ("what do you remember about me"). Low-score nearest
    neighbors are not memories.
    """
    q = (query or "").strip()
    if not q:
        return []
    limit = max(1, min(int(limit), 25))
    found: dict[str, RecallHit] = {}

    def consider(text: str, score: float, source: str) -> None:
        t = (text or "").strip()
        key = re.sub(r"\W+", " ", t.lower()).strip()
        if not t or not key:
            return
        prev = found.get(key)
        if prev is None or score > prev.score:
            found[key] = RecallHit(text=t, score=score, source=source)

    try:
        from friday.memory import get_memory

        for h in get_memory().search(q, collection="memories", limit=limit):
            if h.score >= min_score and (h.text or "").strip():
                consider(h.text, float(h.score), "chroma")
    except Exception:  # noqa: BLE001
        pass

    tokens = [w for w in re.findall(r"[a-z0-9']{3,}", q.lower()) if w not in _STOP]
    facts = list_facts(limit=40)
    if tokens:
        for fact in facts:
            low = fact.lower()
            overlap = sum(1 for tok in tokens if tok in low)
            if overlap:
                consider(fact, min(0.95, 0.58 + 0.12 * overlap), "sqlite")
    else:
        # No topic words ("what do you remember") — recent profile, not a random neighbor.
        for fact in facts:
            consider(fact, 0.42, "sqlite")
    ranked = sorted(found.values(), key=lambda h: h.score, reverse=True)
    return ranked[:limit]


def list_facts_rows(limit: int = 200) -> list[dict[str, Any]]:
    ensure_schema()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, text, source, kind, created_at, chroma_id
            FROM owner_facts
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "text": r["text"],
            "source": r["source"],
            "kind": r["kind"],
            "created_at": float(r["created_at"] or 0),
            "chroma_id": r["chroma_id"],
        }
        for r in rows
    ]


def delete_fact(fact_id: str) -> bool:
    ensure_schema()
    with connect() as conn:
        row = conn.execute(
            "SELECT chroma_id FROM owner_facts WHERE id = ?",
            (fact_id,),
        ).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM owner_facts WHERE id = ?", (fact_id,))
        conn.commit()
    cid = row["chroma_id"] or fact_id
    try:
        from friday.memory import get_memory

        get_memory().delete(cid, collection="memories")
    except Exception:  # noqa: BLE001
        pass
    return True


def clear_facts() -> int:
    ensure_schema()
    with connect() as conn:
        rows = conn.execute("SELECT id, chroma_id FROM owner_facts").fetchall()
        conn.execute("DELETE FROM owner_facts")
        conn.commit()
    try:
        from friday.memory import get_memory

        mem = get_memory()
        for r in rows:
            try:
                mem.delete(r["chroma_id"] or r["id"], collection="memories")
            except Exception:
                pass
    except Exception:
        pass
    return len(rows)
