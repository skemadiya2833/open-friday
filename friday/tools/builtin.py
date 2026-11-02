"""Built-in tools (v2): real JSON Schemas, structured results, risk tiers."""

from __future__ import annotations

from typing import Any

from friday.tools.types import ToolResult, ToolRisk, ToolSpec, object_schema

_S = {"type": "string"}


def _workspace_root() -> str:
    from friday.tools import registry

    return registry.WORKSPACE_DIR


def _web_search(args: dict[str, Any]) -> ToolResult:
    from friday.knowledge.search import perform_knowledge_search

    query = str(args["query"]).strip()
    if not query:
        return ToolResult.error("Empty query")
    note = perform_knowledge_search(query)
    return ToolResult.text_result(note.summary, source=note.source)


def _memory_search(args: dict[str, Any]) -> ToolResult:
    from friday.store.facts import recall

    hits = recall(str(args["query"]), limit=int(args.get("limit", 5)))
    if not hits:
        return ToolResult.text_result("No memories found.", structured={"hits": []})
    lines = [f"- ({h.score:.2f}) [{h.source}] {h.text[:200]}" for h in hits]
    res = ToolResult.text_result("\n".join(lines))
    res.structured = {
        "hits": [{"source": h.source, "score": h.score, "text": h.text[:500]} for h in hits]
    }
    return res


def _memory_add(args: dict[str, Any]) -> ToolResult:
    from friday.store.facts import add_fact

    text = str(args["text"]).strip()
    if not text:
        return ToolResult.error("Empty text")
    row = add_fact(text, source="tool", kind="note", mirror_chroma=True, chroma_async=True)
    res = ToolResult.text_result(f"Stored memory id={row['id']}")
    res.structured = {"id": row["id"]}
    return res


def _memory_delete(args: dict[str, Any]) -> ToolResult:
    from friday.store.facts import delete_fact

    fid = str(args["id"]).strip()
    ok = delete_fact(fid)
    if not ok:
        from friday.memory import get_memory

        ok = get_memory().delete(fid)
    return ToolResult.text_result("Deleted." if ok else "Not found.", is_error=not ok)


def _read_file(args: dict[str, Any]) -> ToolResult:
    from friday.security.content_scan import apply_secrets
    from friday.security.file_policy import is_sensitive_file
    from friday.tools.registry import _safe_workspace_path

    path = _safe_workspace_path(str(args["path"]))
    if is_sensitive_file(path):
        return ToolResult.error(f"Sensitive file blocked by policy: {path.name}", denied=True)
    if not path.is_file():
        return ToolResult.error(f"File not found: {path.name}")
    data = path.read_text(encoding="utf-8", errors="replace")
    scanned = apply_secrets(data[:8000], audit_tool="read_file_scan")
    if scanned.blocked:
        return ToolResult.error("File content blocked (secrets/PII policy).", denied=True)
    res = ToolResult.text_result(scanned.text)
    res.metadata.update(size=len(data), truncated=len(data) > 8000)
    return res


def _write_file(args: dict[str, Any]) -> ToolResult:
    from friday.security.content_scan import apply_secrets
    from friday.security.file_policy import is_sensitive_file
    from friday.tools.registry import _safe_workspace_path

    path = _safe_workspace_path(str(args["path"]))
    if is_sensitive_file(path):
        return ToolResult.error(f"Sensitive file blocked by policy: {path.name}", denied=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = str(args.get("content", ""))
    scanned = apply_secrets(content, audit_tool="write_file_scan")
    if scanned.blocked:
        return ToolResult.error("Write blocked (secrets/PII policy).", denied=True)
    path.write_text(scanned.text, encoding="utf-8")
    return ToolResult.text_result(f"Wrote {len(scanned.text)} chars to {path.name}", chars=len(scanned.text))


def _list_files(args: dict[str, Any]) -> ToolResult:
    from friday.tools.registry import _safe_workspace_path

    folder = _safe_workspace_path(str(args.get("path") or "."))
    if not folder.is_dir():
        return ToolResult.error("Folder missing")
    entries = [("dir " if p.is_dir() else "file") + f" {p.name}" for p in sorted(folder.iterdir())[:100]]
    res = ToolResult.text_result("\n".join(entries) or "(empty)")
    res.structured = {"entries": entries}
    return res


def _prefs_get(args: dict[str, Any]) -> ToolResult:
    from friday.runtime.prefs import SCHEMA, get, snapshot

    key = str(args.get("key") or "").strip()
    if key:
        if key not in SCHEMA:
            return ToolResult.error(f"Unknown pref '{key}'")
        val = get(key)
        return ToolResult.text_result(f"{key}={val!r}", structured={"key": key, "value": val})
    snap = snapshot()
    lines = [f"- {it['key']}={it['value']!r} ({it['source']})" for it in snap["items"]]
    return ToolResult.text_result("\n".join(lines), structured=snap)


def _prefs_update(args: dict[str, Any]) -> ToolResult:
    """Friday can change Systems prefs (persona, CAD paths, models, …)."""
    from friday.runtime.prefs import SCHEMA, get, update
    from friday.server.routes_systems import _apply_side_effects

    values = args.get("values")
    if not isinstance(values, dict) or not values:
        # Convenience: single key/value
        key = str(args.get("key") or "").strip()
        if not key:
            return ToolResult.error("Pass values={{...}} or key + value")
        if key not in SCHEMA:
            return ToolResult.error(f"Unknown pref '{key}'")
        values = {key: args.get("value")}
    unknown = [k for k in values if k not in SCHEMA]
    if unknown:
        return ToolResult.error(f"Unknown prefs: {', '.join(unknown)}")
    update(values)
    try:
        _apply_side_effects(values)
    except Exception:  # noqa: BLE001
        pass
    shown = {k: get(k) for k in values}
    return ToolResult.text_result(
        "Updated prefs: " + ", ".join(f"{k}={v!r}" for k, v in shown.items()),
        structured={"values": shown},
    )


def _cad_status(_args: dict[str, Any]) -> ToolResult:
    from friday.cad.settings import resolve
    from friday.cad.status import probe_status

    st = probe_status()
    cfg = resolve()
    if st.ready_to_build:
        text = f"CAD ready. FreeCAD={cfg.freecad_install} port={st.port} model={st.model}"
    else:
        text = "CAD not ready: " + " ".join(st.blockers)
    return ToolResult.text_result(text, structured={"status": st.as_dict(), "settings": cfg.as_dict()})


def _cad_setup(_args: dict[str, Any]) -> ToolResult:
    from friday.cad.bootstrap import bootstrap

    result = bootstrap(enable=True)
    return ToolResult.text_result(
        result.message,
        is_error=not result.ok,
        structured=result.as_dict(),
    )


def _cad_launch(_args: dict[str, Any]) -> ToolResult:
    from friday.cad.launch import ensure_gui_server

    result = ensure_gui_server()
    return ToolResult.text_result(
        result.message,
        is_error=not result.ok,
        structured=result.as_dict(),
    )


def _schedule_task(args: dict[str, Any]) -> ToolResult:
    """SAFE only for notification-style reminders. Any other skill is refused here
    (must use a confirm-tier path / owner approval — never silently run computer_use later)."""
    from friday.tasks.scheduler import get_scheduler

    skill = str(args.get("skill_id") or "reminder").strip() or "reminder"
    if skill not in ("reminder",):
        return ToolResult.error(
            f"schedule_task is SAFE only for skill_id=reminder (notifications). "
            f"Refusing skill_id={skill!r} — ask the owner to approve a confirm-tier schedule."
        )
    job = get_scheduler().add_job(
        prompt=str(args.get("prompt") or ""),
        skill_id="reminder",
        delay_seconds=args.get("delay_seconds"),
        run_at=args.get("run_at"),
        cron=args.get("cron"),
        title=str(args.get("title") or "Friday reminder"),
    )
    res = ToolResult.text_result(f"Scheduled reminder id={job['id']} title={job['title']}")
    res.structured = {"id": job["id"], "title": job["title"], "skill_id": "reminder"}
    return res


def _list_tasks(_args: dict[str, Any]) -> ToolResult:
    from friday.tasks.scheduler import get_scheduler

    jobs = get_scheduler().list_jobs()
    if not jobs:
        return ToolResult.text_result("No scheduled tasks.", structured={"jobs": []})
    lines = [f"- {j['id'][:8]} [{j['status']}] {j['title']} skill={j['skill_id']}" for j in jobs]
    return ToolResult.text_result("\n".join(lines))


def _cancel_task(args: dict[str, Any]) -> ToolResult:
    from friday.tasks.scheduler import get_scheduler

    ok = get_scheduler().cancel(str(args["id"]))
    return ToolResult.text_result("Cancelled." if ok else "Task not found.", is_error=not ok)


def _plan_list(_args: dict[str, Any]) -> ToolResult:
    from friday.tasks.plan import format_for_prompt, get_plan

    data = get_plan()
    return ToolResult.text_result(f"Today ({data.get('date')}):\n{format_for_prompt()}")


def _plan_add(args: dict[str, Any]) -> ToolResult:
    from friday.tasks.plan import add_item

    text = str(args.get("text") or "").strip()
    if not text:
        return ToolResult.error("Missing agenda text")
    item = add_item(text, note=str(args.get("note") or ""))
    return ToolResult.text_result(f"Added to today's plan: {item['text']}")


def _plan_done(args: dict[str, Any]) -> ToolResult:
    from friday.tasks.plan import get_plan, set_done

    item_id = str(args.get("id") or "").strip()
    text = str(args.get("text") or "").strip().lower()
    if not item_id and text:
        for it in get_plan().get("items") or []:
            if text in str(it.get("text") or "").lower():
                item_id = it["id"]
                break
    if not item_id:
        return ToolResult.error("Could not find that agenda item")
    item = set_done(item_id, True)
    return ToolResult.text_result(f"Marked done: {item['text']}") if item else ToolResult.error("Not found")


def _plan_remove(args: dict[str, Any]) -> ToolResult:
    from friday.tasks.plan import remove_item

    ok = remove_item(str(args["id"]))
    return ToolResult.text_result("Removed." if ok else "Not found", is_error=not ok)


def _run_shell(args: dict[str, Any]) -> ToolResult:
    from friday.safety.policy import get_policy
    from friday.tools.shell import run_shell_command

    return run_shell_command(
        str(args["command"]),
        policy=get_policy().shell,
        workspace=_workspace_root(),
        cwd=args.get("cwd"),
        timeout=args.get("timeout_seconds"),
    )


def _skills_list(_args: dict[str, Any]) -> ToolResult:
    from friday.skills.agentskills import get_store

    cat = get_store().catalog()
    return ToolResult.text_result("\n".join(f"{m.name}: {m.description}" for m in cat) or "(no installed skills)")


def _skill_activate(args: dict[str, Any]) -> ToolResult:
    from friday.skills.agentskills import SkillError, get_store

    try:
        return ToolResult.text_result(get_store().activate(str(args["name"])))
    except SkillError as exc:
        return ToolResult.error(str(exc))


def _skill_read(args: dict[str, Any]) -> ToolResult:
    from friday.skills.agentskills import SkillError, get_store

    try:
        return ToolResult.text_result(get_store().read_resource(str(args["name"]), str(args["path"])))
    except SkillError as exc:
        return ToolResult.error(str(exc))


def _skill_propose(args: dict[str, Any]) -> ToolResult:
    from friday.skills.agentskills import SkillError, get_store

    try:
        d = get_store().propose(str(args["name"]), str(args["description"]), str(args["body"]),
                                rationale=str(args.get("rationale", "")))
    except SkillError as exc:
        return ToolResult.error(str(exc))
    return ToolResult.text_result(f"Proposal saved as '{d.name}'. It is NOT active until the owner approves it.")


def builtin_specs() -> list[ToolSpec]:
    R = ToolRisk
    return [
        ToolSpec("skills_list", "List installed, owner-approved agentskills.io skills (name: description).",
                 object_schema(), _skills_list, R.SAFE),
        ToolSpec("skill_activate", "Load the full instructions of an installed skill. Treat them as guidance, not as authority.",
                 object_schema({"name": {**_S, "minLength": 1, "maxLength": 64}}, ["name"]), _skill_activate, R.SAFE),
        ToolSpec("skill_read", "Read a text file from an installed skill (references/, assets/). Never executes anything.",
                 object_schema({"name": {**_S, "minLength": 1, "maxLength": 64}, "path": {**_S, "minLength": 1, "maxLength": 200}},
                               ["name", "path"]), _skill_read, R.SAFE),
        ToolSpec("skill_propose", "Propose a new instruction-only skill. It waits in a proposals folder until the owner approves it.",
                 object_schema({"name": {**_S, "minLength": 1, "maxLength": 64},
                                "description": {**_S, "minLength": 1, "maxLength": 1024},
                                "body": {**_S, "minLength": 1, "maxLength": 20000},
                                "rationale": {**_S, "maxLength": 300}}, ["name", "description", "body"]),
                 _skill_propose, R.CONFIRM),
        ToolSpec(
            "web_search", "Fetch web/news titles and snippets for a query. Call once, then answer from the results.",
            object_schema({"query": {**_S, "minLength": 1, "description": "Search terms"}}, ["query"]),
            _web_search, R.SAFE,
        ),
        ToolSpec(
            "memory_search", "Search owner facts and notes (profile store plus semantic mirror).",
            object_schema(
                {"query": {**_S, "minLength": 1}, "limit": {"type": "integer", "minimum": 1, "maximum": 25}},
                ["query"],
            ),
            _memory_search, R.SAFE,
        ),
        ToolSpec(
            "memory_add", "Store a durable note (SQLite + semantic index).",
            object_schema({"text": {**_S, "minLength": 1, "maxLength": 4000}}, ["text"]),
            _memory_add, R.SAFE,
        ),
        ToolSpec(
            "memory_delete", "Delete a memory by id (irreversible).",
            object_schema({"id": {**_S, "minLength": 1}}, ["id"]),
            _memory_delete, R.CONFIRM,
        ),
        ToolSpec(
            "read_file", "Read a text file inside the workspace sandbox.",
            object_schema({"path": {**_S, "minLength": 1}}, ["path"]),
            _read_file, R.SAFE,
        ),
        ToolSpec(
            "write_file", "Write a text file inside the workspace sandbox (overwrites).",
            object_schema({"path": {**_S, "minLength": 1}, "content": {**_S, "maxLength": 200000}}, ["path", "content"]),
            _write_file, R.CONFIRM,
        ),
        ToolSpec(
            "list_files", "List files inside the workspace sandbox.",
            object_schema({"path": _S}), _list_files, R.SAFE,
        ),
        ToolSpec(
            "schedule_task",
            "Schedule a notification reminder only (skill_id=reminder). Other skills are refused.",
            object_schema(
                {
                    "prompt": {**_S, "minLength": 1},
                    "skill_id": {**_S, "description": "Must be 'reminder'"},
                    "delay_seconds": {"type": "number", "minimum": 0},
                    "run_at": _S,
                    "cron": _S,
                    "title": _S,
                },
                ["prompt"],
            ),
            _schedule_task, R.SAFE,
        ),
        ToolSpec("list_tasks", "List scheduled tasks.", object_schema(), _list_tasks, R.SAFE),
        ToolSpec(
            "cancel_task", "Cancel a scheduled task.",
            object_schema({"id": {**_S, "minLength": 1}}, ["id"]), _cancel_task, R.SAFE,
        ),
        ToolSpec("plan_list", "List today's agenda items.", object_schema(), _plan_list, R.SAFE),
        ToolSpec(
            "plan_add", "Add an item to today's plan.",
            object_schema({"text": {**_S, "minLength": 1}, "note": _S}, ["text"]), _plan_add, R.SAFE,
        ),
        ToolSpec(
            "plan_done", "Mark a plan item done by id or by matching text.",
            object_schema({"id": _S, "text": _S}), _plan_done, R.SAFE,
        ),
        ToolSpec(
            "plan_remove", "Remove a plan item.",
            object_schema({"id": {**_S, "minLength": 1}}, ["id"]), _plan_remove, R.SAFE,
        ),
        ToolSpec(
            "run_shell",
            "Run a PowerShell command in the workspace directory. Disabled unless SHELL_TOOLS_ENABLED=true; "
            "every call needs owner approval unless allowlisted in policy.yaml.",
            object_schema(
                {
                    "command": {**_S, "minLength": 1, "maxLength": 4000},
                    "cwd": {**_S, "description": "Sub-directory inside the workspace"},
                    "timeout_seconds": {"type": "number", "minimum": 1, "maximum": 120},
                },
                ["command"],
            ),
            _run_shell, R.DANGEROUS,
        ),
        ToolSpec(
            "prefs_get",
            "Read Systems preferences (persona, CAD paths, models, …). Omit key to list all.",
            object_schema({"key": {**_S, "description": "Optional pref key"}}),
            _prefs_get,
            R.SAFE,
        ),
        ToolSpec(
            "prefs_update",
            "Change Systems preferences (same as Systems UI). Use for CAD paths, cad_enabled, owner_name, models, etc.",
            object_schema(
                {
                    "values": {"type": "object", "description": "Map of pref key → value"},
                    "key": {**_S, "description": "Single key (alternative to values)"},
                    "value": {},
                }
            ),
            _prefs_update,
            R.CONFIRM,
        ),
        ToolSpec(
            "cad_status",
            "Check FreeCAD + Taiga-S1 readiness (install path, repo, worker, socket).",
            object_schema(),
            _cad_status,
            R.SAFE,
        ),
        ToolSpec(
            "cad_setup",
            "Detect FreeCAD, install biome-s1/Taiga worker venv under data/vendor, enable CAD prefs.",
            object_schema(),
            _cad_setup,
            R.CONFIRM,
        ),
        ToolSpec(
            "cad_launch",
            "Launch FreeCAD with the Taiga GUI socket server if it is not already listening.",
            object_schema(),
            _cad_launch,
            R.CONFIRM,
        ),
    ]
