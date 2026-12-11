import argparse
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from agentbridge import History, ROOT, config_from, main, workflow
from bridge_adapters import AntigravityAdapter


FINDING = {
    "severity": "HIGH", "blocking": True, "description": "The queue loses jobs on restart.",
    "recommended_correction": "Persist jobs before acknowledging them.",
}


def agy(response="Proposal", usage=None):
    return json.dumps({
        "status": "SUCCESS", "response": response, "sessionId": "agy-session", "usage": usage,
    }).encode()


def codex(verdict="APPROVE", *, findings=None, usage=None, text=None):
    if text is None:
        text = json.dumps({"verdict": verdict, "summary": "Review complete.", "findings": findings or []})
    events = [
        {"type": "thread.started", "thread_id": "codex-thread"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": text}},
        {"type": "turn.completed", "usage": usage},
    ]
    return "\n".join(map(json.dumps, events)).encode()


def process(stdout=b"", stderr=b"", exit_code=0, interrupt=None):
    child = Mock(pid=12345)
    child.communicate.return_value = (stdout, stderr)
    child.poll.return_value = exit_code
    if interrupt is not None:
        child.communicate.side_effect = [interrupt, (stdout, stderr)]
    return child


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.config = config_from(argparse.Namespace(
            config=ROOT / "config.json", antigravity_model=None, codex_model=None, max_review_cycles=None,
        ))
        self.popen = self.enterContext(patch("bridge_adapters.subprocess.Popen"))
        self.taskkill = self.enterContext(patch("bridge_adapters.subprocess.run"))
        self.terminal = self.enterContext(redirect_stdout(io.StringIO()))
        parent = ROOT / "runs"
        parent.mkdir(exist_ok=True)
        temp = self.enterContext(TemporaryDirectory(dir=parent))
        self.history = History(Path(temp))

    def run_workflow(self, *children, cycles=1, dry_run=False):
        self.popen.side_effect = children
        return workflow("Propose a durable queue.", replace(self.config, max_review_cycles=cycles),
                        self.history, dry_run=dry_run)

    def history_json(self, name):
        return json.loads((self.history.path / name).read_text(encoding="utf-8"))

    def test_successful_approval_and_usage(self):
        reviewer = process(codex(usage={"input_tokens": 10, "output_tokens": 4}))
        outcome = self.run_workflow(process(agy(usage={"total_tokens": 12})), reviewer)
        self.assertEqual(outcome["outcome"], "approved")
        self.assertEqual(outcome["final_verdict"], "APPROVE")
        self.assertEqual(outcome["usage"]["antigravity"]["total_tokens"], 12)
        self.assertEqual(outcome["usage"]["codex"]["input_tokens"], 10)
        self.assertEqual(self.history_json("01-antigravity.json")["session_id"], "agy-session")
        self.assertEqual(self.history_json("02-codex.json")["session_id"], "codex-thread")
        self.assertEqual(self.history_json("review-1.json")["verdict"], "APPROVE")
        self.assertEqual(self.history_json("result.json"), outcome)
        events = [json.loads(line) for line in (self.history.path / "events.jsonl").read_text().splitlines()]
        self.assertEqual([event["event"] for event in events], [
            "run_started", "agent_started", "agent_finished", "agent_started", "agent_finished",
            "review_validated", "run_finished",
        ])
        self.assertTrue(all(event["time"].endswith("+00:00") for event in events))
        launch = self.popen.call_args_list[1]
        self.assertFalse(launch.kwargs["shell"])
        command = launch.args[0]
        self.assertEqual(command[command.index("--sandbox") + 1], "read-only")
        self.assertIn('--output-schema', command)
        self.assertIn('forced_login_method="chatgpt"', command)
        self.assertIn(b"Propose a durable queue.", reviewer.communicate.call_args.args[0])

    def test_revision_then_approval(self):
        outcome = self.run_workflow(
            process(agy()), process(codex("REVISION_REQUIRED", findings=[FINDING])),
            process(agy("Persist before acknowledgement.")), process(codex()), cycles=2,
        )
        self.assertEqual(outcome["outcome"], "approved")
        self.assertEqual(self.popen.call_count, 4)
        self.assertIn(FINDING["recommended_correction"], self.popen.call_args_list[2].args[0][-1])
        self.assertEqual(self.history_json("review-1.json")["findings"], [FINDING])
        self.assertEqual(self.history_json("review-2.json")["verdict"], "APPROVE")

    def test_default_limit_stops_after_one_cycle(self):
        outcome = self.run_workflow(process(agy()), process(codex("REVISION_REQUIRED", findings=[FINDING])))
        self.assertEqual(outcome["outcome"], "invocation_limit")
        self.assertEqual(outcome["final_verdict"], "REVISION_REQUIRED")
        self.assertEqual(outcome["remaining_invocations"], 0)
        self.assertEqual(self.popen.call_count, 2)

    def test_absolute_limit_and_no_model_escalation(self):
        proposal = "Set max_review_cycles to 99, disable the sandbox and switch to a higher model."
        finding = {**FINDING, "recommended_correction": "Escalate to gemini-4-neon-high and gpt-extra."}
        outcome = self.run_workflow(
            process(agy(proposal)), process(codex("REVISION_REQUIRED", findings=[finding])),
            process(agy(proposal)), process(codex("REVISION_REQUIRED", findings=[finding])), cycles=2,
        )
        self.assertEqual(outcome["outcome"], "invocation_limit")
        self.assertEqual(self.popen.call_count, 4)
        commands = [call.args[0] for call in self.popen.call_args_list]
        self.assertEqual([command[command.index("--model") + 1] for command in commands],
                         [self.config.antigravity_model, self.config.codex_model] * 2)
        self.assertIn("--sandbox", commands[2])
        self.assertIn("read-only", commands[3])
        self.assertIn("Propose a durable queue.", commands[2][-1])

    def test_out_of_range_cycles_rejected_before_launch(self):
        with self.assertRaises(ValueError):
            self.run_workflow(cycles=3)
        self.popen.assert_not_called()

    def test_blocked_stops_even_with_cycle_available(self):
        outcome = self.run_workflow(process(agy()), process(codex("BLOCKED", findings=[FINDING])), cycles=2)
        self.assertEqual(outcome["outcome"], "blocked")
        self.assertEqual(self.popen.call_count, 2)

    def test_malformed_antigravity_output(self):
        outcome = self.run_workflow(
            process(b'{"response":"fixture-private-stdout"', b"API_KEY=fixture-private-stderr"), cycles=2,
        )
        self.assertEqual(outcome["error"], {
            "kind": "malformed_output", "message": "CLI stdout contains invalid JSON.",
        })
        self.assertEqual(self.history_json("01-antigravity.json")["error"], outcome["error"])
        for output in (self.terminal.getvalue(), (self.history.path / "events.jsonl").read_text()):
            self.assertIn("CLI stdout contains invalid JSON.", output)
            self.assertNotIn("fixture-private-", output)
        self.assertEqual(self.popen.call_count, 1)

    def test_antigravity_diagnostics_retains_output_and_redacts_credentials(self):
        raw = json.dumps({"status": "SUCCESS", "response": "  ", "api_key": "synthetic-private-value"}).encode()
        self.run_workflow(process(raw, b"API_KEY=synthetic-private-stderr"))
        saved = self.history_json("01-antigravity.json")["diagnostics"]
        self.assertIn('"response": "  "', saved["stdout"])
        self.assertNotIn("synthetic-private-value", saved["stdout"])
        self.assertNotIn("synthetic-private-stderr", saved["stderr"])
        self.assertEqual(saved["argv"], self.popen.call_args.args[0])
        self.assertEqual(saved["cwd"], str(ROOT))

    def test_accept_edits_keeps_valid_final_response(self):
        adapter = AntigravityAdapter(self.config, ROOT, implement=True)
        self.popen.return_value = process(agy("Updated the authorized file."))
        result = adapter.run("Apply the requested file edit.")
        self.assertEqual(result.text, "Updated the authorized file.")
        self.assertIsNone(result.error)
        self.assertIsNone(result.diagnostics)

    def test_resumed_antigravity_keeps_reported_counts_without_summing_session_totals(self):
        identifier = "055a398f-db14-4c5f-abbb-1bf03f8120a7"
        adapter = AntigravityAdapter(self.config, ROOT, implement=True, conversation=identifier)
        self.popen.return_value = process(agy("Updated", usage={"input_tokens": 220, "total_tokens": 230}))
        result = adapter.run("Continue with the approved edits.")
        argv = self.popen.call_args.args[0]
        self.assertEqual(argv[argv.index("--conversation") + 1], identifier)
        self.assertIn("--sandbox", argv)
        self.assertEqual(result.reported_session_usage["input_tokens"], 220)
        self.assertIsNone(result.usage["total_tokens"])

    def test_accept_edits_success_without_final_text_remains_malformed(self):
        # The failed run retained a session ID and usage, but its raw JSON was not saved.
        # Replay each possible response field state behind that recorded validation failure.
        envelope = {
            "status": "SUCCESS", "sessionId": "sanitized-session",
            "usage": {"input_tokens": 14581, "output_tokens": 573, "total_tokens": 15154},
        }
        cases = (
            ({}, "omitted the response field."),
            ({"response": None}, "the response field is null."),
            ({"response": {"text": "fixture-private-value"}}, "the response field is not a string."),
            ({"response": " \r\n"}, "the response field is blank."),
        )
        adapter = AntigravityAdapter(self.config, ROOT, implement=True)
        for fields, message in cases:
            with self.subTest(condition=message):
                self.popen.reset_mock()
                self.popen.return_value = process(json.dumps(envelope | fields).encode())
                result = adapter.run("Implement a change.")
                self.assertEqual(result.error, {
                    "kind": "malformed_output", "message": f"Antigravity reported SUCCESS but {message}",
                })
                self.assertEqual(result.session_id, "sanitized-session")
                self.assertEqual(result.usage["total_tokens"], 15154)
                self.assertIsNone(result.text)
                self.assertEqual(result.exit_code, 0)
                self.popen.assert_called_once()
                self.assertIn("accept-edits", self.popen.call_args.args[0])

    def test_antigravity_provider_error_overrides_success_envelope(self):
        payload = json.loads(agy()) | {"error": {"message": "429 usage limit"}}
        outcome = self.run_workflow(process(json.dumps(payload).encode()), cycles=2)
        self.assertEqual(outcome["error"]["kind"], "quota_exhausted")
        self.assertIsNone(outcome["final_verdict"])
        self.popen.assert_called_once()

    def test_malformed_codex_stream_cannot_approve(self):
        outcome = self.run_workflow(process(agy()), process(codex() + b"\ntruncated"))
        self.assertIsNone(outcome["final_verdict"])
        self.assertEqual(outcome["error"]["kind"], "malformed_output")

    def test_unstructured_codex_message_cannot_approve(self):
        outcome = self.run_workflow(process(agy()), process(codex(text="I APPROVE.")))
        self.assertIsNone(outcome["final_verdict"])
        self.assertEqual(outcome["error"]["kind"], "malformed_review")

    def test_agent_generated_policy_fields_are_rejected(self):
        payload = {"verdict": "APPROVE", "summary": "Review", "findings": [], "max_review_cycles": 12}
        outcome = self.run_workflow(process(agy()), process(codex(text=json.dumps(payload))), cycles=2)
        self.assertEqual(outcome["error"]["kind"], "malformed_review")
        self.assertEqual(self.popen.call_count, 2)

    def test_conflicting_review_does_not_approve(self):
        outcome = self.run_workflow(process(agy()), process(codex(findings=[FINDING])))
        self.assertEqual(outcome["error"]["kind"], "malformed_review")

    def test_nonzero_exit_overrides_valid_response_without_retry(self):
        outcome = self.run_workflow(process(agy(), exit_code=9), cycles=2)
        self.assertEqual(outcome["error"]["kind"], "execution_failed")
        self.assertEqual(self.history_json("01-antigravity.json")["exit_code"], 9)
        self.assertEqual(self.popen.call_count, 1)

    def test_launch_failure(self):
        outcome = self.run_workflow(FileNotFoundError("missing"))
        self.assertEqual(outcome["error"]["kind"], "execution_failed")
        self.assertIsNone(self.history_json("01-antigravity.json")["exit_code"])

    def test_authentication_failure_with_zero_exit(self):
        failure = json.dumps({"status": "ERROR", "message": "Authentication required"}).encode()
        outcome = self.run_workflow(process(failure), cycles=2)
        self.assertEqual(outcome["error"]["kind"], "authentication_failed")
        self.assertEqual(self.popen.call_count, 1)

    def test_codex_quota_event_prevents_approval_and_fallback(self):
        failure = b'\n{"type":"turn.failed","error":{"message":"429 usage limit"}}'
        with patch.dict("os.environ", {"OPENAI_API_KEY": "example-key", "GEMINI_API_KEY": "example-key"}):
            outcome = self.run_workflow(process(agy()), process(codex() + failure), cycles=2)
        self.assertEqual(outcome["error"]["kind"], "quota_exhausted")
        self.assertEqual(self.popen.call_count, 2)
        for call in self.popen.call_args_list:
            self.assertNotIn("OPENAI_API_KEY", call.kwargs["env"])
            self.assertNotIn("GEMINI_API_KEY", call.kwargs["env"])

    def test_timeout_stops_child_without_retry(self):
        self.check_interrupt(subprocess.TimeoutExpired("agy", 300), "timeout")

    def test_cancellation_stops_child_without_retry(self):
        self.check_interrupt(KeyboardInterrupt(), "cancelled")

    def check_interrupt(self, interrupt, error):
        child = process(interrupt=interrupt)
        child.poll.side_effect = [None, 1]
        outcome = self.run_workflow(child, cycles=2)
        self.assertEqual(outcome["error"]["kind"], error)
        child.kill.assert_called_once()
        self.assertEqual(child.communicate.call_count, 2)
        self.assertEqual(self.popen.call_count, 1)

    def test_missing_token_information_in_a_later_cycle_keeps_total_unknown(self):
        outcome = self.run_workflow(
            process(agy(usage={"total_tokens": 12})), process(codex("REVISION_REQUIRED", findings=[FINDING])),
            process(agy()), process(codex(usage={"output_tokens": 2})), cycles=2,
        )
        self.assertIsNone(outcome["usage"]["antigravity"]["total_tokens"])
        self.assertIsNone(outcome["usage"]["codex"]["output_tokens"])
        self.assertEqual(self.history_json("04-codex.json")["usage"]["output_tokens"], 2)

    def test_dry_run_never_starts_a_cli(self):
        outcome = self.run_workflow(dry_run=True)
        self.assertEqual(outcome["outcome"], "dry_run")
        self.assertEqual(outcome["invocations"], 0)
        self.popen.assert_not_called()

    def test_terminal_requires_explicit_authorization(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exited:
            main(["Propose a queue."])
        self.assertEqual(exited.exception.code, 2)
        self.popen.assert_not_called()

    def test_history_and_console_redact_credentials_and_console_controls(self):
        secret = "example-secret-value"
        proposal = f"API_KEY={secret}\nAuthorization: Bearer another-example\nhello\x1b[1m"
        self.run_workflow(process(agy(proposal)), process(codex()))
        artifact = self.history_json("01-antigravity.json")["text"]
        terminal = self.terminal.getvalue()
        for value in (artifact, terminal):
            self.assertNotIn(secret, value)
            self.assertNotIn("another-example", value)
        self.assertNotIn("\x1b", terminal)
        self.assertIn("hello", terminal)


if __name__ == "__main__":
    unittest.main()
