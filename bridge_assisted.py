"""Owner-authorized planning and single-task steps using bounded DEVELOP."""

from dataclasses import asdict
import json

from bridge_adapters import Response
from bridge_autonomous import ManagerSession, eligible_task, prepare_manager_policy
from bridge_plan import required_calls
from bridge_projects import ProjectError, require, safe_path


PLAN_ERRORS = {"invalid_plan", "invalid_path", "unauthorized_scope", "unauthorized_model"}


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

    def run(self, *, dry_run=False, task_id=None, repair=False):
        self.config.validate()
        if task_id is None and not repair:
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
            else:
                require_task(saved, task_id)
            self.state = saved
        try:
            if dry_run:
                with self.engineering.session(dry_run=True):
                    self.state["starting_commit"] = self.engineering.head
                return self.finish("dry_run", remember=False)
            if task_id is None:
                if repair:
                    self.history.event("plan_repair_authorized")
                with self.engineering.session(before_checkout=self.repair_plan if repair else self.plan):
                    outcome = "awaiting_task" if eligible_task(self.state) else "blocked"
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
