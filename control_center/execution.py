"""Durable desktop worker jobs and cancellation for the original engine."""

from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
from threading import RLock
from uuid import uuid4

from agentbridge import Config, History, ROOT, utc_now, workflow
from bridge_adapters import CANCEL_REQUESTED, child_env
from bridge_assisted import AssistedSession, can_repair_plan, continuation_offer, prepare_assisted, require_task
from bridge_autonomous import AutonomousSession, prepare_autonomous
from bridge_backend import DEFAULT_BACKEND, execution_binding, select_backend, validate_execution
from bridge_collaborate import CollaborationSession, prepare_collaboration, require_collaboration_step
from bridge_discussion import RESUMABLE, require_team_step
from bridge_isolation import isolation_readiness
from bridge_lock import Lease
from bridge_projects import EngineeringRun, Git, Project, ProjectError, find_git, safe_path
from control_center.storage import Projects, RUN_ID, RunHistory, read_json, write_json


ACTIVE = {"queued", "running", "cancelling"}


class BusyError(ValueError):
    pass


def execution_readiness(name=DEFAULT_BACKEND, authentication=None):
    binding = execution_binding(name)
    if name == DEFAULT_BACKEND:
        status = isolation_readiness(authentication) if authentication is not None else isolation_readiness()
    else:
        from bridge_native import native_readiness

        status = native_readiness()
    return status | {"execution": binding}


def require_autonomous_isolation(name=DEFAULT_BACKEND):
    status = execution_readiness(name)
    if not status["available"]:
        raise ProjectError("isolation_unavailable", status["message"])


def job_path(root, run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise KeyError("Unknown run.")
    path = root / ".agentbridge-web" / "jobs" / run_id
    safe_path(path)
    return path


def launch_worker(root, run_id):
    windows_flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    return subprocess.Popen(
        [sys.executable, "-m", "control_center.execution", str(root), run_id],
        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env=child_env(), shell=False, creationflags=windows_flags, start_new_session=os.name != "nt",
    )


class ExecutionManager:
    def __init__(self, root, launch=launch_worker):
        self.root = root
        self.private = root / ".agentbridge-web"
        self.lock = RLock()
        self.launch = launch
        self.pending = {}

    def recover_state(self, state):
        history = RunHistory(self.root)
        run = None
        try:
            run = history.locate(state["id"])
            result = history.optional(run, "result.json", {})
        except KeyError:
            result = {}
        timely = not state.get("resumed_at") or result.get("finished_at", "") >= state["resumed_at"]
        outcomes = {
                "approved", "blocked", "dry_run", "invocation_limit", "audit_findings", "error", "objective_completed",
                "discussion_completed"}
        if state.get("team"):
            outcomes |= RESUMABLE | {"discussion_concluded", "discussion_blocked", "discussion_stopped"}
            journal = history.optional(run, "team.json", {}) if run is not None else {}
            revision = result.get("team_revision")
            authorized_revision = state.get("team_step", {}).get("revision", -1)
            timely = (timely and isinstance(revision, int) and revision == journal.get("revision")
                      and revision > authorized_revision and not journal.get("in_flight"))
        if state["mode"] not in {"assisted", "collaborate"} and timely and result.get("outcome") in outcomes:
            error = result.get("error") or {}
            state.update(status="cancelled" if error.get("kind") == "cancelled" else "finished",
                         outcome=result["outcome"], ended=utc_now())
        else:
            state.update(status="interrupted", ended=utc_now(),
                         message="The worker stopped before recording a final outcome.")
            if state.get("team") and run is not None:
                journal = history.optional(run, "team.json", {})
                if journal.get("in_flight"):
                    for call in journal["calls"]:
                        if call["status"] == "started":
                            call["status"] = "uncertain"
                    write_json(run / "team.json", journal)
                    History(run.parent, run.name, reuse=True).event("worker_interrupted")
            if state["mode"] == "collaborate" and run is not None:
                journal = history.optional(run, "session.json", {})
                if journal.get("collaboration", {}).get("in_flight"):
                    for call in journal.get("calls", []):
                        if call["status"] == "started":
                            call["status"] = "uncertain"
                    write_json(run / "session.json", journal)
                    History(run.parent, run.name, reuse=True).event("worker_interrupted")
            if state["mode"] in ("autonomous", "assisted") and run is not None:
                journal = history.optional(run, "session.json", {})
                uncertain = set()
                for call in journal.get("calls", []):
                    if call["status"] == "started":
                        call["status"] = "uncertain"
                        uncertain.add(call["task"])
                if uncertain:
                    for task in uncertain - {None}:
                        journal["tasks"][task].update(status="uncertain", reason="worker_interrupted")
                    journal["current_task"] = None
                    write_json(run / "session.json", journal)
                    History(run.parent, run.name, reuse=True).event("worker_interrupted")
                if state["mode"] == "assisted" and any(row["status"] == "running" for row in journal.get("tasks", {}).values()):
                    for row in journal["tasks"].values():
                        if row["status"] == "running":
                            row.update(status="uncertain", reason="worker_interrupted")
                    journal["current_task"] = None
                    write_json(run / "session.json", journal)
        return state

    def state(self, run_id):
        folder = job_path(self.root, run_id)
        with self.lock:
            state_path = folder / "state.json"
            state = read_json(state_path)
            if state is None:
                return None
            process = self.pending.get(run_id)
            if state["status"] not in ACTIVE:
                self.pending.pop(run_id, None)
            elif not (process is not None and process.poll() is None):
                # Probe the worker's lease before changing its state. A worker delayed
                # by startup reads this same state while holding the lease.
                with Lease(folder / "worker.lock") as abandoned:
                    if abandoned:
                        state = read_json(state_path)
                        if state["status"] in ACTIVE:
                            write_json(state_path, self.recover_state(state))
            if state["status"] in ACTIVE and (folder / "cancel.request").is_file():
                return state | {"status": "cancelling"}
            return state

    def active(self):
        pointer = read_json(self.private / "active.json", {})
        state = self.state(pointer["id"]) if pointer.get("id") else None
        return state if state and state["status"] in ACTIVE else None

    def states(self):
        folder = self.private / "jobs"
        safe_path(folder)
        return {path.name: self.state(path.name) for path in folder.iterdir()
                if RUN_ID.fullmatch(path.name)} if folder.is_dir() else {}

    def engine_busy(self):
        with Lease(self.private / "engine.lock") as available:
            return not available

    def start(self, payload, *, link=None):
        if not payload["dry_run"] and payload.get("authorized") is not True:
            raise ValueError("Explicit owner authorization is required.")
        if payload["mode"] == "autonomous":
            backend = payload.get("execution_backend")
            backend = DEFAULT_BACKEND if backend is None else backend
            payload = payload | {"execution": execution_binding(backend)}
            if not payload["dry_run"]:
                require_autonomous_isolation(backend)
        with self.lock:
            if self.active():
                raise BusyError("An AgentBridge run is already active.")
            if self.engine_busy():
                raise BusyError("An AgentBridge CLI run is already active.")
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            run_id = f"{stamp}-{uuid4().hex}"
            folder = job_path(self.root, run_id)
            state = {
                "id": run_id, "status": "queued", "submitted": utc_now(), "mode": payload["mode"],
                "project": payload.get("project") or payload.get("studio_discussion", {}).get("project"),
                "dry_run": payload["dry_run"],
            }
            if "execution" in payload:
                state["execution"] = payload["execution"]
            if payload.get("studio_discussion", {}).get("team") is not None:
                state["team"] = True
            if link is not None:
                link(state)
            write_json(folder / "request.json", payload)
            write_json(folder / "state.json", state)
            write_json(self.private / "active.json", {"id": run_id})
            try:
                self.pending[run_id] = self.launch(self.root, run_id)
            except OSError:
                state.update(status="error", ended=utc_now(), message="The local worker could not be started.")
                write_json(folder / "state.json", state)
                raise
            return state

    def cancel(self, run_id):
        with self.lock:
            state = self.state(run_id)
            if not state or state["status"] not in ACTIVE:
                raise BusyError("This run is no longer active.")
            marker = job_path(self.root, run_id) / "cancel.request"
            safe_path(marker)
            marker.touch()
            return state | {"status": "cancelling"}

    def authorize_task(self, run_id, task_id):
        return self.authorize_assisted_step(run_id, task_id=task_id)

    def authorize_plan_repair(self, run_id):
        return self.authorize_assisted_step(run_id)

    def authorize_assisted_step(self, run_id, *, task_id=None, continuation=None):
        return self.authorize_step(run_id, "assisted", task_id=task_id, continuation=continuation)

    def authorize_collaboration_step(self, run_id, approval):
        return self.authorize_step(run_id, "collaborate", collaboration=approval)

    def authorize_team_step(self, run_id, step):
        return self.authorize_step(run_id, "discuss", team=step)

    def authorize_step(self, run_id, mode, *, task_id=None, continuation=None, collaboration=None, team=None):
        with self.lock:
            if self.active() or self.engine_busy():
                raise BusyError("An AgentBridge run is already active.")
            state = self.state(run_id)
            if not state or state["mode"] != mode or state["dry_run"] or state["status"] in ACTIVE:
                raise BusyError("This session cannot accept another turn authorization.")
            if team is not None and (not state.get("team") or state["status"] != "finished"):
                raise BusyError("Only a recorded Team discussion can accept another turn.")
            folder = job_path(self.root, run_id)
            with Lease(folder / "worker.lock") as available:
                if not available:
                    raise BusyError("The previous session step is still closing.")
                logged = RunHistory(self.root)
                run = logged.locate(run_id)
                journal = logged.artifact(run, "team.json" if team is not None else "session.json")
                approval = None
                if team is not None:
                    require_team_step(journal, team)
                elif collaboration is not None:
                    require_collaboration_step(journal, collaboration)
                elif continuation is not None:
                    approval = continuation_offer(journal, lambda name: logged.optional(run, name, None))
                    if not approval or any(approval.get(key) != value for key, value in continuation.items()):
                        raise BusyError("The reviewed task or the proposed continuation limits changed.")
                elif task_id is None:
                    if not can_repair_plan(journal):
                        raise BusyError("No rejected Manager plan is eligible for repair.")
                else:
                    require_task(journal, task_id)
                marker = folder / "cancel.request"
                safe_path(marker)
                marker.unlink(missing_ok=True)
                queued = {key: value for key, value in state.items() if key not in ("ended", "outcome", "message")}
                queued.update(status="queued", assisted_task=task_id,
                              assisted_repair=mode == "assisted" and task_id is None and approval is None,
                              assisted_continuation=approval, collaboration_step=collaboration, resumed_at=utc_now())
                if team is not None:
                    queued["team_step"] = team
                write_json(folder / "state.json", queued)
                write_json(self.private / "active.json", {"id": run_id})
            try:
                self.pending[run_id] = self.launch(self.root, run_id)
            except OSError:
                write_json(folder / "state.json", state)
                raise
            return queued

    def resume(self, run_id):
        with self.lock:
            if self.active() or self.engine_busy():
                raise BusyError("An AgentBridge run is already active.")
            state = self.state(run_id)
            if not state or state["mode"] != "autonomous" or state["status"] not in ("cancelled", "interrupted"):
                raise BusyError("Only an interrupted or cancelled autonomous session can resume.")
            folder = job_path(self.root, run_id)
            request = read_json(folder / "request.json")
            if not request or request["dry_run"] or request["authorized"] is not True:
                raise BusyError("This session has no authorized work to resume.")
            if request.get("execution") != state.get("execution"):
                raise ValueError("The original autonomous execution policy does not match the job record.")
            require_autonomous_isolation(validate_execution(state.get("execution")))
            logged = RunHistory(self.root)
            journal = logged.artifact(logged.locate(run_id), "session.json")
            if journal.get("execution") != state["execution"]:
                raise ValueError("The session used a different execution backend or policy.")
            if not journal["plan"] or not journal["checkpoint"] or any(
                call["purpose"] == "assessment" for call in journal["calls"]
            ):
                raise BusyError("This session has no safe checkpoint or the final assessment was already attempted.")
            marker = folder / "cancel.request"
            safe_path(marker)
            marker.unlink(missing_ok=True)
            queued = {key: value for key, value in state.items() if key not in ("ended", "outcome", "message")}
            queued.update(status="queued", resume_requested=True, resumed_at=utc_now())
            write_json(folder / "state.json", queued)
            write_json(self.private / "active.json", {"id": run_id})
            try:
                self.pending[run_id] = self.launch(self.root, run_id)
            except OSError:
                write_json(folder / "state.json", state)
                raise
            return queued


def run_worker(root, run_id):
    folder = job_path(root, run_id)
    state_path = folder / "state.json"
    marker = folder / "cancel.request"
    with Lease(folder / "worker.lock") as acquired:
        state = read_json(state_path)
        if not acquired or not state or state["status"] != "queued":
            return
        state["status"] = "running"
        write_json(state_path, state)
        token = CANCEL_REQUESTED.set(marker.is_file)
        try:
            payload = read_json(folder / "request.json")
            if payload["mode"] != state["mode"] or payload["dry_run"] != state["dry_run"]:
                raise ValueError("The saved request mode does not match the job record.")
            if marker.is_file():
                state.update(status="cancelled", message="The owner cancelled the run.")
                return
            with Lease(root / ".agentbridge-web" / "engine.lock") as available:
                if not available:
                    raise BusyError("An AgentBridge CLI run is already active.")
                if not payload["dry_run"] and payload.get("authorized") is not True:
                    raise ValueError("Explicit owner authorization is required.")
                history_root, worktree_root = Projects(root).locations(payload["settings"])
                config = Config(**payload["config"])
                config.validate()
                task_id = state.get("assisted_task") if payload["mode"] == "assisted" else None
                repair = payload["mode"] == "assisted" and state.get("assisted_repair") is True
                continuation = state.get("assisted_continuation") if payload["mode"] == "assisted" else None
                collaboration = state.get("collaboration_step") if payload["mode"] == "collaborate" else None
                team_step = state.get("team_step") if state.get("team") else None
                resume = state.get("resume_requested", False) or task_id is not None or repair or bool(continuation or collaboration or team_step)
                history = History(history_root, run_id, reuse=resume)
                engineering = None
                if payload.get("project_config") is not None:
                    mode = "develop" if payload["mode"] in {"assisted", "collaborate"} else payload["mode"]
                    project = Projects(root).validate(payload["project"], payload["project_config"],
                                                      mode, probe=False,
                                                      engine=payload["settings"]["engine"])
                    engineering = EngineeringRun(project, mode, Git(find_git()), history,
                                                 worktree_root, payload.get("base_ref"))
                if payload["mode"] == "autonomous":
                    if payload.get("execution") != state.get("execution"):
                        raise ValueError("The original autonomous execution policy does not match the job record.")
                    runtime = select_backend(validate_execution(state.get("execution")))
                    policy = prepare_autonomous(root, engineering.project, payload["assignment"], payload["criteria"],
                                                payload["policy"])
                    session = AutonomousSession(root, engineering, config, payload["assignment"], payload["criteria"],
                                                policy, runtime=runtime)
                    result = session.run(dry_run=payload["dry_run"], resume=resume)
                elif payload["mode"] == "assisted":
                    policy = prepare_assisted(engineering.project, payload["assignment"], payload["criteria"], payload["policy"])
                    session = AssistedSession(root, engineering, config, payload["assignment"], payload["criteria"], policy)
                    result = session.run(dry_run=payload["dry_run"], task_id=task_id, repair=repair,
                                         continuation=continuation)
                elif payload["mode"] == "collaborate":
                    prepare_collaboration(engineering.project, payload["assignment"], payload["criteria"])
                    session = CollaborationSession(root, engineering, config, payload["assignment"], payload["criteria"],
                                                   ceiling=payload.get("invocation_ceiling"),
                                                   discuss_first=payload.get("discuss_first", False),
                                                   review_profile=payload["review_profile"])
                    result = session.run(dry_run=payload["dry_run"], approval=collaboration)
                else:
                    advisory = payload.get("studio_discussion")
                    if advisory is not None and (payload["mode"] != "discuss" or engineering is not None):
                        raise ValueError("Invalid Studio discussion request.")
                    result = workflow(payload["assignment"], config, history, dry_run=payload["dry_run"],
                                      engineering=engineering, review_profile=payload["review_profile"], advisory=advisory,
                                      discussion_step=team_step)
                error = result.get("error") or {}
                state.update(status="cancelled" if error.get("kind") == "cancelled" else "finished",
                             outcome=result["outcome"])
        except KeyboardInterrupt:
            state.update(status="cancelled", message="The owner cancelled the run.")
        except (BusyError, ProjectError) as exc:
            state.update(status="error", message=str(exc))
        except (OSError, TypeError, ValueError, KeyError):
            state.update(status="error", message="The worker could not load its configuration or run files.")
        finally:
            CANCEL_REQUESTED.reset(token)
            state["ended"] = utc_now()
            write_json(state_path, state)


if __name__ == "__main__":
    run_worker(Path(sys.argv[1]), sys.argv[2])
