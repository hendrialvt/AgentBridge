"""Offline collaboration fixtures use the real project, Git and verification path."""

from argparse import Namespace
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from agentbridge import ROOT, History, resolve_config
from bridge_adapters import Response
from bridge_collaborate import CollaborationSession, collaboration_offer, require_collaboration_step
from bridge_projects import EngineeringRun, Git, Project, ProjectError, find_git


def reply(value):
    return Response(exit_code=0, duration_seconds=0.1, text=value if isinstance(value, str) else json.dumps(value),
                    usage={"input_tokens": 10, "output_tokens": 2})


def approval(*findings):
    return reply({"verdict": "APPROVE", "summary": "Verified the objective", "criteria_met": ["A1"],
                  "findings": list(findings)})


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "runs").mkdir(exist_ok=True)
        self.root = Path(self.enterContext(TemporaryDirectory(dir=ROOT / "runs")))
        self.target = self.root / "project"
        self.target.mkdir()
        self.git = Git(find_git())
        self.git.run(self.target, "init", "-b", "main")
        (self.target / "value.py").write_bytes(b"value = 0\n")
        (self.target / "check.py").write_bytes(b"from value import value\nassert value > 0\n")
        self.git.run(self.target, "add", "--", ".")
        self.git.run(self.target, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Baseline")
        self.baseline = self.git.text(self.target, "rev-parse", "HEAD")
        self.project = Project.from_dict("fixture", {
            "repository": str(self.target), "working_directories": ["."], "allowed_paths": ["value.py"],
            "instructions": "Keep the verification command unchanged.", "verification": [{"argv": [sys.executable, "-B", "check.py"]}],
        }, "develop")
        self.history = History(self.root / "runs")
        self.config = resolve_config(json.loads((ROOT / "config.json").read_text()), Namespace())
        self.provider = Mock()
        self.enterContext(redirect_stdout(io.StringIO()))

    def session(self, **options):
        work = EngineeringRun(self.project, "develop", self.git, self.history, self.root / "worktrees")
        options.setdefault("fixture_provider", self.provider)
        return CollaborationSession(self.root, work, self.config, "Set a positive value", ["Value is positive"], **options)

    def journal(self):
        return json.loads((self.history.path / "session.json").read_text(encoding="utf-8"))

    def test_continuous_expense_findings_then_completion_after_three_reviews(self):
        archived = json.loads((ROOT / "test_fixtures" / "expense-review-limit.json").read_text(encoding="utf-8"))["reviews"]
        revisions = []
        for review in archived:
            revisions.append(reply(review | {"criteria_met": [], "findings": [
                finding | {"blocking_basis": "STANDARD reliability"} for finding in review["findings"]]}))
        advisory = archived[-1]["findings"][-1] | {"blocking": False, "blocking_basis": "advisory"}
        reviews = iter([*revisions, approval(advisory)])
        edits = iter((1, 2, 3))

        def provider(session, name, adapter, prompt):
            if name == "codex":
                self.assertTrue(adapter.no_tools)
                return next(reviews)
            version = next(edits)
            if version == 3:
                self.assertIn("duplicate key", prompt)
            (adapter.root / "value.py").write_text(f"value = {version}\n")
            return reply(f"Set the positive value to {version}")

        self.provider.side_effect = provider
        result = self.session().run(continuous=True)
        self.assertEqual(result["outcome"], "objective_completed", result)
        self.assertEqual(result["invocations"], 6)
        self.assertEqual(result["usage"]["antigravity"]["input_tokens"], 30)
        self.assertIsNone(result["remaining_invocations"])
        journal = self.journal()
        self.assertNotIn("plan", journal)
        self.assertEqual([call["purpose"] for call in journal["calls"]], ["implement", "reviewer"] * 3)
        self.assertTrue(all(call["prompt_bytes"] > 0 for call in journal["calls"]))
        self.assertEqual(journal["collaboration"]["completion"]["criteria_met"], ["A1"])
        self.assertEqual(self.git.text(self.target, "rev-parse", "HEAD"), self.baseline)

    def test_repeated_material_findings_pause_despite_new_edits(self):
        review = reply({"verdict": "REVISION_REQUIRED", "summary": "Needs correction", "criteria_met": [],
                        "findings": [{"severity": "MEDIUM", "blocking": True, "blocking_basis": "A1",
                                      "description": "The defect persists", "recommended_correction": "Repair the defect"}]})
        edits = iter((1, 2))

        def provider(session, name, adapter, prompt):
            if name == "codex":
                return review
            (adapter.root / "value.py").write_text(f"value = {next(edits)}\n")
            return reply("Updated the implementation")

        self.provider.side_effect = provider
        result = self.session().run(continuous=True)
        self.assertEqual(result["outcome"], "stalled")
        self.assertEqual(result["invocations"], 4)
        self.assertEqual(self.journal()["checkpoints"], [])
        offer = collaboration_offer(self.journal())
        with self.assertRaisesRegex(ProjectError, "new direction"):
            require_collaboration_step(self.journal(), offer)

    def test_unchanged_revision_pauses_and_reuses_only_known_same_lane_conversation(self):
        def provider(session, name, adapter, prompt):
            if name == "codex":
                return reply({"verdict": "REVISION_REQUIRED", "summary": "Needs correction", "criteria_met": [],
                              "findings": [{"severity": "MEDIUM", "blocking": True, "blocking_basis": "A1",
                                            "description": "The defect persists", "recommended_correction": "Fix it"}]})
            identifier = "055a398f-db14-4c5f-abbb-1bf03f8120a7"
            if self.provider.call_count == 1:
                self.assertIsNone(adapter.conversation)
                (adapter.root / "value.py").write_text("value = 1\n")
            else:
                self.assertEqual(adapter.conversation, identifier)
            turn = reply("The value is now 1")
            turn.session_id = identifier
            return turn

        self.provider.side_effect = provider
        result = self.session().run(continuous=True)
        self.assertEqual(result["outcome"], "stalled", result)
        self.assertEqual(result["invocations"], 3)
        self.assertEqual(self.journal()["checkpoints"], [])

    def test_continuous_live_adapter_use_is_refused(self):
        with self.assertRaisesRegex(ProjectError, "one provider turn"):
            self.session(fixture_provider=None).run(continuous=True)
        self.provider.assert_not_called()

    def test_discussion_and_failed_verification_lead_to_repair(self):
        replies = iter([reply({"intent": "discuss", "summary": "What is the safe change?"}),
                        reply({"intent": "propose", "summary": "Change the value, retaining the verifier."}),
                        reply("Initial attempt"), reply({"intent": "revise", "summary": "The value must be positive"}),
                        reply("Revised the value"), approval()])

        def provider(session, name, adapter, prompt):
            turn = session.collaboration["next_turn"]
            if turn == "implement":
                value = -1 if not session.collaboration["verification"] else 1
                (adapter.root / "value.py").write_text(f"value = {value}\n")
            if turn == "discuss_antigravity":
                self.assertEqual(adapter.mode, "plan")
                self.assertIn("What is the safe change?", prompt)
            if turn == "diagnose":
                self.assertIn('"passed": false', prompt)
            return next(replies)

        self.provider.side_effect = provider
        result = self.session(discuss_first=True).run(continuous=True)
        self.assertEqual(result["outcome"], "objective_completed", result)
        self.assertEqual([call["purpose"] for call in self.journal()["calls"]],
                         ["partner", "partner", "implement", "partner", "implement", "reviewer"])

    def test_known_quota_can_resume_without_resetting_usage(self):
        quota = reply("Limit")
        quota.fail("quota_exhausted", "Provider quota exhausted")

        def provider(session, name, adapter, prompt):
            if self.provider.call_count == 1:
                return quota
            (adapter.root / "value.py").write_text("value = 1\n")
            return reply("Set the value")

        self.provider.side_effect = provider
        stopped = self.session(ceiling=2).run()
        self.assertEqual(stopped["outcome"], "quota_exhausted")
        offer = collaboration_offer(self.journal())
        resumed = self.session().run(approval=offer)
        self.assertEqual(resumed["outcome"], "invocation_limit")
        self.assertEqual(resumed["invocations"], 2)
        self.assertEqual(resumed["usage"]["antigravity"]["input_tokens"], 20)
        self.assertEqual(self.journal()["collaboration"]["next_turn"], "review")

    def test_interrupted_provider_call_cannot_resume(self):
        interrupted = reply("Partial")
        interrupted.fail("cancelled", "Cancelled")
        self.provider.return_value = interrupted
        result = self.session().run(continuous=True)
        self.assertEqual(result["error"]["kind"], "cancelled")
        self.assertEqual(self.journal()["calls"][0]["status"], "uncertain")
        self.assertIsNone(collaboration_offer(self.journal()))
        self.provider.assert_called_once()

    def test_cancellation_before_dispatch_pauses_with_no_call(self):
        # The marker arrives after Git establishes the initial boundary.
        with patch("bridge_collaborate.CANCEL_REQUESTED") as cancellation:
            cancellation.get.return_value = lambda: True
            result = self.session().run(continuous=True)
        self.assertEqual(result["outcome"], "paused")
        self.assertIsNotNone(collaboration_offer(self.journal()))
        self.provider.assert_not_called()

    def test_out_of_scope_edits_fail_closed(self):
        def provider(session, name, adapter, prompt):
            (adapter.root / "outside.py").write_text("unapproved = True\n")
            return reply("Touched an unrelated file")

        self.provider.side_effect = provider
        result = self.session().run(continuous=True)
        self.assertEqual(result["error"]["kind"], "out_of_scope")
        self.assertIsNone(collaboration_offer(self.journal()))
        self.provider.assert_called_once()
