import argparse
from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agentbridge import ROOT, History, resolve_config
from bridge_adapters import Response, run_process
from bridge_autonomous import (AutonomousSession, Policy, ProjectMemory, TASK_ID_PATTERN, next_task,
                               prepare_autonomous, validate_plan)
from bridge_models import discover_models
from bridge_projects import EngineeringRun, Git, Project, ProjectError, find_git
from control_center.storage import RunHistory


CATALOG = {
    "antigravity": [{"id": "gemini-4-hydrogen-low", "name": "Hydrogen Low"},
                    {"id": "gemini-4-hydrogen-medium", "name": "Hydrogen Medium"}],
    "codex": [{"id": "gpt-6.2-sol", "name": "Codex", "efforts": ["low", "medium", "high"]}],
}
AUTHORITY = {"checkpoints": True, "disposable_confirmed": True}


def response(value):
    return Response(exit_code=0, text=json.dumps(value), usage={"input_tokens": 10, "output_tokens": 3})


def item(identifier, path, criterion, dependencies=None):
    return {"id": identifier, "title": identifier.title(), "description": "Implement the recorded criterion.",
            "dependencies": dependencies or [], "criteria": [criterion], "paths": [path], "verification": [1],
            "model": "gemini-4-hydrogen-low", "effort": "medium", "profile": "PRACTICAL",
            "security_critical": False}


def plan(*tasks):
    return {"disposition": "READY", "summary": "Implement each criterion.", "tasks": list(tasks)}


class StubRuntime:
    name = "appcontainer"

    def require_ready(self):
        pass

    def discover_models(self, config, root):
        return CATALOG

    def call(self, provider, adapter, prompt, engineering):
        return adapter.run(prompt)

    def verify(self, engineering, command):
        return run_process(command.argv, engineering.root / command.cwd, command.timeout_seconds)


class AutonomousTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "runs").mkdir(exist_ok=True)
        self.root = Path(self.enterContext(TemporaryDirectory(dir=ROOT / "runs")))
        self.target = self.root / "disposable-projects" / "sample"
        self.target.mkdir(parents=True)
        self.git = Git(find_git())
        self.git.run(self.target, "init", "-b", "main")
        for index in range(1, 4):
            (self.target / f"feature{index}.py").write_bytes(b"enabled = False\n")
        (self.target / "test_fixture.py").write_bytes(
            b"import unittest\nclass Smoke(unittest.TestCase):\n    def test_smoke(self): self.assertTrue(True)\n"
        )
        self.git.run(self.target, "add", "--", ".")
        self.git.run(self.target, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                     "commit", "-m", "Initial fixture")
        self.baseline = self.git.text(self.target, "rev-parse", "HEAD")
        self.project = Project.from_dict("sample", {
            "repository": str(self.target), "working_directories": ["."],
            "allowed_paths": [f"feature{i}.py" for i in range(1, 4)],
            "verification": [{"argv": [sys.executable, "-B", "-m", "unittest"]}],
            "instructions": "Keep the interfaces stable.",
        }, "autonomous")
        self.history = History(self.root / "runs")
        self.config = resolve_config(json.loads((ROOT / "config.json").read_text()), argparse.Namespace())
        self.runtime = StubRuntime()
        self.models = self.enterContext(patch.object(self.runtime, "discover_models", wraps=self.runtime.discover_models))
        self.implement = self.enterContext(patch("bridge_adapters.AntigravityAdapter.run", autospec=True))
        self.review = self.enterContext(patch("bridge_adapters.CodexAdapter.run", autospec=True))
        self.enterContext(redirect_stdout(io.StringIO()))

    def session(self, criteria, *, use_default=False, **policy):
        objective = "Improve the sample feature toggles."
        approved = prepare_autonomous(self.root, self.project, objective, criteria, AUTHORITY | policy)
        run = EngineeringRun(self.project, "autonomous", self.git, self.history, self.root / "worktrees")
        return AutonomousSession(self.root, run, self.config, objective, criteria, approved,
                                 runtime=None if use_default else self.runtime)

    def stub_codex(self, candidate, verdicts=()):
        queue = iter(verdicts)

        def call(adapter, prompt):
            schema = adapter.schema.name
            self.assertTrue(adapter.no_tools)
            if schema == "manager-plan.schema.json":
                return response(candidate)
            if schema == "manager-assessment.schema.json":
                criteria = sorted({key for task in candidate["tasks"] for key in task["criteria"]})
                return response({"verdict": "COMPLETE", "summary": "All criteria met.", "criteria_met": criteria,
                                 "blockers": [], "recommendations": ["Consider a follow-up."]})
            verdict = next(queue, "APPROVE")
            findings = [] if verdict == "APPROVE" else [
                {"severity": "HIGH", "blocking": True, "description": "Fixture finding", "recommended_correction": "Apply the fix."}]
            return response({"verdict": verdict, "summary": "Review result", "findings": findings})

        self.review.side_effect = call

    def journal(self):
        return json.loads((self.history.path / "session.json").read_text())

    def enable(self, adapter, prompt):
        config = json.loads(prompt.split("\n", 1)[1])
        for path in config["allowed_source_paths"]:
            (adapter.root / path).write_bytes(b"enabled = True\n")
        return Response(exit_code=0, text="Updated the assigned files.")

    def test_task_id_schema_and_reference_diagnostics(self):
        schema = json.loads((ROOT / "manager-plan.schema.json").read_text(encoding="utf-8"))
        fields = schema["properties"]["tasks"]["items"]["properties"]
        pattern = "^" + TASK_ID_PATTERN + "$"
        self.assertEqual(fields["id"]["pattern"], pattern)
        self.assertEqual(fields["dependencies"]["items"]["pattern"], pattern)
        first = item("t1", "feature1.py", "A1")
        second = item("add-tests", "feature2.py", "A2", ["t1"])
        policy = Policy.load(AUTHORITY)
        criteria = {"A1": "First feature", "A2": "Second feature"}
        validated = validate_plan(plan(first, second), policy, self.project, criteria, "Improve toggles")
        self.assertEqual(validated["tasks"][1]["dependencies"], ["t1"])
        for value, expected in (
            (plan(first | {"id": "T1"}, second), "Invalid task ID 'T1'"),
            (plan(first | {"id": "a_b"}, second), "Invalid task ID 'a_b'"),
            (plan(first, second | {"id": "t1"}), "Duplicate task ID 't1'"),
            (plan(first, second | {"dependencies": ["T1"]}), "Invalid dependency 'T1' for task 'add-tests'"),
            (plan(first, second | {"dependencies": ["missing"]}), "Unknown dependency 'missing' for task 'add-tests'"),
            (plan(first, second | {"dependencies": ["add-tests"]}), "Task 'add-tests' cannot depend on itself"),
            (plan(first | {"dependencies": ["add-tests"]}, second), "dependency cycle"),
        ):
            with self.subTest(message=expected), self.assertRaisesRegex(ProjectError, expected):
                validate_plan(value, policy, self.project, criteria, "Improve toggles")

    def test_plan_validation_and_dependency_scheduling(self):
        criteria = {"A1": "First feature", "A2": "Second feature"}
        first = item("first", "feature1.py", "A1")
        second = item("second", "feature2.py", "A2", ["first"])
        policy = Policy.load(AUTHORITY)
        candidate = validate_plan(plan(second, first | {"security_critical": True}), policy, self.project, criteria,
                                  "Improve the toggles")
        self.assertEqual(candidate["tasks"][1]["effective_profile"], "STRICT")
        self.assertEqual(candidate["tasks"][0]["effective_profile"], "STANDARD")
        self.assertEqual(next_task(candidate["tasks"], {"first": "pending", "second": "pending"})["id"], "first")
        for invalid, expected in [
            (plan(first, first), "invalid_plan"),
            (plan(first | {"dependencies": ["second"]}, second), "invalid_plan"),
            (plan(first, second | {"dependencies": ["unknown"]}), "invalid_plan"),
            (plan(first, second | {"paths": ["private.txt"]}), "unauthorized_scope"),
            (plan(first, second | {"model": "gemini-4-neon-high"}), "unauthorized_model"),
            (plan(first, second | {"verification": [2]}), "invalid_plan"),
            (plan(first, second | {"criteria": ["A3"]}), "invalid_plan"),
        ]:
            with self.subTest(expected=expected), self.assertRaises(ProjectError) as raised:
                validate_plan(invalid, policy, self.project, criteria, "Improve the toggles")
            self.assertEqual(raised.exception.kind, expected)

    def test_plan_reports_independent_failures_for_every_wire_field_and_budget(self):
        criteria = {"A1": "Implement first", "A2": "Implement second"}
        policy = Policy.load(AUTHORITY | {"max_tasks": 1, "max_invocations": 4})
        valid = item("t1", "feature1.py", "A1") | {"criteria": ["A1", "A2"]}
        bad = valid | {"id": "T1", "title": " ", "description": "\0", "paths": [".env", "../other.py"],
                       "dependencies": ["missing", "T2"], "criteria": ["A1 explanation", "A2", "A2"],
                       "verification": [True, 9], "model": "other-model", "effort": "high", "profile": "unknown",
                       "security_critical": "true", "status": "pending", "effective_profile": "PRACTICAL"}
        with self.assertRaises(ProjectError) as raised:
            validate_plan(plan(bad) | {"summary": ""}, policy, self.project, criteria, "Improve toggles", remaining=2)
        diagnostics = raised.exception.details["findings"]
        for field in (".id", ".title", ".description", ".dependencies[0]", ".dependencies[1]", ".criteria[0]",
                      ".criteria[2]", ".paths[0]", ".paths[1]", ".verification", ".model", ".effort", ".profile",
                      ".security_critical", ".'status'", ".'effective_profile'", "summary:", "criteria:", "tasks:"):
            with self.subTest(field=field):
                self.assertTrue(any(field in entry for entry in diagnostics), diagnostics)
        for payload, expected in ((plan(valid) | {"disposition": "ready"}, "Expected READY or BLOCKED"),
                                  (plan(valid) | {"disposition": "BLOCKED"}, "BLOCKED requires an empty task list"),
                                  (plan(valid) | {"tasks": None}, "Expected an array of task objects")):
            with self.subTest(expected=expected), self.assertRaisesRegex(ProjectError, expected):
                validate_plan(payload, policy, self.project, criteria, "Improve toggles")

    def test_multi_task_remediation_checkpoints_usage_and_conversation(self):
        first, second = item("first", "feature1.py", "A1"), item("second", "feature2.py", "A2", ["first"])
        self.stub_codex(plan(second, first), ["REVISION_REQUIRED", "APPROVE", "APPROVE"])
        self.implement.side_effect = self.enable
        session = self.session(["Enable the first feature.", "Enable the second feature."], max_invocations=8)
        result = session.run()
        self.assertEqual(result["outcome"], "objective_completed")
        self.assertEqual(result["invocations"], 8)
        self.assertEqual(result["remaining_invocations"], 0)
        self.assertEqual(result["role_usage"]["manager"]["input_tokens"], 20)
        self.assertIn("Apply the fix.", self.implement.call_args_list[1].args[1])
        tasks = self.journal()["tasks"]
        self.assertEqual(tasks["first"]["baseline"], self.baseline)
        self.assertEqual(tasks["second"]["baseline"], tasks["first"]["checkpoint"])
        self.assertEqual(self.git.text(Path(result["worktree"]), "rev-parse", "HEAD"), tasks["second"]["checkpoint"])
        self.assertEqual(self.git.text(self.target, "rev-parse", "HEAD"), self.baseline)
        self.assertTrue(self.git.clean(self.target))
        memory = ProjectMemory(self.root, self.project)
        memory.set_owner({"decisions": ["Keep API stable."], "conventions": [], "specifications": []})
        self.assertEqual(memory.view()["owner"]["decisions"], ["Keep API stable."])
        self.assertEqual(memory.view()["recorded"]["manager_recommendations"], ["Consider a follow-up."])
        details = RunHistory(self.root).details(self.history.path.name)
        actors = [row["participant"] for row in details["conversation"]]
        self.assertEqual(actors[0], "owner")
        self.assertEqual(actors.count("manager"), 2)
        self.assertEqual(actors.count("antigravity"), 3)
        self.assertIn("diff-second-1-implementation.patch", details["artifacts"])
        roles = RunHistory(self.root).usage()["role"]
        self.assertEqual(next(row for row in roles if row["label"] == "manager")["invocations"], 2)

    def test_budget_rejects_plan_before_worktree_or_implementation(self):
        self.stub_codex(plan(item("first", "feature1.py", "A1"), item("second", "feature2.py", "A2")))
        result = self.session(["First", "Second"], max_invocations=5).run()
        self.assertEqual(result["error"]["kind"], "invalid_plan")
        self.assertEqual(result["invocations"], 1)
        self.assertIsNone(result["worktree"])
        self.implement.assert_not_called()

    def test_unresolved_revision_stops_without_approving_or_checkpointing(self):
        self.stub_codex(plan(item("first", "feature1.py", "A1")), ["REVISION_REQUIRED"])
        self.implement.side_effect = self.enable
        result = self.session(["First"], max_invocations=4).run()
        self.assertEqual(result["outcome"], "insufficient_allowance")
        self.assertEqual(result["invocations"], 3)
        self.assertEqual(self.journal()["tasks"]["first"]["status"], "revision_required")
        self.assertEqual(self.git.text(Path(result["worktree"]), "rev-parse", "HEAD"), self.baseline)

    def test_failed_verification_never_launches_reviewer(self):
        self.stub_codex(plan(item("first", "feature1.py", "A1")))
        self.implement.side_effect = self.enable
        self.project = replace(self.project, verification=(replace(self.project.verification[0],
            argv=(sys.executable, "-m", "missing_fixture_module")),))
        result = self.session(["First"]).run()
        self.assertEqual(result["error"]["kind"], "verification_failed")
        self.review.assert_called_once()
        self.assertEqual(result["invocations"], 2)

    def test_resume_does_not_replay_uncertain_call_and_keeps_consumed_budget(self):
        self.stub_codex(plan(item("first", "feature1.py", "A1"), item("second", "feature2.py", "A2"),
                             item("third", "feature3.py", "A3")))
        self.implement.side_effect = [KeyboardInterrupt()]
        first = self.session(["First", "Second", "Third"]).run()
        self.assertEqual(first["error"]["kind"], "cancelled")
        self.assertEqual(first["invocations"], 2)
        self.implement.reset_mock()
        self.implement.side_effect = self.enable
        resumed = self.session(["First", "Second", "Third"]).run(resume=True)
        self.assertEqual(resumed["outcome"], "blocked")
        self.assertEqual(resumed["invocations"], 6)
        journal = self.journal()
        self.assertEqual(journal["calls"][1]["status"], "uncertain")
        self.assertEqual(journal["tasks"]["first"]["status"], "uncertain")
        self.assertEqual(journal["tasks"]["third"]["status"], "completed")
        self.assertEqual(self.implement.call_count, 2)

    def test_dry_run_and_unconfined_live_gate_never_call_agents(self):
        result = self.session(["First"]).run(dry_run=True)
        self.assertEqual(result["outcome"], "dry_run")
        self.assertIsNone(self.journal()["plan"])
        self.models.assert_not_called()
        self.history = History(self.root / "runs")
        with patch("bridge_runtime.discover_models") as default_models:
            result = self.session(["First"], use_default=True).run()
        default_models.assert_not_called()
        self.assertEqual(result["error"]["kind"], "isolation_unavailable")
        self.assertEqual(result["invocations"], 0)
        self.assertIsNone(result["worktree"])
        self.implement.assert_not_called()
        self.review.assert_not_called()


class DiscoveryTests(unittest.TestCase):
    def test_metadata_uses_installed_cli_catalogs(self):
        model = {"slug": "gpt-6.2-sol", "display_name": "Codex", "visibility": "list",
                 "supported_reasoning_levels": [{"effort": "medium"}, {"effort": "ultra"}]}
        config = resolve_config(json.loads((ROOT / "config.json").read_text()), argparse.Namespace())
        with patch("bridge_models.run_process", side_effect=[
            (Response(exit_code=0), b"Fetching models...\ngemini-4-hydrogen-low\tHydrogen Low\r\n", b""),
            (Response(exit_code=0), json.dumps({"models": [model]}).encode(), b""),
        ]) as runner:
            result = discover_models(config, ROOT, output_limit=65536)
        self.assertEqual(result["codex"][0]["efforts"], ["medium"])
        self.assertEqual(result["antigravity"][0]["name"], "Hydrogen Low")
        self.assertEqual(runner.call_args_list[0].args[0][1:], ["models"])
        self.assertEqual(runner.call_args_list[1].args[0][1:], ["debug", "models", "--bundled"])
        self.assertEqual([call.kwargs["output_limit"] for call in runner.call_args_list], [65536, 65536])
