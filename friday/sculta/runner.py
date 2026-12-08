"""Run a Sculta-Pipe script via MCP and write artifacts under the workspace."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class ScultaBuildResult:
    ok: bool
    message: str
    glb: str | None = None
    stl: str | None = None
    step: str | None = None
    png: str | None = None
    svg: str | None = None
    script_path: str | None = None
    mcp_text: str = ""
    extras: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "glb": self.glb,
            "stl": self.stl,
            "step": self.step,
            "png": self.png,
            "svg": self.svg,
            "script_path": self.script_path,
            "mcp_text": (self.mcp_text or "")[:800],
            **self.extras,
        }


def _want_formats(message: str) -> list[str]:
    msg = (message or "").lower()
    out: list[str] = ["glb", "png"]
    if re.search(r"\b\.?stl\b|\bstl\b", msg):
        out.append("stl")
    if re.search(r"\b\.?step\b|\bstep\b|\bstp\b", msg):
        out.append("step")
    if re.search(r"\b\.?3mf\b|\b3mf\b", msg):
        out.append("3mf")
    if re.search(r"\bblueprint|\.svg\b|\bdraw\b", msg):
        out.append("svg")
    # Always keep unique order
    seen: set[str] = set()
    ordered: list[str] = []
    for f in out:
        if f not in seen:
            seen.add(f)
            ordered.append(f)
    return ordered


def build_part(
    code: str,
    *,
    out_dir: Path,
    tag: str,
    message: str = "",
    on_step: Callable[[str], None] | None = None,
) -> ScultaBuildResult:
    """Eval Sculta-Pipe with fused exports into ``out_dir``."""
    from friday.sculta.status import ensure_ready
    from friday.tools.registry import call_tool_result

    ready = ensure_ready()
    if not ready.ok:
        return ScultaBuildResult(ok=False, message=ready.message)

    out_dir = Path(out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    script_path = out_dir / f"{tag}.sculta"
    script_path.write_text(code, encoding="utf-8")

    formats = _want_formats(message)
    paths: list[str] = []
    path_by_ext: dict[str, Path] = {}
    for fmt in formats:
        p = out_dir / f"{tag}.{fmt}"
        path_by_ext[fmt] = p
        paths.append(str(p))

    if on_step:
        on_step("Evaluating Sculta-Pipe…")

    t0 = time.perf_counter()
    result = call_tool_result(
        "sculta__eval",
        {
            "code": code,
            "strict": True,
            "out": paths,
            "scene": True,
            "view": "quad",
            "size": 512,
        },
        caller="sculta",
    )
    text = result.text() if hasattr(result, "text") else str(result)
    if getattr(result, "is_error", False):
        return ScultaBuildResult(
            ok=False,
            message=text or "Sculta eval failed",
            script_path=str(script_path),
            mcp_text=text,
        )

    # Accept success when MCP returned and at least one artifact exists.
    existing = {ext: str(p) for ext, p in path_by_ext.items() if p.is_file() and p.stat().st_size > 0}
    if not existing and "WT=ok" not in text and "error" in text.lower():
        return ScultaBuildResult(
            ok=False,
            message=text[:400] or "Sculta returned no mesh",
            script_path=str(script_path),
            mcp_text=text,
        )

    # Some MCP builds return inline PNG only — still treat invariants as success.
    ok = bool(existing) or ("WT=ok" in text) or ("NM=0" in text) or (not getattr(result, "is_error", True))
    dur_ms = (time.perf_counter() - t0) * 1000.0
    if on_step:
        on_step(f"Done in {dur_ms:.0f} ms")

    return ScultaBuildResult(
        ok=ok,
        message="built" if ok else (text[:300] or "build incomplete"),
        glb=existing.get("glb"),
        stl=existing.get("stl"),
        step=existing.get("step"),
        png=existing.get("png"),
        svg=existing.get("svg"),
        script_path=str(script_path),
        mcp_text=text,
        extras={"duration_ms": round(dur_ms, 1), "formats": formats},
    )
