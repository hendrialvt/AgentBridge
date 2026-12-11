"""Owner-authorized planning and single-task steps using bounded DEVELOP."""

from dataclasses import asdict
import json

from bridge_adapters import Response
from agentbridge import validate_review
from bridge_autonomous import MAX_CALLS, ManagerSession, eligible_task, prepare_manager_policy
from bridge_plan import required_calls
from bridge_projects import ProjectError, require, safe_path


PLAN_ERRORS = {"invalid_plan", "invalid_path", "unauthorized_scope", "unauthorized_model"}
REVISION_STOPS = {"invocation_limit", "review_cycle_limit", "insufficient_allowance"}


def continuation_offer(state, read):
    calls = state.get("calls", [])
    if (state.get("outcome") not in REVISION_STOPS or state.get("current_task") or state.get("assessment")
            or not state.get("checkpoint") or len(calls) < 3 or any(call["status"] != "completed" for call in calls)):
        return None
    edit, review = calls[-2:]
    task, cycle = review.get("task"), review["cycle"]
    row = state["tasks"].get(task, {})
    if (review["role"] != "reviewer" or edit["role"] != "engineer" or edit.get("task") != task
            or edit["cycle"] != cycle or row.get("reason") not in REVISION_STOPS
            or row.get("status") not in {"revision_required", "blocked"} or row.get("baseline") != state["checkpoint"]):
        return None
    if not any(item["id"] == task and all(state["tasks"][key]["status"] == "completed" for key in item["dependencies"])
               for item in (state.get("plan") or {}).get("tasks", [])):
        return None
    label = f"{task}-{cycle}"
    latest = read(f"review-{label}.json")
    checks = read(f"verification-{label}.json")
    if (not latest or latest.get("verdict") != "REVISION_REQUIRED" or not checks
            or any(row.get("exit_code") != 0 or row.get("error") for row in checks)):
        return None
    try:
        validate_review(json.dumps(latest))
    except ValueError:
        return None
    pending = sum(item["status"] == "pending" for item in state["tasks"].values())
    extra = max(0, required_calls(pending + 1) - state["remaining_invocations"])
    limit = len(calls) + state["remaining_invocations"] + extra
    if limit > MAX_CALLS:
        return None
    return {"task": task, "cycle": cycle + 1, "extra_invocations": extra, "invocation_limit": limit}


def can_repair_plan(state):
    calls = state.get("calls", [])
    return (not state.get("plan") and not state.get("tasks") and bool(state.get("starting_commit"))
            and state.get("remaining_invocations", 0) >= 1 + required_calls(1) and len(calls) == 1
            and calls[0]["purpose"] == "plan" and calls[0]["status"] == "completed"
            and (state.get("error") or {}).get("kind") in PLAN_ERRORS)


def prepare_assisted(project, objective, criteria, raw_policy):
    return prepare_manager_policy(project, objective, criteria, raw_policy, require_disposable=False)


def require_task(state, task_id):
    task = eligible_task(state)
    pending = sum(row["status"] == "pending" for row in state["tasks"].values())
    require(state.get("checkpoint") and not any(call["purpose"] == "assessment" for call in state["calls"])
            and not any(row["status"] == "running" for row in state["tasks"].values())
            and task is not None and task["id"] == task_id,
            "task_unavailable", "Authorize the next eligible task in the recorded plan.")
    require(state["remaining_invocations"] >= required_calls(pending), "invocation_limit",
            "The remaining allowance cannot reserve implementation, review and final assessment.")


class AssistedSession(ManagerSession):
    mode = "assisted"

    def invoke_provider(self, provider, adapter, prompt):
        return adapter.run(prompt)

    def repair_plan(self):
        require(self.engineering.head == self.state["starting_commit"], "target_changed",
                "The original repository changed since the rejected plan.")
        artifact = self.history.path / "01-codex.json"
        safe_path(artifact)
        previous = json.loads(artifact.read_text(encoding="utf-8"))["text"]
        findings = self.state["error"].get("findings", [self.state["error"]["message"]])
        try:
            self.validate_plan_response(Response(text=previous), remaining=self.remaining)
        except ProjectError as exc:
            findings = exc.details.get("findings", [str(exc)])
        return self.plan(repair={"previous_response": previous, "validation_findings": findings})

    def continue_revision(self, approval):
        def read(name):
            path = self.history.path / name
            safe_path(path)
            return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

        require(continuation_offer(self.state, read) == approval, "continuation_unavailable",
                "The recorded review or continuation allowance changed.")
        label = f"{approval['task']}-{approval['cycle'] - 1}"
        task = next(item for item in self.state["plan"]["tasks"] if item["id"] == approval["task"])
        prior = read(f"review-{label}.json")
        evidence = read(f"changes-{label}-after-review.json")
        patch = self.history.path / f"diff-{label}-after-review.patch"
        safe_path(patch)
        require(evidence and patch.is_file(), "continuation_unavailable", "The reviewed diff and inventory are required.")
        expected = {item["path"]: item["kinds"] for item in evidence if item["allowed"]}
        saved_diff = patch.read_bytes().decode("utf-8")

        def check_worktree():
            self.engineering.task_paths = set(task["paths"])
            inventory, diff = self.engineering.capture(f"{approval['task']}-{approval['cycle']}-continuation")
            require(len(expected) == len(evidence) and inventory == expected and diff == saved_diff,
                    "reviewed_worktree_changed", "The worktree differs from the recorded review. No continuation was run.")

        with self.engineering.session(resume=self.state, check_reviewed_worktree=check_worktree):
            self.state.setdefault("continuations", []).append(approval)
            self.history.event("revision_continuation_authorized", **approval)
            self.persist()
            return self.run_tasks(single=True, continuation=approval, prior_review=prior)

    def run(self, *, dry_run=False, task_id=None, repair=False, continuation=None):
        self.config.validate()
        if task_id is None and not repair and not continuation:
            self.history.write("assignment.json", {"assignment": self.objective})
            self.history.write("config.json", {**asdict(self.config), "mode": self.mode,
                                               "invocation_limit": self.policy.max_invocations, "dry_run": dry_run})
            self.persist()
            self.history.event("project_selected", mode=self.mode, project=self.engineering.project.name)
            self.history.event("run_started", mode=self.mode, dry_run=dry_run,
                               invocation_limit=self.policy.max_invocations)
        else:
            journal = self.history.path / "session.json"
            safe_path(journal)
            saved = json.loads(journal.read_text(encoding="utf-8"))
            if repair:
                require(can_repair_plan(saved), "repair_unavailable", "No rejected Manager plan is eligible for repair.")
                require(saved["objective"] == self.objective and saved["criteria"] == self.criteria
                        and saved["policy"] == json.loads(json.dumps(asdict(self.policy))), "repair_policy",
                        "Repair requires the original objective, criteria and session policy.")
            elif not continuation:
                require_task(saved, task_id)
            if continuation:
                require(saved["objective"] == self.objective and saved["criteria"] == self.criteria
                        and saved["policy"] == json.loads(json.dumps(asdict(self.policy))), "resume_policy",
                        "Continuation requires the original objective, criteria and policy.")
            self.state = saved
        try:
            if dry_run:
                with self.engineering.session(dry_run=True):
                    self.state["starting_commit"] = self.engineering.head
                return self.finish("dry_run", remember=False)
            if task_id is None and not continuation:
                if repair:
                    self.history.event("plan_repair_authorized")
                with self.engineering.session(before_checkout=self.repair_plan if repair else self.plan):
                    outcome = "awaiting_task" if eligible_task(self.state) else "blocked"
            elif continuation:
                outcome = self.continue_revision(continuation)
            else:
                self.history.event("task_authorized", task=task_id)
                with self.engineering.session(resume=self.state):
                    outcome = self.run_tasks(single=True)
            return self.finish(outcome)
        except (ProjectError, KeyboardInterrupt) as exc:
            for call in self.state["calls"]:
                if call["status"] == "started":
                    call["status"] = "uncertain"
            for row in self.state["tasks"].values():
                if row["status"] == "running":
                    row.update(status="uncertain", reason="interrupted")
            error = exc.details if isinstance(exc, ProjectError) else {
                "kind": "cancelled", "message": "The owner cancelled the session step."}
            if task_id is None and error["kind"] in PLAN_ERRORS:
                self.history.event("plan_rejected", message=error["message"])
            return self.finish("error", error)
