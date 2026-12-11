"""Single-origin FastAPI application served on Windows loopback."""

import asyncio
from argparse import Namespace
from contextlib import asynccontextmanager
import hmac
import json
from os.path import expandvars
from pathlib import Path
import secrets
from subprocess import SubprocessError
from time import monotonic
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentbridge import History, REVIEW_PROFILES, ROOT, resolve_config
from bridge_assisted import can_repair_plan, continuation_offer
from bridge_backend import DEFAULT_BACKEND
from bridge_collaborate import collaboration_offer
from bridge_discussion import RESUMABLE
from bridge_lock import Lease
from bridge_models import discover_models
from bridge_projects import ProjectError, safe_path
from control_center.conversations import Conversations, discussion_context, route_message
from control_center.execution import ACTIVE, BusyError, ExecutionManager, execution_readiness, require_autonomous_isolation
from control_center.storage import Projects, RunHistory, read_json, write_json
from isolation_auth import authenticate


PORT = 8765
SESSION_SECONDS = 8 * 3600
SESSION_COOKIE = "agentbridge_session"


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=256)


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignment: str = Field(min_length=1, max_length=12000)
    mode: Literal["discuss", "develop", "audit", "autonomous", "assisted", "collaborate"]
    project: str | None = Field(default=None, max_length=64)
    antigravity_model: str | None = Field(default=None, max_length=120)
    codex_model: str | None = Field(default=None, max_length=120)
    codex_reasoning_effort: Literal["minimal", "low", "medium", "high", "xhigh"] | None = None
    max_review_cycles: Literal[1, 2] | None = None
    review_profile: Literal["PRACTICAL", "STANDARD", "STRICT"] = "STANDARD"
    base_ref: str | None = Field(default=None, max_length=200)
    dry_run: StrictBool = False
    authorized: StrictBool = False
    criteria: list[str] | None = Field(default=None, max_length=16)
    policy: dict | None = None
    execution_backend: Literal["appcontainer", "native-cli"] | None = None
    invocation_ceiling: int | None = Field(default=None, strict=True, ge=1, le=1000000)
    discuss_first: StrictBool = False


class Authorization(BaseModel):
    model_config = ConfigDict(extra="forbid")
    authorized: StrictBool


class TaskAuthorization(Authorization):
    task: str = Field(min_length=1, max_length=24)


class ContinuationAuthorization(TaskAuthorization):
    cycle: int = Field(strict=True, ge=2, le=26)
    extra_invocations: int = Field(strict=True, ge=0, le=26)
    invocation_limit: int = Field(strict=True, ge=4, le=26)


class CollaborationAuthorization(Authorization):
    turn: Literal["implement", "review", "diagnose", "discuss_codex", "discuss_antigravity", "stop"]
    ordinal: int = Field(strict=True, ge=1)
    instruction: str | None = Field(default=None, max_length=2000)
    invocation_ceiling: int | None = Field(default=None, strict=True, ge=1, le=1000000)


class NewConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=100)
    project: str | None = Field(default=None, max_length=64)


class ConversationEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=100)
    archived: StrictBool | None = None


class ProjectArchive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archived: StrictBool


class ConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class DiscussionRequest(ConversationRequest):
    message: str = Field(min_length=1, max_length=6000)
    recipient: Literal["codex", "antigravity", "team"]
    team_goal: Literal["consensus", "deliverable"] | None = None
    invocation_ceiling: int | None = Field(default=None, strict=True, ge=1, le=1000000)


class TeamAuthorization(Authorization):
    action: Literal["continue", "pause", "stop"]
    revision: int = Field(strict=True, ge=0)
    instruction: str | None = Field(default=None, max_length=2000)
    goal: Literal["consensus", "deliverable"] | None = None
    invocation_ceiling: int | None = Field(default=None, strict=True, ge=1, le=1000000)


class ConversationExecution(ConversationRequest):
    submission: Submission


def access_key(root):
    path = root / ".agentbridge-web" / "access-key"
    safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="ascii") as stream:
            stream.write(secrets.token_urlsafe(32) + "\n")
    except FileExistsError:
        pass
    return path.read_text(encoding="ascii").strip()


def create_app(root=ROOT, *, manager=None, frontend=None):
    projects = Projects(root)
    conversations = Conversations(root)
    history = RunHistory(root)
    manager = ExecutionManager(root) if manager is None else manager
    frontend = ROOT / "web" / "dist" if frontend is None else frontend
    sessions = {}
    key = None

    @asynccontextmanager
    async def lifespan(app):
        nonlocal key
        safe_path(projects.private)
        with Lease(projects.private / "server.lock") as acquired:
            if not acquired:
                raise RuntimeError("An AgentBridge control center is already running.")
            key = access_key(root)
            # Reconcile the last job without relaunching a worker.
            manager.active()
            yield
            sessions.clear()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        headers = request.headers
        host = headers.get("host")
        origin = headers.get("origin")
        if len(headers.getlist("host")) != 1 or host not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return JSONResponse({"detail": "Invalid local Host header."}, status_code=400)
        if len(headers.getlist("origin")) > 1 or (origin is not None and origin != f"http://{host}"):
            return JSONResponse({"detail": "Cross-origin requests are disabled."}, status_code=403)
        if request.method not in ("GET", "HEAD"):
            if origin is None or headers.get("x-agentbridge") != "local-ui":
                return JSONResponse({"detail": "Missing same-origin request proof."}, status_code=403)
            length = headers.get("content-length", "")
            if not length.isdigit() or int(length) > 128_000:
                return JSONResponse({"detail": "Invalid request size."}, status_code=413)
        if request.url.path.startswith("/api/") and request.url.path != "/api/login":
            if sessions.get(request.cookies.get(SESSION_COOKIE), 0) <= monotonic():
                return JSONResponse({"detail": "Sign in to AgentBridge."}, status_code=401)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse({"detail": "Invalid request fields."}, status_code=422)

    @app.exception_handler(ValueError)
    @app.exception_handler(TypeError)
    @app.exception_handler(OSError)
    async def invalid_configuration(request, exc):
        message = str(exc) if isinstance(exc, ProjectError) else "Invalid local configuration or unavailable files."
        # These services raise fixed validation messages. Avoid reflecting OS errors,
        # parse exceptions or any submitted field values.
        if type(exc) is ValueError:
            message = str(exc)
        return JSONResponse({"detail": History.redact(message)}, status_code=400)

    @app.exception_handler(BusyError)
    async def busy(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"detail": "Run or artifact not found."}, status_code=404)

    @app.post("/api/login")
    async def login(body: Login, request: Request, response: Response):
        if key is None or not hmac.compare_digest(body.key.encode(), key.encode()):
            raise HTTPException(401, "Invalid local access key.")
        now = monotonic()
        for item in [item for item, deadline in sessions.items() if deadline <= now]:
            del sessions[item]
        sessions.pop(request.cookies.get(SESSION_COOKIE), None)
        token = secrets.token_urlsafe(32)
        sessions[token] = now + SESSION_SECONDS
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="strict")
        return {"authenticated": True}

    @app.get("/api/session")
    def session():
        return {"authenticated": True}

    def recent_with_states():
        runs = {run["id"]: run for run in history.recent()}
        for run_id, state in manager.states().items():
            if state is None:
                continue
            summary = runs.setdefault(run_id, {
                "id": run_id, "mode": state["mode"], "project": state["project"],
                "started": state["submitted"], "result": {}, "config": {},
            })
            summary["state"] = state
        return [runs[run_id] for run_id in sorted(runs, reverse=True)]

    @app.post("/api/logout")
    async def logout(request: Request, response: Response):
        sessions.pop(request.cookies.get(SESSION_COOKIE), None)
        response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="strict")
        return {"authenticated": False}

    @app.get("/api/overview")
    def overview():
        settings = projects.settings()
        config = settings["engine"]
        active = manager.active()
        return {
            "agents": {agent: Path(expandvars(config[f"{agent}_executable"])).is_file()
                       for agent in ("antigravity", "codex")},
            "active": active, "cli_active": not active and manager.engine_busy(), "recent": recent_with_states()[:8],
            "usage": history.usage()["provider"],
        }

    @app.get("/api/settings")
    def get_settings():
        return History.redact(projects.settings())

    @app.put("/api/settings")
    def put_settings(body: dict):
        return History.redact(projects.set_settings(body))

    @app.get("/api/projects")
    def list_projects():
        return History.redact(projects.list())

    @app.put("/api/projects/{name}")
    def put_project(name: str, body: dict):
        return History.redact(projects.save(name, body))

    @app.get("/api/projects/{name}/memory")
    def project_memory(name: str):
        return History.redact(projects.memory(name).view())

    @app.put("/api/projects/{name}/memory")
    def update_memory(name: str, body: dict):
        memory = projects.memory(name)
        memory.set_owner(body)
        return History.redact(memory.view())

    @app.get("/api/models")
    def models():
        return read_json(projects.private / "models.json", {})

    @app.post("/api/models/refresh")
    def refresh_models():
        config = resolve_config(projects.settings()["engine"], Namespace())
        catalog = History.redact(discover_models(config, root))
        write_json(projects.private / "models.json", catalog)
        return catalog

    @app.get("/api/autonomous")
    def autonomy_status(backend: Literal["appcontainer", "native-cli"] = DEFAULT_BACKEND):
        return execution_readiness(backend)

    @app.post("/api/autonomous/check-auth")
    def check_autonomy_authentication():
        checks = {}
        if not manager.engine_busy() and not manager.active():
            for provider in ("codex", "antigravity"):
                try:
                    result = authenticate(provider, "status", announce=False)
                except (OSError, RuntimeError, SubprocessError, AttributeError):
                    checks[provider] = "Check unavailable"
                else:
                    checks[provider] = "Verified" if result == 0 else "Sign-in not verified"
        return execution_readiness(authentication=checks)

    @app.get("/api/profiles")
    def profiles():
        return REVIEW_PROFILES

    def prepare_submission(body, *, advisory=None):
        if not body.assignment.strip():
            raise HTTPException(400, "Enter an assignment.")
        if body.base_ref is not None and (body.mode != "audit" or not body.base_ref.strip()):
            raise HTTPException(400, "A diff base is only available in AUDIT.")
        if not body.dry_run and not body.authorized:
            raise HTTPException(403, "Explicit owner authorization is required.")
        if body.execution_backend is not None and body.mode != "autonomous":
            raise HTTPException(400, "Execution backend selection applies to AUTONOMOUS.")
        if body.mode != "collaborate" and (body.invocation_ceiling is not None or body.discuss_first):
            raise HTTPException(400, "Collaboration options apply to COLLABORATE.")
        if body.mode == "autonomous" and not body.dry_run:
            require_autonomous_isolation(body.execution_backend or DEFAULT_BACKEND)
        if body.project in conversations.archived_projects():
            raise ValueError("Restore the project before starting another execution.")
        return projects.prepare(body.model_dump(), advisory=advisory)

    @app.post("/api/runs", status_code=202)
    def submit(body: Submission):
        return manager.start(prepare_submission(body))

    @app.get("/api/conversations")
    def list_conversations():
        return conversations.list()

    @app.post("/api/conversations", status_code=201)
    def new_conversation(body: NewConversation):
        if body.project is not None and (body.project not in projects.list()
                                         or body.project in conversations.archived_projects()):
            raise ValueError("Select an active project or General.")
        return conversations.create(body.project, body.title)

    @app.get("/api/conversations/{conversation_id}")
    def get_conversation(conversation_id: str):
        return conversations.get(conversation_id)

    @app.patch("/api/conversations/{conversation_id}")
    def update_conversation(conversation_id: str, body: ConversationEdit):
        return conversations.update(conversation_id, body.title, body.archived)

    @app.get("/api/archived-projects")
    def archived_projects():
        return conversations.archived_projects()

    @app.put("/api/archived-projects/{project}")
    def set_project_archive(project: str, body: ProjectArchive):
        if project not in projects.list():
            raise KeyError(project)
        return conversations.archive_project(project, body.archived)

    @app.post("/api/conversations/{conversation_id}/messages", status_code=202)
    def send_message(conversation_id: str, body: DiscussionRequest):
        message, recipient = route_message(body.message, body.recipient)
        entry = {"kind": "discussion", "text": message, "recipient": recipient}
        options = {"goal": body.team_goal, "invocation_ceiling": body.invocation_ceiling}
        if recipient != "team" and any(value is not None for value in options.values()):
            raise ValueError("Team settings apply to Team discussions only.")

        def launch(thread, link):
            project = thread["project"]
            registered = projects.list().get(project, {})
            if project is not None and not registered:
                raise ValueError("The conversation project is no longer registered.")
            advisory = {"recipient": recipient, "project": project, "context": discussion_context(thread, history),
                        "project_context": History.redact({"project": project, "instructions": registered.get("instructions", "")[:2000]})}
            if recipient == "team":
                advisory["team"] = options
            payload = prepare_submission(Submission(assignment=message, mode="discuss", authorized=True), advisory=advisory)
            manager.start(payload, link=link)

        return conversations.start(conversation_id, body.request_id, entry | options, entry, launch)

    @app.post("/api/conversations/{conversation_id}/runs", status_code=202)
    def start_conversation_run(conversation_id: str, body: ConversationExecution):
        submission = body.submission

        def launch(thread, link):
            if submission.project != thread["project"]:
                raise ValueError("The execution must use the conversation's selected project.")
            manager.start(prepare_submission(submission), link=link)

        entry = {"kind": "execution", "text": submission.assignment, "mode": submission.mode}
        return conversations.start(conversation_id, body.request_id, submission.model_dump(), entry, launch)

    @app.get("/api/runs")
    def list_runs():
        return recent_with_states()

    @app.get("/api/runs/{run_id}")
    def run_details(run_id: str):
        state = manager.state(run_id)
        try:
            details = history.details(run_id)
        except KeyError:
            if state is None:
                raise
            details = {"id": run_id, "mode": state["mode"], "project": state["project"],
                       "artifacts": [], "events": [], "conversation": [], "result": {}, "config": {}}
        repairable = bool(state and state["mode"] == "assisted" and not state["dry_run"]
                          and state["status"] not in ACTIVE and can_repair_plan(details.get("session") or {}))
        continuation = None
        if state and state["mode"] == "assisted" and not state["dry_run"] and state["status"] not in ACTIVE and details.get("session"):
            folder = history.locate(run_id)
            continuation = continuation_offer(details["session"], lambda name: history.optional(folder, name, None))
        collaboration = (collaboration_offer(details.get("session") or {}) if state and state["mode"] == "collaborate"
                         and not state["dry_run"] and state["status"] not in ACTIVE else None)
        team = details.get("team")
        can_team_step = bool(team and state and state.get("team") and state["status"] == "finished"
                             and not team["in_flight"] and team["outcome"] in RESUMABLE)
        return details | {"state": state, "can_repair_plan": repairable, "continuation": continuation,
                          "can_team_step": can_team_step,
                          "collaboration_offer": collaboration}

    @app.get("/api/runs/{run_id}/artifacts/{name}")
    def run_artifact(run_id: str, name: str):
        return history.artifact(history.locate(run_id), name)

    @app.post("/api/runs/{run_id}/cancel", status_code=202)
    def cancel(run_id: str):
        return manager.cancel(run_id)

    @app.post("/api/runs/{run_id}/resume", status_code=202)
    def resume(run_id: str, body: Authorization):
        if not body.authorized:
            raise HTTPException(403, "Explicit owner authorization is required to resume.")
        return manager.resume(run_id)

    @app.post("/api/runs/{run_id}/tasks/authorize", status_code=202)
    def authorize_task(run_id: str, body: TaskAuthorization):
        if not body.authorized:
            raise HTTPException(403, "Explicit owner authorization is required for this task.")
        return manager.authorize_task(run_id, body.task)

    @app.post("/api/runs/{run_id}/plan/repair", status_code=202)
    def authorize_plan_repair(run_id: str, body: Authorization):
        if not body.authorized:
            raise HTTPException(403, "Explicit owner authorization is required for one Manager repair call.")
        return manager.authorize_plan_repair(run_id)

    @app.post("/api/runs/{run_id}/tasks/continue", status_code=202)
    def authorize_revision(run_id: str, body: ContinuationAuthorization):
        if not body.authorized:
            raise HTTPException(403, "Explicit owner authorization is required to continue a revision.")
        return manager.authorize_assisted_step(run_id, continuation=body.model_dump(exclude={"authorized"}))

    @app.post("/api/runs/{run_id}/collaboration/authorize", status_code=202)
    def authorize_collaboration(run_id: str, body: CollaborationAuthorization):
        if not body.authorized:
            raise HTTPException(403, "Explicit owner authorization is required for this collaboration step.")
        return manager.authorize_collaboration_step(run_id, body.model_dump(exclude={"authorized"}))

    @app.post("/api/runs/{run_id}/team/authorize", status_code=202)
    def authorize_team(run_id: str, body: TeamAuthorization):
        if body.action == "continue" and not body.authorized:
            raise HTTPException(403, "Explicit owner authorization is required for one more Team call.")
        if body.goal is not None and not body.instruction:
            raise ValueError("Explain the change in goal before continuing.")
        if body.action != "continue" and any(value is not None for value in (body.instruction, body.goal, body.invocation_ceiling)):
            raise ValueError("Set owner direction or allowance when authorizing a turn.")
        return manager.authorize_team_step(run_id, body.model_dump(exclude={"authorized"}))

    @app.get("/api/runs/{run_id}/events")
    async def stream_events(run_id: str, request: Request):
        run_details(run_id)
        cursor = request.headers.get("last-event-id", "0")
        if not cursor.isdecimal() or len(cursor) > 12:
            raise HTTPException(400, "Invalid event cursor.")

        async def stream():
            delivered = int(cursor)
            heartbeat = monotonic()
            while not await request.is_disconnected():
                if sessions.get(request.cookies.get(SESSION_COOKIE), 0) <= monotonic():
                    return
                details = run_details(run_id)
                events = details["events"]
                for index, event in enumerate(events[delivered:], delivered + 1):
                    yield f"id: {index}\nevent: record\ndata: {json.dumps(event)}\n\n"
                    delivered = index
                state = details.get("state")
                if (state and state["status"] not in ACTIVE) or (state is None and details["result"]):
                    yield f"event: done\ndata: {json.dumps(state or {'status': 'finished'})}\n\n"
                    return
                if monotonic() - heartbeat >= 10:
                    yield ": keep-alive\n\n"
                    heartbeat = monotonic()
                await asyncio.sleep(0.4)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"X-Accel-Buffering": "no"})

    @app.get("/api/usage")
    def usage():
        return history.usage()

    if (frontend / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        if not (frontend / "index.html").is_file():
            return Response("Build the frontend with setup-web.ps1.", media_type="text/plain", status_code=503)
        return FileResponse(frontend / "index.html")

    return app


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create_app(), host="127.0.0.1", port=PORT, proxy_headers=False, access_log=False)
