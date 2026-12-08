"""Natural language → Sculta-Pipe script (heuristic + local LLM)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


@dataclass
class ScultaPlan:
    code: str | None
    summary: str
    clarify: str | None = None
    raw: dict[str, Any] | None = None
    error: str | None = None


_PIPE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "clarify": {"type": ["string", "null"]},
        "summary": {"type": "string"},
        "code": {"type": ["string", "null"]},
    },
    "required": ["summary"],
}


def _extract_dims(msg: str) -> tuple[float, float, float] | None:
    m = re.search(
        r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)",
        msg,
        re.I,
    )
    if not m:
        return None
    return float(m.group(1)), float(m.group(2)), float(m.group(3))


def _heuristic_plan(message: str) -> ScultaPlan | None:
    msg = message.strip()
    dims = _extract_dims(msg)
    lines = ['units("mm")']

    if dims and re.search(r"\b(plate|box|block|pad|bracket|flange|base|cube)\b", msg, re.I):
        w, d, h = dims
        name = "flange" if re.search(r"\bflange\b", msg, re.I) else (
            "bracket" if re.search(r"\bbracket\b", msg, re.I) else "part"
        )
        expr = f"{name} = box({w:g}, {d:g}, {h:g})"
        hole = re.search(
            r"(?:Ø|diameter|dia\.?)?\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s*holes?"
            r"|holes?\s*(?:of\s*)?(?:Ø|diameter|dia\.?)?\s*(\d+(?:\.\d+)?)",
            msg,
            re.I,
        )
        if hole:
            diam = float(hole.group(1) or hole.group(2))
            r = diam / 2.0
            expr += f" | cut(cyl({r:g}, {h * 2:g}))"
        fillet = re.search(r"fillet(?:\s*(?:r|radius)\s*[:=]?\s*|\s+)(\d+(?:\.\d+)?)", msg, re.I)
        if fillet or re.search(r"\bfillet\b", msg, re.I):
            fr = float(fillet.group(1)) if fillet else 1.0
            expr += f" | bevel(outer_rim, {fr:g})"
        lines.append(expr)
        summary = f"{name} {w:g}×{d:g}×{h:g} mm"
        return ScultaPlan(code="\n".join(lines) + "\n", summary=summary, raw={"source": "heuristic"})

    if re.search(r"\b(?:make|build|create|model)\b.{0,40}\b(?:a\s+)?(?:cube|box)\b", msg, re.I):
        side = 20.0
        m = re.search(r"(\d+(?:\.\d+)?)\s*mm", msg, re.I)
        if m:
            side = float(m.group(1))
        elif dims:
            side = dims[0]
        lines.append(f"part = box({side:g}, {side:g}, {side:g})")
        return ScultaPlan(
            code="\n".join(lines) + "\n",
            summary=f"cube {side:g} mm",
            raw={"source": "heuristic"},
        )

    cyl = re.search(
        r"\b(?:make|build|create|model)\b.{0,40}\b(?:a\s+)?(?:cylinder|cyl)\b|"
        r"\b(?:cylinder|cyl)\b.{0,40}\b(?:Ø|diameter|dia\.?|r(?:adius)?)\s*[:=]?\s*(\d+(?:\.\d+)?)",
        msg,
        re.I,
    )
    if cyl:
        r = 10.0
        h = 20.0
        dm = re.search(r"(?:Ø|diameter|dia\.?)\s*[:=]?\s*(\d+(?:\.\d+)?)", msg, re.I)
        if dm:
            r = float(dm.group(1)) / 2.0
        hm = re.search(r"(?:h(?:eight)?|tall|thick(?:ness)?)\s*[:=]?\s*(\d+(?:\.\d+)?)", msg, re.I)
        if hm:
            h = float(hm.group(1))
        lines.append(f"part = cyl({r:g}, {h:g})")
        return ScultaPlan(
            code="\n".join(lines) + "\n",
            summary=f"cylinder Ø{r * 2:g}×{h:g} mm",
            raw={"source": "heuristic"},
        )

    return None


def _coerce(data: dict[str, Any]) -> ScultaPlan:
    clarify = data.get("clarify")
    if isinstance(clarify, str) and clarify.strip():
        return ScultaPlan(code=None, summary="", clarify=clarify.strip(), raw=data)

    code = data.get("code")
    if not isinstance(code, str) or not code.strip():
        return ScultaPlan(
            code=None,
            summary="",
            clarify="What should I model — shape and sizes in mm?",
            raw=data,
        )
    code = code.strip()
    if "units(" not in code:
        code = 'units("mm")\n' + code
    summary = str(data.get("summary") or "part").strip() or "part"
    return ScultaPlan(code=code if code.endswith("\n") else code + "\n", summary=summary, raw=data)


def plan_pipe(message: str, *, history: list[dict[str, str]] | None = None) -> ScultaPlan:
    """Plan a Sculta-Pipe script from the owner's idea."""
    from friday.prompts import sculta_planner_prompt

    prompt = sculta_planner_prompt(message=message.strip(), history=history or [])
    try:
        from friday.models.local import _stream_chat
        from friday.models.manager import get_model_manager

        get_model_manager().ensure_loaded("chat")
        text, _ = _stream_chat(
            [{"role": "user", "content": prompt}],
            format_schema=_PIPE_SCHEMA,
            num_predict=768,
            num_ctx=2048,
        )
        raw = text.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
        data = json.loads(raw)
        if isinstance(data, dict):
            planned = _coerce(data)
            if planned.code:
                return planned
            if planned.clarify:
                return planned
    except Exception:
        pass

    heuristic = _heuristic_plan(message)
    if heuristic is not None:
        return heuristic
    return ScultaPlan(
        code=None,
        summary="",
        clarify="Describe the part in mm — for example a 40×30×10 plate with a Ø6 hole.",
        error="planner unavailable",
    )
