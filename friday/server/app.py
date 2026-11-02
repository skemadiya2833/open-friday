"""Friday Control Center — FastAPI backend."""

from __future__ import annotations

import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import (
    FastAPI,
    File,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from friday.config import (
    API_TOKEN,
    DATA_DIR,
    EMBED_MODEL,
    EXTRA_ALLOWED_HOSTS,
    EXTRA_ALLOWED_ORIGINS,
    SERVER_HOST,
    SERVER_PORT,
    SERVER_TLS_PORT,
    VOICE_ENABLED,
    ensure_data_dirs,
    resolve_chat_model,
)
from friday.server.routes_activity import router as activity_router
from friday.server.routes_assistant import router as assistant_router
from friday.server.routes_auth import router as auth_router
from friday.server.routes_cad import router as cad_router
from friday.server.routes_calendar import router as calendar_router
from friday.server.routes_camera import router as camera_router
from friday.server.routes_experience import router as experience_router
from friday.server.routes_feedback import router as feedback_router
from friday.server.routes_plans import router as plans_router
from friday.server.routes_presence import router as presence_router
from friday.server.routes_reminders import router as reminders_router
from friday.server.routes_reports import router as reports_router
from friday.server.routes_runs import router as runs_router
from friday.server.routes_skillmd import router as skillmd_router
from friday.server.routes_systems import router as systems_router
from friday.server.routes_tools import router as tools_router
from friday.server.routes_training import router as training_router
from friday.server.routes_voice_pocket import router as voice_pocket_router
from friday.server.security import (
    RequestGuard,
    default_allowed_hosts,
    is_loopback,
    set_listen_host,
)

ensure_data_dirs()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        from friday.diagnostics import enforce
        from friday.logs import setup_logging

        enforce()  # clear error + refuse to start on invalid config
        setup_logging()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"[Friday] WARNING: diagnostics unavailable: {exc}")
    try:
        from friday.safety.estop import ensure_started

        ensure_started()
    except Exception as exc:  # noqa: BLE001
        print(f"[Friday] WARNING: emergency stop unavailable: {exc}")
    # Start MCP servers marked `enabled: true` in config/mcp_servers.yaml (none by default).
    try:
        from friday.mcp_client import get_mcp_manager

        get_mcp_manager().start_enabled()
    except Exception as exc:  # noqa: BLE001 - never block the UI on an MCP problem
        print(f"[MCP] startup skipped: {exc}")
    try:
        from friday.channels.telegram import sync_from_prefs

        sync_from_prefs()
    except Exception as exc:  # noqa: BLE001
        print(f"[Telegram] startup skipped: {exc}")
    try:
        from friday.runtime.bootstrap_integrations import sync_integrations_background

        sync_integrations_background()
    except Exception as exc:  # noqa: BLE001
        print(f"[Bootstrap] skipped: {exc}")
    try:
        from friday.tasks.scheduler import get_scheduler

        get_scheduler()  # arm saved reminders; late ones are delivered immediately
        try:
            from friday.briefing.morning import sync_builtin_job

            sync_builtin_job()
            from friday.briefing.eod import sync_builtin_job as sync_eod
            from friday.briefing.weekly import sync_builtin_job as sync_weekly

            sync_eod()
            sync_weekly()
        except Exception as exc:  # noqa: BLE001
            print(f"[Briefing] sync skipped: {exc}")
    except Exception as exc:  # noqa: BLE001
        print(f"[Tasks] scheduler startup skipped: {exc}")
    try:
        from friday.presence.registry import warm_tts_voice

        warm_tts_voice()
    except Exception as exc:  # noqa: BLE001
        print(f"[TTS] warm skipped: {exc}")
    # Kick chat-model warm in the background so HUD boot often finds Ollama already hot.
    try:
        import threading

        def _boot_warm_chat() -> None:
            try:
                from friday.models.manager import get_model_manager

                tag = get_model_manager().ensure_loaded("chat")
                print(f"[Boot] chat model warm: {tag}")
            except Exception as exc:  # noqa: BLE001
                print(f"[Boot] chat warm skipped: {exc}")

        threading.Thread(target=_boot_warm_chat, name="friday-boot-warm", daemon=True).start()
    except Exception as exc:  # noqa: BLE001
        print(f"[Boot] warm thread skipped: {exc}")
    try:
        from friday.presence.desk_watch import start_desk_watch

        start_desk_watch()
    except Exception as exc:  # noqa: BLE001
        print(f"[Desk] watch skipped: {exc}")
    yield
    try:
        from friday.presence.desk_watch import stop_desk_watch

        stop_desk_watch()
    except Exception:  # noqa: BLE001
        pass
    try:
        from friday.channels.telegram import stop as stop_telegram

        stop_telegram()
    except Exception:  # noqa: BLE001
        pass
    try:
        from friday.mcp_client import get_mcp_manager

        get_mcp_manager().shutdown()
    except Exception:  # noqa: BLE001
        pass
    try:
        from friday.tasks.scheduler import get_scheduler

        get_scheduler().shutdown()
    except Exception:  # noqa: BLE001
        pass
    try:
        from friday.safety.estop import get_estop

        es = get_estop()
        if es is not None:
            es.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        from friday.safety.physical import get_monitor

        get_monitor().stop()
    except Exception:  # noqa: BLE001
        pass


app = FastAPI(title="Friday", version="3.1.0", lifespan=lifespan)


# No CORS: the UI is served same-origin. The guard rejects foreign Host/Origin headers
# (DNS rebinding / CSRF) and enforces a bearer token for non-loopback binds.
def _guard_origins() -> list[str]:
    out = list(EXTRA_ALLOWED_ORIGINS)
    try:
        from friday.auth.config import get_auth_config

        out.extend(get_auth_config().origins)
    except Exception:  # noqa: BLE001
        pass
    return out


app.add_middleware(
    RequestGuard,
    allowed_hosts=default_allowed_hosts(EXTRA_ALLOWED_HOSTS),
    token=API_TOKEN or None,
    extra_origins=_guard_origins(),
)
app.include_router(tools_router)
app.include_router(skillmd_router)
app.include_router(experience_router)
app.include_router(runs_router)
app.include_router(reminders_router)
app.include_router(auth_router)
app.include_router(feedback_router)
app.include_router(training_router)
app.include_router(reports_router)
app.include_router(assistant_router)
app.include_router(calendar_router)
app.include_router(activity_router)
app.include_router(camera_router)
app.include_router(cad_router)
app.include_router(systems_router)
app.include_router(plans_router)
app.include_router(presence_router)
app.include_router(voice_pocket_router)

_ws_clients: list[WebSocket] = []


async def broadcast(event: dict[str, Any]) -> None:
    dead = []
    for ws in _ws_clients:
        try:
            await ws.send_json(event)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _ws_clients.remove(ws)


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None
    skill_override: str | None = None
    voice_mode: bool = False
    humor: str | None = None  # off | dry | full — optional per-request override


class MemoryAddRequest(BaseModel):
    text: str
    collection: str = "memories"


class SkillPatch(BaseModel):
    description: str | None = None
    triggers: list[str] | None = None
    priority: int | None = None
    enabled: bool | None = None


class TaskCreate(BaseModel):
    prompt: str
    title: str = "Friday task"
    skill_id: str = "chat"
    delay_seconds: float | None = None
    run_at: str | None = None
    cron: str | None = None


class TTSRequest(BaseModel):
    text: str
    rate: str | None = None  # Edge rate e.g. +0%, -20%, +15% — natural default +0%
    voice: str | None = None  # optional override (Systems preview)
    engine: str | None = None  # optional: auto|kokoro|pocket|piper|edge|gtts|local


class PlanAddRequest(BaseModel):
    text: str
    note: str = ""


@app.get("/api/health")
def health() -> dict[str, Any]:
    from friday.config import resolve_vision_model

    return {
        "ok": True,
        "vision_model": resolve_vision_model(),
        "chat_model": resolve_chat_model(),
        "embed_model": EMBED_MODEL,
        "voice": VOICE_ENABLED,
        "tls_port": SERVER_TLS_PORT,
    }


@app.post("/api/boot/warmup")
def boot_warmup() -> dict[str, Any]:
    """HUD boot: ping Ollama and ensure the chat model is resident before first turn."""
    from friday.diagnostics.startup import ollama_status
    from friday.models.manager import get_model_manager
    from friday.presence.registry import active_skin

    steps: list[dict[str, Any]] = []
    oll = ollama_status(timeout=3.0)
    steps.append(
        {
            "id": "ollama",
            "ok": bool(oll.get("up")),
            "detail": (
                f"Ollama up · v{oll.get('version')}"
                if oll.get("up")
                else f"Ollama unreachable ({oll.get('error') or 'down'})"
            ),
        }
    )

    chat_tag = resolve_chat_model()
    model_ok = False
    model_detail = f"Chat model {chat_tag}"
    if oll.get("up"):
        try:
            loaded = get_model_manager().ensure_loaded("chat")
            model_ok = True
            model_detail = f"Chat model ready · {loaded}"
        except Exception as exc:  # noqa: BLE001
            model_detail = f"Chat warm failed · {exc}"
    else:
        model_detail = f"Skipped chat warm — Ollama down ({chat_tag})"
    steps.append({"id": "chat_model", "ok": model_ok, "detail": model_detail})

    # Light embed warm when Ollama is up — helps first memory hit; never blocks UI hard.
    embed_ok = False
    embed_detail = f"Embed · {EMBED_MODEL}"
    if oll.get("up"):
        try:
            get_model_manager().ensure_loaded("embed")
            embed_ok = True
            embed_detail = f"Embed ready · {EMBED_MODEL}"
        except Exception as exc:  # noqa: BLE001
            embed_detail = f"Embed warm skipped · {exc}"
    else:
        embed_detail = "Embed warm skipped — Ollama down"
    steps.append({"id": "embed", "ok": embed_ok, "detail": embed_detail})

    skin = active_skin()
    return {
        "ok": bool(oll.get("up") and model_ok),
        "steps": steps,
        "chat_model": chat_tag,
        "skin_id": skin.id,
        "callsign": skin.callsign,
        "display_name": skin.display_name,
    }


@app.get("/api/health/detail")
def health_detail() -> dict[str, Any]:
    from friday.diagnostics import health_report

    return health_report()


@app.get("/api/perf")
def perf_snapshot() -> dict[str, Any]:
    from friday.perf import snapshot

    return snapshot()


@app.get("/api/ops/summary")
def ops_summary_route() -> dict[str, Any]:
    from friday.diagnostics.ops_summary import ops_summary

    return ops_summary()


@app.get("/health", response_class=HTMLResponse)
def health_page() -> str:
    from friday.diagnostics import HEALTH_HTML

    return HEALTH_HTML


@app.post("/api/chat")
def chat(req: ChatRequest) -> dict[str, Any]:
    from friday.assistant.orchestrator import handle_message
    from friday.humor import set_humor_override

    set_humor_override(req.humor)
    try:
        return handle_message(
            req.message,
            session_id=req.session_id,
            skill_override=req.skill_override,
            voice_mode=req.voice_mode,
        )
    finally:
        set_humor_override(None)


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest):
    from friday.assistant.orchestrator import stream_message
    from friday.humor import set_humor_override

    set_humor_override(req.humor)

    def _safe(obj: Any) -> Any:
        if obj is None or isinstance(obj, (bool, int, float, str)):
            return obj
        if isinstance(obj, dict):
            return {
                str(k): _safe(v)
                for k, v in obj.items()
                if str(k) not in {"image", "pil_image", "frame", "screenshot"}
            }
        if isinstance(obj, (list, tuple)):
            return [_safe(v) for v in obj]
        if "Image" in type(obj).__name__:
            return None
        try:
            json.dumps(obj)
            return obj
        except TypeError:
            return str(obj)

    def event_gen():
        try:
            for ev in stream_message(
                req.message,
                session_id=req.session_id,
                skill_override=req.skill_override,
                voice_mode=req.voice_mode,
            ):
                yield f"data: {json.dumps(_safe(ev), default=str)}\n\n"
        finally:
            set_humor_override(None)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@app.get("/api/sessions")
def sessions() -> list[dict[str, Any]]:
    from friday.assistant.session import get_session_store

    return get_session_store().list_sessions()


@app.get("/api/sessions/{session_id}")
def session_detail(session_id: str) -> dict[str, Any]:
    from friday.assistant.session import get_session_store

    s = get_session_store().load(session_id)
    if not s:
        raise HTTPException(404, "Session not found")
    return s.to_dict()


@app.post("/api/sessions")
def new_session() -> dict[str, Any]:
    from friday.assistant.session import get_session_store

    return get_session_store().create().to_dict()


@app.get("/api/skills")
def skills() -> list[dict[str, Any]]:
    from friday.skills.registry import get_registry

    return [m.to_dict() for m in get_registry().list()]


@app.patch("/api/skills/{skill_id}")
def patch_skill(skill_id: str, body: SkillPatch) -> dict[str, Any]:
    from friday.skills.registry import get_registry

    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    m = get_registry().update_manifest(skill_id, patch)
    if not m:
        raise HTTPException(404, "Skill not found")
    return m.to_dict()


@app.post("/api/skills/{skill_id}/enabled")
def set_skill_enabled(skill_id: str, enabled: bool = True) -> dict[str, Any]:
    from friday.skills.registry import get_registry

    if not get_registry().set_enabled(skill_id, enabled):
        raise HTTPException(404, "Skill not found")
    return {"id": skill_id, "enabled": enabled}


@app.get("/api/memory")
def memory_list(collection: str = "memories", limit: int = 100) -> list[dict[str, Any]]:
    from friday.memory import get_memory

    return [
        {"id": h.id, "text": h.text, "score": h.score, "metadata": h.metadata}
        for h in get_memory().list_all(collection=collection, limit=limit)
    ]


@app.get("/api/memory/search")
def memory_search(
    q: str, collection: str = "memories", limit: int = 8
) -> list[dict[str, Any]]:
    from friday.memory import get_memory

    return [
        {"id": h.id, "text": h.text, "score": h.score, "metadata": h.metadata}
        for h in get_memory().search(q, collection=collection, limit=limit)
    ]


@app.post("/api/memory")
def memory_add(body: MemoryAddRequest) -> dict[str, Any]:
    # Durable notes go to SQLite (+ Chroma mirror). Other collections stay vector-only.
    coll = (body.collection or "memories").strip()
    if coll in ("memories", "owner_facts", ""):
        from friday.store.facts import add_fact

        row = add_fact(body.text, source="manual", kind="note", mirror_chroma=True)
        return {"id": row["id"]}
    from friday.memory import get_memory

    cid = get_memory().add(body.text, collection=coll)
    return {"id": cid}


@app.delete("/api/memory/{doc_id}")
def memory_delete(doc_id: str, collection: str = "memories") -> dict[str, Any]:
    from friday.memory.forget import forget_entry

    ok = forget_entry(collection, doc_id)
    if not ok:
        raise HTTPException(404, "Not found")
    return {"deleted": True}


@app.post("/api/memory/forget-all")
def memory_forget_all() -> dict[str, Any]:
    from friday.memory.forget import forget_all

    counts = forget_all()
    return {"ok": True, "cleared": counts}


@app.get("/api/memory/stats")
def memory_stats() -> dict[str, int]:
    from friday.memory import get_memory

    try:
        return get_memory().stats()
    except Exception as exc:
        print(f"[Memory] stats recovery: {exc}")
        from friday.memory import get_memory as gm
        from friday.memory import reset_memory_singleton

        reset_memory_singleton()
        return gm().stats()


@app.get("/api/tasks")
def tasks_list() -> list[dict[str, Any]]:
    from friday.tasks.scheduler import get_scheduler

    return get_scheduler().list_jobs()


@app.post("/api/tasks")
def tasks_create(body: TaskCreate) -> dict[str, Any]:
    from friday.tasks.scheduler import get_scheduler

    skill = (body.skill_id or "reminder").strip()
    if skill in ("morning_briefing", "eod_shutdown", "weekly_review"):
        raise HTTPException(
            400,
            f"{skill} is a built-in owner job — enable it in Settings, not via tasks API",
        )
    return get_scheduler().add_job(
        prompt=body.prompt,
        title=body.title,
        skill_id=skill,
        delay_seconds=body.delay_seconds,
        run_at=body.run_at,
        cron=body.cron,
    )


@app.delete("/api/tasks/{job_id}")
def tasks_cancel(job_id: str) -> dict[str, Any]:
    from friday.tasks.scheduler import get_scheduler

    if not get_scheduler().cancel(job_id):
        raise HTTPException(404, "Not found")
    return {"cancelled": True}


@app.post("/api/tasks/{job_id}/run")
def tasks_run(job_id: str) -> dict[str, Any]:
    from friday.tasks.scheduler import get_scheduler

    if not get_scheduler().run_now(job_id):
        raise HTTPException(404, "Not found")
    return {"started": True}


@app.get("/api/plan/today")
def plan_today() -> dict[str, Any]:
    from friday.tasks.plan import get_plan

    return get_plan()


@app.post("/api/plan/today")
def plan_add(body: PlanAddRequest) -> dict[str, Any]:
    from friday.tasks.plan import add_item

    try:
        return add_item(body.text, note=body.note)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/plan/today/{item_id}/done")
def plan_done(item_id: str, done: bool = True) -> dict[str, Any]:
    from friday.tasks.plan import set_done

    item = set_done(item_id, done)
    if not item:
        raise HTTPException(404, "Not found")
    return item


@app.delete("/api/plan/today/{item_id}")
def plan_delete(item_id: str) -> dict[str, Any]:
    from friday.tasks.plan import remove_item

    if not remove_item(item_id):
        raise HTTPException(404, "Not found")
    return {"deleted": True}


@app.get("/api/briefing/morning")
def briefing_morning_status() -> dict[str, Any]:
    from friday.briefing.morning import status

    return status()


class BriefingToggle(BaseModel):
    enabled: bool
    cron: str | None = None
    speak: bool | None = None


@app.post("/api/briefing/morning")
def briefing_morning_set(body: BriefingToggle) -> dict[str, Any]:
    from friday.briefing.morning import set_enabled

    return set_enabled(body.enabled, cron=body.cron, speak=body.speak)


@app.post("/api/briefing/morning/run")
def briefing_morning_run() -> dict[str, Any]:
    from friday.briefing.morning import run_morning_briefing

    return run_morning_briefing(fetch_world=True)


@app.post("/api/agent/cancel")
def agent_cancel() -> dict[str, Any]:
    """Hard-stop the active computer-use / agent loop (and abort Ollama streams)."""
    from friday.agent.control import cancel_all_agents
    from friday.agent.runs import get_run_manager

    n = cancel_all_agents("api") + 0
    get_run_manager().cancel_all("api")
    return {
        "cancelled": n > 0,
        "message": "halt requested" if n else "no agent running",
    }


@app.get("/api/agent/status")
def agent_status() -> dict[str, Any]:
    from friday.agent.control import live_controllers

    ctrls = live_controllers()
    return {
        "running": bool(ctrls),
        "runs": len(ctrls),
        "cancel_requested": any(c.should_stop() for c in ctrls),
        "paused": any(c.is_paused for c in ctrls),
    }


@app.post("/api/voice/transcribe")
async def voice_transcribe(file: UploadFile = File(...)) -> dict[str, Any]:
    if not VOICE_ENABLED:
        raise HTTPException(400, "Voice disabled")
    from friday.voice.stt import transcribe_bytes

    max_bytes = (
        25 * 1024 * 1024
    )  # ~13 min of 16 kHz mono wav; stops disk/RAM exhaustion
    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(400, "Empty audio upload")
    if len(data) > max_bytes:
        raise HTTPException(413, "Audio upload too large (limit 25 MB)")
    suffix = Path(file.filename or "speech.webm").suffix or ".webm"
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", suffix):
        suffix = ".webm"
    try:
        text = transcribe_bytes(data, suffix=suffix)
    except Exception as exc:
        print(f"[Voice] Transcribe failed: {exc}")
        raise HTTPException(
            status_code=503,
            detail=(
                "Speech recognition failed. Install ffmpeg (and add it to PATH), "
                f"then retry. ({exc})"
            ),
        ) from exc
    return {"text": text or ""}


@app.post("/api/voice/speak")
def voice_speak(body: TTSRequest):
    if not VOICE_ENABLED:
        raise HTTPException(400, "Voice disabled")
    from fastapi.responses import Response

    from friday.voice.tts import synthesize_bytes

    voice = (body.voice or "").strip() or None
    rate = (body.rate or "").strip() or None
    # Stale HUD may still send Edge GuyNeural after a skin switch — prefer active callsign.
    try:
        from friday.presence.registry import active_skin

        skin = active_skin()
        skin_v = (skin.tts_voice or "").strip()
        if not voice:
            voice = skin_v or None
        elif skin_v.startswith(("af_", "bf_", "am_", "bm_")) and (
            "Neural" in voice or voice.startswith("en-")
        ):
            voice = skin_v
        if not rate:
            rate = getattr(skin, "tts_rate", None) or None
    except Exception:  # noqa: BLE001
        pass
    data, mime = synthesize_bytes(
        body.text,
        rate=rate,
        voice=voice,
        engine=(body.engine or "").strip() or None,
    )
    if mime.startswith("text"):
        raise HTTPException(
            503,
            "Neural TTS unavailable — client should use browser SpeechSynthesis.",
        )
    # Talking-head clips sync in the HUD with TTS — no server-side Wav2Lip job.
    return Response(
        content=data,
        media_type=mime,
        headers={"Cache-Control": "no-store", "Content-Length": str(len(data))},
    )


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    _ws_clients.append(ws)
    try:
        while True:
            msg = await ws.receive_text()
            # ping/pong or client events
            if msg == "ping":
                await ws.send_json({"type": "pong"})
    except WebSocketDisconnect:
        if ws in _ws_clients:
            _ws_clients.remove(ws)


def _mount_frontend(application: FastAPI) -> None:
    """Serve Control Center UI.

    Default is ``web/public`` (vanilla, always current). Vite ``web/dist`` only when
    ``FRIDAY_UI=dist`` so a stale build cannot shadow live edits.
    """
    import os

    root = Path(__file__).resolve().parents[2]
    dist = root / "web" / "dist"
    public = root / "web" / "public"
    prefer = (os.getenv("FRIDAY_UI") or "public").strip().lower()
    if prefer == "dist" and dist.exists() and (dist / "index.html").exists():
        application.mount("/", StaticFiles(directory=str(dist), html=True), name="ui")
    elif (public / "index.html").exists():
        application.mount("/", StaticFiles(directory=str(public), html=True), name="ui")
    elif dist.exists() and (dist / "index.html").exists():
        application.mount("/", StaticFiles(directory=str(dist), html=True), name="ui")


_mount_frontend(app)


def run_server(host: str | None = None, port: int | None = None) -> None:
    import uvicorn

    from friday.auth.config import get_auth_config

    auth = get_auth_config()
    bind = host or SERVER_HOST
    port = port or SERVER_PORT
    from friday.server.security import local_ipv4s

    # local/off stay on loopback; lan/remote may bind all interfaces.
    if auth.bind_loopback_only and not is_loopback(bind):
        print(
            f"[Friday] Auth mode={auth.mode}: binding 127.0.0.1 instead of {bind}. "
            "Use FRIDAY_AUTH=lan for phone on Wi‑Fi, or FRIDAY_AUTH=remote + FRIDAY_PUBLIC_HOST.",
            flush=True,
        )
        bind = "127.0.0.1"
    if auth.mode == "lan" and is_loopback(bind):
        bind = "0.0.0.0"
        print("[Friday] Auth mode=lan: binding 0.0.0.0 for phone access", flush=True)
    if not is_loopback(bind) and auth.mode not in ("remote", "lan"):
        print(
            f"[Friday] WARNING: listening on {bind}:{port} without FRIDAY_AUTH=lan|remote.",
            flush=True,
        )
    set_listen_host(bind)

    print(f"[Friday] Local  → http://127.0.0.1:{port}/")
    print(
        f"[Friday] Auth   → mode={auth.mode} rp_id={auth.rp_id} origin={auth.origin}",
        flush=True,
    )
    if auth.mode == "lan":
        for ip in local_ipv4s():
            print(
                f"[Friday] Phone  → http://{ip}:{port}/  (approve device; passkey optional)",
                flush=True,
            )
    elif auth.mode == "remote" and auth.public_host:
        print(
            f"[Friday] Phone  → https://{auth.public_host}/  (passkey required)",
            flush=True,
        )
    else:
        print(
            "[Friday] Phone  → set FRIDAY_AUTH=lan in .env for Wi‑Fi access (docs/PHONE_SETUP.md)",
            flush=True,
        )
    tls_port = SERVER_TLS_PORT
    if not is_loopback(bind) and auth.mode in ("remote", "lan"):
        from friday.server.lan import ensure_inbound

        ensure_inbound(port)
        try:
            from friday.server.tls import ensure_lan_cert

            names = ["127.0.0.1", *local_ipv4s()]
            if auth.public_host:
                names.insert(0, auth.public_host)
            crt, key = ensure_lan_cert(DATA_DIR, names)
            ensure_inbound(tls_port)

            def _https() -> None:
                uvicorn.run(
                    app,
                    host=bind,
                    port=tls_port,
                    reload=False,
                    log_level="warning",
                    timeout_graceful_shutdown=1,
                    lifespan="off",
                    ssl_certfile=str(crt),
                    ssl_keyfile=str(key),
                )

            import threading

            threading.Thread(target=_https, name="FridayHTTPS", daemon=True).start()
            if auth.public_host:
                print(
                    f"[Friday] TLS    → https://{auth.public_host}:{tls_port}/",
                    flush=True,
                )
            for ip in local_ipv4s():
                print(
                    f"[Friday] TLS    → https://{ip}:{tls_port}/  (self-signed; accept warning for mic)",
                    flush=True,
                )
        except Exception as exc:  # noqa: BLE001
            print(f"[Friday] HTTPS unavailable: {exc}", flush=True)
    print("[Friday] Stop   → Ctrl+C", flush=True)
    from friday.shutdown import install_ctrl_c

    install_ctrl_c()
    try:
        uvicorn.run(
            "friday.server.app:app",
            host=bind,
            port=port,
            reload=False,
            log_level="info",
            timeout_graceful_shutdown=1,
        )
    except KeyboardInterrupt:
        from friday.shutdown import request_stop

        request_stop(0)
