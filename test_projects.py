import argparse
from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agentbridge import History, ROOT, config_from, workflow
from bridge_adapters import Response
from bridge_projects import EngineeringRun, Git, Project, ProjectError, find_git
from test_agentbridge import FINDING


def verdict(value="APPROVE"):
    return Response(exit_code=0, text=json.dumps({
        "verdict": value, "summary": "Independent review", "findings": [] if value == "APPROVE" else [FINDING],
    }))


class ProjectTests(unittest.TestCase):
    def setUp(self):
        root = ROOT / "runs"
        root.mkdir(exist_ok=True)
        self.temp = Path(self.enterContext(TemporaryDirectory(dir=root)))
        self.target = self.temp / "target"
        self.target.mkdir()
        self.git = Git(find_git())
        self.git.run(self.target, "init", "-b", "main")
        (self.target / "src").mkdir()
        self.source = self.target / "src" / "queue.py"
        self.source.write_bytes(b"durable = False\n")
        (self.target / "README.md").write_text("Disposable fixture\n", encoding="utf-8")
        (self.target / ".gitignore").write_text("*.cache\n", encoding="utf-8")
        self.git.run(self.target, "add", "--", ".")
        self.git.run(self.target, "-c", "user.name=AgentBridge Test", "-c", "user.email=fixture@example.invalid",
                     "commit", "-m", "Fixture baseline")
        self.base = self.git.text(self.target, "rev-parse", "HEAD")
        self.config = config_from(argparse.Namespace(config=ROOT / "config.json"))
        self.settings = self.temp / "projects.json"
        self.entry = {
            "repository": str(self.target), "working_directories": ["src"],
            "allowed_paths": ["src/"], "instructions": "Preserve the public queue interfaces.",
            "verification": [{
                "cwd": "src",
                "argv": [sys.executable, "-B", "-c",
                         "from pathlib import Path; assert 'True' in Path('queue.py').read_text()"],
            }],
        }
        self.history = History(self.temp / "history")
        self.terminal = self.enterContext(redirect_stdout(io.StringIO()))
        self.agy = self.enterContext(patch("agentbridge.AntigravityAdapter.run", autospec=True))
        self.codex = self.enterContext(patch("agentbridge.CodexAdapter.run", autospec=True))
        self.agy.side_effect = self.implement
        self.codex.return_value = verdict()

    def project(self, mode="develop"):
        self.settings.write_text(json.dumps({"demo": self.entry}), encoding="utf-8")
        return Project.load(self.settings, "demo", mode)

    def engineering(self, mode="develop", base_ref=None, history=None):
        return EngineeringRun(self.project(mode), mode, self.git, history or self.history,
                              self.temp / "worktrees", base_ref)

    def run_project(self, mode="develop", *, cycles=1, dry_run=False, base_ref=None):
        return workflow("Implement a durable queue.", replace(self.config, max_review_cycles=cycles),
                        self.history, dry_run=dry_run, engineering=self.engineering(mode, base_ref))

    def implement(self, adapter, prompt):
        self.assertEqual(adapter.mode, "accept-edits")
        self.assertEqual(adapter.root.name, "src")
        (adapter.root / "queue.py").write_text("durable = True\n", encoding="utf-8")
        return Response(exit_code=0, text="Implemented.")

    def test_project_validation(self):
        for tag, invalid in (
            ("repository", "relative"), ("allowed_paths", ["../escape.py"]),
            ("allowed_paths", ["src\\"]), ("allowed_paths", [".git/config"]),
            ("verification", []), ("verification", [{"cwd": ".", "argv": [sys.executable]}]),
        ):
            with self.subTest(tag=tag, invalid=invalid), patch.dict(self.entry, {tag: invalid}), self.assertRaises(ProjectError):
                self.project()
        self.assertEqual(self.project().working_directories, ("src",))

    def test_dirty_repository_rejected_before_creating_worktree(self):
        self.source.write_text("dirty\n")
        outcome = self.run_project()
        self.assertEqual(outcome["error"]["kind"], "dirty_repository")
        self.assertFalse((self.temp / "worktrees").exists())
        self.agy.assert_not_called()

    def test_dry_run_respects_inherited_autocrlf_on_cold_index(self):
        home = self.temp / "git-home"
        home.mkdir()
        (home / ".gitconfig").write_text("[core]\n    autocrlf = true\n", encoding="utf-8")
        self.source.write_bytes(b"durable = False\r\n")
        # Reload the fixture's index without cached working-tree stat data.
        self.git.run(self.target, "read-tree", "--empty")
        self.git.run(self.target, "read-tree", "HEAD")
        with patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": str(home)}):
            manual = subprocess.run(
                [self.git.executable, "--no-optional-locks", "status", "--porcelain=v1", "-z",
                 "--untracked-files=all", "--no-renames"],
                cwd=self.target, env=self.git.env | {
                    "HOME": str(home), "XDG_CONFIG_HOME": str(home), "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
                }, capture_output=True, check=True,
            )
            self.assertEqual(manual.stdout, b"")
            self.assertEqual(self.run_project(dry_run=True)["outcome"], "dry_run")

            self.source.write_bytes(b"durable = True\r\n")
            history = History(self.temp / "history")
            engineering = self.engineering(history=history)
            dirty = workflow("Check dirty CRLF checkout.", self.config, history,
                             dry_run=True, engineering=engineering)
            self.assertEqual(dirty["error"]["kind"], "dirty_repository")
            self.agy.assert_not_called()
            self.codex.assert_not_called()

    def test_develop_verifies_and_reviews_actual_diff_without_merging(self):
        outcome = self.run_project()
        self.assertEqual(outcome["outcome"], "approved")
        self.assertEqual(outcome["starting_commit"], self.base)
        worktree = Path(outcome["worktree"])
        self.assertNotEqual(worktree, self.target)
        self.assertEqual(self.git.text(worktree, "rev-parse", "HEAD"), self.base)
        self.assertEqual(self.git.text(self.target, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(self.git.text(self.target, "rev-parse", "HEAD"), self.base)
        self.assertEqual(self.source.read_text(), "durable = False\n")
        self.assertTrue(self.git.clean(self.target))
        self.assertIn("+durable = True", (self.history.path / "diff-1-implementation.patch").read_text())
        verification = json.loads((self.history.path / "verification-1.json").read_text())
        self.assertEqual(verification[0]["exit_code"], 0)
        adapter, prompt = self.codex.call_args.args
        self.assertEqual(adapter.root, worktree / "src")
        self.assertEqual(adapter.schema, ROOT / "review.schema.json")
        self.assertIn("Preserve the public queue interfaces.", prompt)
        self.assertIn("exit_code", prompt)
        self.assertIn("+durable = True", prompt)

    def test_revision_performs_verification_again(self):
        self.codex.side_effect = [verdict("REVISION_REQUIRED"), verdict()]
        outcome = self.run_project(cycles=2)
        self.assertEqual(outcome["outcome"], "approved")
        self.assertEqual(outcome["invocations"], 4)
        self.assertIn(FINDING["recommended_correction"], self.agy.call_args_list[1].args[1])
        self.assertTrue((self.history.path / "verification-2.json").exists())

    def test_develop_invocation_limit(self):
        self.codex.return_value = verdict("REVISION_REQUIRED")
        outcome = self.run_project(cycles=2)
        self.assertEqual(outcome["outcome"], "review_cycle_limit")
        self.assertEqual(outcome["invocations"], 4)

    def test_audit_read_only_one_call_compares_requested_base(self):
        self.source.write_text("durable = True\n")
        self.git.run(self.target, "add", "--", "src/queue.py")
        self.git.run(self.target, "-c", "user.name=AgentBridge Test", "-c", "user.email=fixture@example.invalid",
                     "commit", "-m", "Change for audit")
        self.codex.return_value = verdict("REVISION_REQUIRED")
        outcome = self.run_project("audit", base_ref=self.base, cycles=2)
        self.assertEqual(outcome["outcome"], "audit_findings")
        self.assertEqual(outcome["invocations"], 1)
        self.agy.assert_not_called()
        self.assertIn("+durable = True", self.codex.call_args.args[1])
        self.assertFalse((self.temp / "worktrees").exists())
        self.assertTrue(self.git.clean(self.target))

    def test_failed_verification_never_approves(self):
        self.entry["verification"][0]["argv"] = [sys.executable, "-c", "raise SystemExit(5)"]
        outcome = self.run_project(cycles=2)
        self.assertEqual(outcome["error"]["kind"], "verification_failed")
        self.assertTrue(Path(outcome["worktree"]).is_dir())
        self.codex.assert_not_called()

    def test_verification_cannot_change_reviewed_snapshot(self):
        self.entry["verification"][0]["argv"] = [
            sys.executable, "-c", "from pathlib import Path; Path('queue.py').write_text('changed')",
        ]
        outcome = self.run_project()
        self.assertEqual(outcome["error"]["kind"], "verification_changed_files")
        self.codex.assert_not_called()

    def test_unauthorized_ignored_file_is_detected(self):
        def change(adapter, prompt):
            (adapter.root.parent / "private.cache").write_text("unauthorized")
            return self.implement(adapter, prompt)

        self.agy.side_effect = change
        outcome = self.run_project()
        self.assertEqual(outcome["error"]["kind"], "out_of_scope")
        inventory = json.loads((self.history.path / "changes-1-implementation.json").read_text())
        self.assertIn({"path": "private.cache", "kinds": ["untracked"], "allowed": False}, inventory)
        self.codex.assert_not_called()

    def test_authorized_untracked_file_is_in_complete_diff(self):
        def change(adapter, prompt):
            (adapter.root / "new file.py").write_text("new_file = True\n")
            return self.implement(adapter, prompt)

        self.agy.side_effect = change
        outcome = self.run_project()
        self.assertEqual(outcome["outcome"], "approved")
        self.assertIn("+new_file = True", self.codex.call_args.args[1])

    def test_hard_link_is_rejected_before_review(self):
        def change(adapter, prompt):
            os.link(self.source, adapter.root / "alias.py")
            return self.implement(adapter, prompt)

        self.agy.side_effect = change
        outcome = self.run_project()
        self.assertEqual(outcome["error"]["kind"], "unsafe_filesystem")
        self.codex.assert_not_called()

    def test_review_cannot_approve_a_mutated_worktree(self):
        def mutate_during_review(adapter, prompt):
            (adapter.root / "queue.py").write_text("durable = False\n")
            return verdict()

        self.codex.side_effect = mutate_during_review
        outcome = self.run_project()
        self.assertEqual(outcome["error"]["kind"], "review_changed_files")
        self.assertIsNone(outcome["final_verdict"])

    def test_project_model_defaults_and_cli_override(self):
        self.entry.update(antigravity_model="gemini-4-hydrogen-low", codex_model="gpt-6.2-sol",
                          codex_reasoning_effort="low")
        project = self.project()
        args = argparse.Namespace(config=ROOT / "config.json", codex_reasoning_effort="high")
        effective = config_from(args, project)
        self.assertEqual(effective.antigravity_model, "gemini-4-hydrogen-low")
        self.assertEqual(effective.codex_reasoning_effort, "high")

    def test_concurrent_runs_rejected_by_common_git_lock(self):
        outer = self.engineering()
        second_history = History(self.temp / "history")
        inner = self.engineering(history=second_history)
        with outer.session():
            result = workflow("Second run", self.config, second_history, engineering=inner)
            self.assertEqual(result["error"]["kind"], "repository_locked")
        self.assertFalse((self.target / ".git" / "agentbridge-develop.lock").exists())
        self.agy.assert_not_called()

    def test_interrupted_worktree_preserved_and_lock_released(self):
        def interrupt(adapter, prompt):
            self.implement(adapter, prompt)
            return Response(error={"kind": "cancelled", "message": "Interrupted"})

        self.agy.side_effect = interrupt
        outcome = self.run_project()
        self.assertEqual(outcome["error"]["kind"], "cancelled")
        self.assertIn("True", (Path(outcome["worktree"]) / "src" / "queue.py").read_text())
        self.assertFalse((self.target / ".git" / "agentbridge-develop.lock").exists())
        self.codex.assert_not_called()

    def test_dry_run_does_not_touch_git_state_or_start_agents(self):
        refs = self.git.run(self.target, "show-ref")
        index = (self.target / ".git" / "index").read_bytes()
        worktrees = self.git.run(self.target, "worktree", "list", "--porcelain")
        self.assertEqual(self.run_project(dry_run=True)["outcome"], "dry_run")
        self.assertEqual(self.git.run(self.target, "show-ref"), refs)
        self.assertEqual(self.git.run(self.target, "worktree", "list", "--porcelain"), worktrees)
        self.assertEqual((self.target / ".git" / "index").read_bytes(), index)
        self.assertFalse((self.temp / "worktrees").exists())
        self.agy.assert_not_called()
        self.codex.assert_not_called()


if __name__ == "__main__":
    unittest.main()
