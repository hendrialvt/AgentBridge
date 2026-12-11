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
from bridge_collaborate import (CollaborationSession, LEGACY_PARTNER_ERROR, collaboration_offer, partner_message,
                                require_collaboration_step)
from bridge_projects import EngineeringRun, Git, Project, ProjectError, find_git


def reply(value):
    return Response(exit_code=0, duration_seconds=0.1, text=value if isinstance(value, str) else json.dumps(value),
                    usage={"input_tokens": 10, "output_tokens": 2})


def approval(*findings):
    return reply({"verdict": "APPROVE", "summary": "Verified the objective", "criteria_met": ["A1"],
                  "findings": list(findings)})


def codex_output(message, usage=None):
    events = [
        {"type": "item.completed", "item": {"type": "agent_message", "text": message}},
        {"type": "turn.completed", "usage": usage},
    ]
    return "\n".join(json.dumps(event) for event in events).encode("utf-8")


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

    def test_adapter_pipeline_discussion_implementation_review_and_remediation(self):
        turns = []
        revision = {"verdict": "REVISION_REQUIRED", "summary": "The result needs correcting", "criteria_met": [],
                    "findings": [{"severity": "MEDIUM", "blocking": True, "blocking_basis": "STANDARD correctness",
                                  "description": "The value needs correction", "recommended_correction": "Use 2"}]}

        def transport(argv, cwd, timeout, stdin):
            turns.append(argv)
            if "--output-schema" in argv:
                schema = json.loads(Path(argv[argv.index("--output-schema") + 1]).read_text(encoding="utf-8"))
                prompt = stdin.decode("utf-8")
                self.assertIn('approval_policy="never"', argv)
                self.assertIn("read-only", argv)
                if len(turns) == 1:
                    self.assertIn("Discuss the design", prompt)
                    self.assertEqual(set(schema["properties"]), {"intent", "summary"})
                    self.assertEqual(set(schema["required"]), {"intent", "summary"})
                    self.assertIn("propose", schema["properties"]["intent"]["enum"])
                    message = json.dumps({"intent": "propose", "summary": "Use a positive integer"})
                else:
                    self.assertIn("Independently review", prompt)
                    self.assertEqual(set(schema["required"]), {"verdict", "summary", "findings", "criteria_met"})
                    self.assertEqual(schema["properties"]["criteria_met"]["items"]["enum"], ["A1"])
                    self.assertIn('"passed": true', prompt)
                    message = json.dumps(revision) if len(turns) == 3 else approval().text
                output = codex_output(message)
            else:
                self.assertIn("accept-edits", argv)
                self.assertIn("--sandbox", argv)
                self.assertIsNone(stdin)
                if len(turns) == 2:
                    self.assertIn("Implement the objective", argv[-1])
                    self.assertIn("Use a positive integer", argv[-1])
                else:
                    self.assertIn("Remediate the implementation", argv[-1])
                    self.assertIn("The value needs correction", argv[-1])
                self.assertIn('"allowed_source_paths": ["value.py"]', argv[-1])
                (cwd / "value.py").write_text(f"value = {1 if len(turns) == 2 else 2}\n")
                output = b'{"status":"SUCCESS","response":"Updated value.py"}'
            return Response(exit_code=0), output, b""

        with patch("bridge_adapters.run_process", side_effect=transport):
            result = self.session(discuss_first=True, ceiling=5,
                                  fixture_provider=lambda session, name, adapter, prompt: adapter.run(prompt)).run(continuous=True)
        self.assertEqual(result["outcome"], "objective_completed", result)
        self.assertEqual(result["final_verdict"], "APPROVE")
        self.assertEqual(result["remaining_invocations"], 0)
        self.assertIsNone(result["usage"]["codex"]["input_tokens"])
        journal = self.journal()
        self.assertEqual([call["provider"] for call in journal["calls"]],
                         ["codex", "antigravity", "codex", "antigravity", "codex"])
        self.assertTrue(journal["collaboration"]["verification"]["passed"])
        self.assertEqual(len(journal["checkpoints"]), 1)

    def test_direct_implementation_starts_with_antigravity_adapter(self):
        def transport(argv, cwd, timeout, stdin):
            self.assertIn("accept-edits", argv)
            self.assertIn("Implement the objective", argv[-1])
            self.assertNotIn("--output-schema", argv)
            (cwd / "value.py").write_text("value = 1\n")
            return Response(exit_code=0), b'{"status":"SUCCESS","response":"Updated value.py"}', b""

        with patch("bridge_adapters.run_process", side_effect=transport) as run:
            result = self.session(fixture_provider=None).run()
        run.assert_called_once()
        self.assertEqual(result["outcome"], "awaiting_turn", result)
        self.assertFalse(self.journal()["collaboration"]["discuss_first"])
        self.assertEqual(collaboration_offer(self.journal()), {"turn": "review", "ordinal": 2})

    def test_archived_review_envelope_rejected_and_recovered_with_new_authorization(self):
        archived = json.loads((ROOT / "test_fixtures" / "collaboration-partner-rejection.json").read_text(encoding="utf-8"))
        failure = (Response(exit_code=0), codex_output(archived["text"], archived["usage"]), b"")
        valid = (Response(exit_code=0), codex_output('{"intent":"propose","summary":"Set the value"}',
                                                     {"input_tokens": 8, "output_tokens": 2}), b"")
        with patch("bridge_adapters.run_process", side_effect=[failure, valid]) as run:
            result = self.session(ceiling=8, discuss_first=True, fixture_provider=None).run()
            self.assertEqual(run.call_count, 1)
            self.assertEqual(result["outcome"], "partner_message_rejected", result)
            self.assertIn("returned a review verdict", result["error"]["message"])
            self.assertEqual(result["usage"]["codex"], archived["usage"])
            self.assertEqual(result["remaining_invocations"], 7)
            journal = self.journal()
            self.assertEqual(journal["calls"][0]["status"], "completed")
            self.assertEqual(collaboration_offer(journal), {"turn": "discuss_codex", "ordinal": 2})
            self.assertEqual(self.session().read("01-codex.json")["text"], archived["text"])

            # Recreate the journal shape written by the original live runner.
            journal.update(outcome="error", error=LEGACY_PARTNER_ERROR)
            journal["calls"][0]["status"] = "uncertain"
            journal["calls"][0].pop("protocol_error")
            journal["collaboration"]["in_flight"] = True
            self.history.write("session.json", journal)
            with self.assertRaisesRegex(ProjectError, "recorded next turn"):
                self.session(fixture_provider=None).run(approval={"turn": "implement", "ordinal": 2})
            run.assert_called_once()
            resumed = self.session(fixture_provider=None).run(approval=collaboration_offer(journal))
        self.assertEqual(resumed["outcome"], "awaiting_turn", resumed)
        self.assertEqual(resumed["remaining_invocations"], 6)
        self.assertEqual(resumed["usage"]["codex"]["input_tokens"], 12918)
        self.assertIsNone(resumed["usage"]["codex"]["total_tokens"])
        self.assertEqual([call["status"] for call in self.journal()["calls"]], ["completed", "completed"])
        self.assertEqual(collaboration_offer(self.journal()), {"turn": "implement", "ordinal": 3})

    def test_partner_contract_diagnostics(self):
        for message, diagnostic in (
            ("not JSON", "unique intent and summary"),
            ('{"intent":"propose","intent":"complete","summary":"Text"}', "unique intent and summary"),
            ('["propose"]', "must be a JSON object"),
            ('{"intent":"propose"}', "exactly intent and summary"),
            ('{"intent":"APPROVE","summary":"Text"}', "intent must be one of"),
            ('{"intent":"propose","summary":" "}', "nonblank string"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ProjectError, diagnostic):
                partner_message(message)

    def test_invalid_partner_message_with_worktree_changes_is_not_recoverable(self):
        def provider(session, name, adapter, prompt):
            (session.engineering.root / "value.py").write_text("value = 1\n")
            return reply({"verdict": "APPROVE", "summary": "Incompatible response", "findings": []})

        self.provider.side_effect = provider
        result = self.session(discuss_first=True).run()
        self.assertEqual(result["error"]["kind"], "review_changed_files")
        self.assertIsNone(collaboration_offer(self.journal()))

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
