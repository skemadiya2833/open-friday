"""Sculta skill — plan Sculta-Pipe, eval via MCP, save under workspace/cad."""

from __future__ import annotations

import re
import time
from pathlib import Path

from friday.skills.base import Skill, SkillContext, SkillManifest, SkillResult

_ENABLE = re.compile(r"(?i)\b(enable|turn on|switch on)\b.{0,24}\bsculta\b")
_DISABLE = re.compile(r"(?i)\b(disable|turn off|switch off)\b.{0,24}\bsculta\b")
_STATUS = re.compile(
    r"(?i)\bsculta\b.{0,40}\b(status|ready|setup)\b|"
    r"\b(is|are)\b.{0,20}\bsculta\b.{0,30}\b(ready|working|on|off)\b|"
    r"^\s*sculta(\s+status)?\s*$",
)
_PLAN_ONLY = re.compile(r"(?i)\b(plan only|just (the )?plan|don't build|do not build|script only)\b")


class SkillHandler(Skill):
    manifest = SkillManifest(
        id="sculta",
        name="Sculta (agent CAD)",
        description="Plan and build watertight parts with Sculta MCP",
        priority=89,
    )

    def run(self, ctx: SkillContext) -> SkillResult:
        from friday.persona import owner_name
        from friday.runtime.prefs import update as prefs_update
        from friday.sculta.status import ensure_ready, sculta_enabled

        msg = (ctx.message or "").strip()
        owner = owner_name()

        if _DISABLE.search(msg):
            prefs_update({"sculta_enabled": False})
            return SkillResult(
                reply=f"Sculta MCP is off, {owner}. Say enable Sculta anytime.",
                skill_id="sculta",
                metadata={"sculta_enabled": False},
            )

        if _ENABLE.search(msg):
            prefs_update({"sculta_enabled": True})
            ready = ensure_ready(wait_s=90.0)
            if ready.ok:
                reply = "Sculta is on and ready. Describe a part in mm and I'll build it."
            else:
                reply = (
                    f"Sculta is enabled, {owner}, but MCP isn't hot yet — {ready.message}. "
                    "Need Node 18+; say build again in a moment."
                )
            return SkillResult(
                reply=reply,
                skill_id="sculta",
                metadata={"sculta_enabled": True, "ready": ready.as_dict()},
            )

        if _STATUS.search(msg):
            on = sculta_enabled()
            if not on:
                return SkillResult(
                    reply=f"Sculta MCP is off, {owner}. Enable it in Systems → CAD, or say enable Sculta.",
                    skill_id="sculta",
                    metadata={"sculta_enabled": False},
                )
            ready = ensure_ready(wait_s=30.0)
            reply = (
                f"Sculta is ready, {owner}."
                if ready.ok
                else f"Sculta is on but not ready — {ready.message}"
            )
            return SkillResult(
                reply=reply,
                skill_id="sculta",
                metadata={"sculta_enabled": True, "ready": ready.as_dict()},
            )

        if not sculta_enabled():
            return SkillResult(
                reply=(
                    f"Sculta MCP is off, {owner}. Enable Systems → CAD → Sculta MCP "
                    "(or say enable Sculta). For FreeCAD / .FCStd, say FreeCAD."
                ),
                skill_id="sculta",
                metadata={"sculta_enabled": False},
            )

        return self._plan_and_build(ctx, owner, msg)

    def _plan_and_build(self, ctx: SkillContext, owner: str, msg: str) -> SkillResult:
        from friday.config import WORKSPACE_DIR
        from friday.sculta.planner import plan_pipe
        from friday.sculta.runner import build_part
        from friday.sculta.status import ensure_ready

        plan_only = bool(_PLAN_ONLY.search(msg))
        ctx.emit("activity", {"step": "sculta_plan", "message": "Planning the part…"})
        ctx.emit("status", {"status": "thinking"})
        plan = plan_pipe(msg, history=ctx.history)

        if plan.clarify and not plan.code:
            ctx.emit("status", {"status": "idle"})
            return SkillResult(
                reply=plan.clarify,
                skill_id="sculta",
                metadata={"clarify": True, "raw": plan.raw},
            )

        assert plan.code is not None
        summary = plan.summary or "part"
        out = Path(WORKSPACE_DIR).expanduser().resolve() / "cad" / "sculta"
        out.mkdir(parents=True, exist_ok=True)
        tag = f"part_{int(time.time())}"
        script_path = out / f"{tag}.sculta"
        script_path.write_text(plan.code, encoding="utf-8")

        if plan_only:
            ctx.emit("status", {"status": "idle"})
            return SkillResult(
                reply=f"Plan locked in, {owner}: {summary}. Script at {script_path.name}. Not building yet.",
                skill_id="sculta",
                metadata={
                    "planned": True,
                    "built": False,
                    "script_path": str(script_path),
                    "summary": summary,
                    "code": plan.code,
                },
            )

        ctx.emit("activity", {"step": "sculta_ready", "message": f"Got it — {summary}. Starting Sculta…"})
        ctx.emit("status", {"status": "acting"})
        ready = ensure_ready(wait_s=120.0)
        if not ready.ok:
            ctx.emit("status", {"status": "idle"})
            return SkillResult(
                reply=f"I lined up {summary}, but Sculta isn't ready — {ready.message}",
                skill_id="sculta",
                metadata={
                    "planned": True,
                    "built": False,
                    "script_path": str(script_path),
                    "summary": summary,
                    "ready": ready.as_dict(),
                },
            )

        def _step(m: str) -> None:
            ctx.emit("activity", {"step": "sculta_build", "message": m[:120]})

        result = build_part(plan.code, out_dir=out, tag=tag, message=msg, on_step=_step)
        ctx.emit("status", {"status": "idle"})

        if result.ok:
            bits = [p for p in (result.glb, result.stl, result.step, result.png, result.svg) if p]
            where = Path(bits[0]).name if bits else script_path.name
            reply = f"Done, {owner} — {summary}. Saved as {where}."
        else:
            reply = f"I had {summary} ready but Sculta hit a snag — {(result.message or 'unknown')[:120]}"
        return SkillResult(
            reply=reply,
            skill_id="sculta",
            metadata={
                "planned": True,
                "built": result.ok,
                "summary": summary,
                "code": plan.code,
                **result.as_dict(),
            },
        )
