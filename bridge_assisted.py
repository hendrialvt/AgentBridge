"""Owner-authorized planning and single-task steps using bounded DEVELOP."""

from dataclasses import asdict
import json

from bridge_autonomous import ManagerSession, eligible_task, prepare_manager_policy
from bridge_projects import ProjectError, require


def prepare_assisted(project, objective, criteria, raw_policy):
    return prepare_manager_policy(project, objective, criteria, raw_policy, require_disposable=False)


def require_task(state, task_id):
    task = eligible_task(state)
    pending = sum(row["status"] == "pending" for row in state["tasks"].values())
    require(state.get("checkpoint") and not any(call["purpose"] == "assessment" for call in state["calls"])
            and not any(row["status"] == "running" for row in state["tasks"].values())
            and task is not None and task["id"] == task_id,
            "task_unavailable", "Authorize the next eligible task in the recorded plan.")
    require(state["remaining_invocations"] >= 2 * pending + 1, "invocation_limit",
            "The remaining allowance cannot reserve implementation, review and final assessment.")


class AssistedSession(ManagerSession):
    mode = "assisted"

    def invoke_provider(self, provider, adapter, prompt):
        return adapter.run(prompt)

    def run(self, *, dry_run=False, task_id=None):
        self.config.validate()
        if task_id is None:
            self.history.write("assignment.json", {"assignment": self.objective})
            self.history.write("config.json", {**asdict(self.config), "mode": self.mode,
                                               "invocation_limit": self.policy.max_invocations, "dry_run": dry_run})
            self.persist()
            self.history.event("project_selected", mode=self.mode, project=self.engineering.project.name)
            self.history.event("run_started", mode=self.mode, dry_run=dry_run,
                               invocation_limit=self.policy.max_invocations)
        else:
            saved = json.loads((self.history.path / "session.json").read_text(encoding="utf-8"))
            require_task(saved, task_id)
            self.state = saved
        try:
            if dry_run:
                with self.engineering.session(dry_run=True):
                    self.state["starting_commit"] = self.engineering.head
                return self.finish("dry_run", remember=False)
            if task_id is None:
                with self.engineering.session(before_checkout=self.plan):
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
            return self.finish("error", error)
