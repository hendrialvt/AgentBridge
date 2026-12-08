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
from bridge_lock import Lease
from bridge_projects import EngineeringRun, Git, Project, ProjectError, find_git, safe_path
from control_center.storage import Projects, RUN_ID, RunHistory, read_json, write_json


ACTIVE = {"queued", "running", "cancelling"}


class BusyError(ValueError):
    pass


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
        try:
            run = history.locate(state["id"])
            result = history.optional(run, "result.json", {})
        except KeyError:
            result = {}
        if result.get("outcome") in {"approved", "blocked", "dry_run", "invocation_limit", "audit_findings", "error"}:
            error = result.get("error") or {}
            state.update(status="cancelled" if error.get("kind") == "cancelled" else "finished",
                         outcome=result["outcome"], ended=utc_now())
        else:
            state.update(status="interrupted", ended=utc_now(),
                         message="The worker stopped before recording a final outcome.")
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

    def start(self, payload):
        if not payload["dry_run"] and payload.get("authorized") is not True:
            raise ValueError("Explicit owner authorization is required.")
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
                "project": payload.get("project"), "dry_run": payload["dry_run"],
            }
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
                history = History(history_root, run_id)
                engineering = None
                if payload.get("project_config") is not None:
                    project = Projects(root).validate(payload["project"], payload["project_config"],
                                                      payload["mode"], probe=False,
                                                      engine=payload["settings"]["engine"])
                    engineering = EngineeringRun(project, payload["mode"], Git(find_git()), history,
                                                 worktree_root, payload.get("base_ref"))
                result = workflow(payload["assignment"], config, history, dry_run=payload["dry_run"],
                                  engineering=engineering, review_profile=payload["review_profile"])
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
