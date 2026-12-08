"""Sculta enablement and MCP readiness."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def sculta_enabled() -> bool:
    try:
        from friday.runtime.prefs import get as pref_get

        return bool(pref_get("sculta_enabled"))
    except Exception:  # noqa: BLE001
        return False


@dataclass
class ScultaReady:
    ok: bool
    message: str
    mcp_status: str = "unknown"
    tools: list[str] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "mcp_status": self.mcp_status,
            "tools": list(self.tools or []),
        }


def ensure_ready(*, wait_s: float = 120.0) -> ScultaReady:
    """Start Sculta MCP if needed and wait until tools are registered."""
    if not sculta_enabled():
        return ScultaReady(
            ok=False,
            message="Sculta is off — enable Systems → CAD → Sculta MCP",
            mcp_status="disabled",
        )

    try:
        from friday.mcp_client.manager import get_mcp_manager
    except Exception as exc:  # noqa: BLE001
        return ScultaReady(ok=False, message=f"MCP manager unavailable: {exc}", mcp_status="error")

    mgr = get_mcp_manager()
    try:
        mgr.load()
    except Exception as exc:  # noqa: BLE001
        return ScultaReady(ok=False, message=f"MCP config error: {exc}", mcp_status="error")

    states = {row["name"]: row for row in mgr.status()}
    row = states.get("sculta")
    if row is None:
        return ScultaReady(
            ok=False,
            message="sculta is missing from config/mcp_servers.yaml",
            mcp_status="missing",
        )

    status = str(row.get("status") or "stopped")
    if status != "ready":
        try:
            mgr.start("sculta")
        except Exception as exc:  # noqa: BLE001
            return ScultaReady(ok=False, message=f"Could not start Sculta MCP: {exc}", mcp_status="error")
        if not mgr.wait_ready("sculta", timeout=float(wait_s)):
            after = {r["name"]: r for r in mgr.status()}.get("sculta") or {}
            err = (after.get("error") or "startup timed out").strip()
            return ScultaReady(
                ok=False,
                message=f"Sculta MCP not ready — {err}. Need Node 18+ / npx for sculta-3d.",
                mcp_status=str(after.get("status") or "error"),
            )
        states = {r["name"]: r for r in mgr.status()}
        row = states.get("sculta") or row
        status = str(row.get("status") or "ready")

    tools = list(row.get("tools") or [])
    if "sculta__eval" not in tools:
        # Tools list may be registry names; also accept bare names from remote_tools.
        remotes = row.get("tools") or []
        if not any("eval" in str(t) for t in remotes):
            # Re-read — status() nests tools as dicts sometimes
            pass
    tool_names: list[str] = []
    for t in row.get("tools") or []:
        if isinstance(t, dict):
            tool_names.append(str(t.get("registry_name") or t.get("name") or ""))
        else:
            tool_names.append(str(t))
    if not any(n.endswith("__eval") or n == "eval" for n in tool_names):
        # status().tools is usually a list of registry names (strings)
        if not any("eval" in n for n in tool_names):
            return ScultaReady(
                ok=False,
                message="Sculta MCP is up but eval tool is missing",
                mcp_status=status,
                tools=tool_names,
            )

    return ScultaReady(
        ok=True,
        message="Sculta MCP ready",
        mcp_status=status,
        tools=tool_names,
    )
