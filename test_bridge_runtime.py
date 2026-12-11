"""Offline Windows integration of host orchestration and isolated fixture executables."""

import argparse
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from agentbridge import ROOT, History, resolve_config
from bridge_adapters import CANCEL_REQUESTED
from bridge_autonomous import AutonomousSession, prepare_autonomous
from bridge_projects import EngineeringRun, Git, Project, ProjectError, find_git
from bridge_runtime import AppContainerBackend, execute_isolated, isolated_checkout
from bridge_snapshots import collect, manifest, snapshot_path, unique_names
from isolation_auth import auth_profile, provider_home
from isolation_probe import Windows, icacls, isolated_environment, stage_runtime
from test_autonomous import AUTHORITY, CATALOG, item, plan


class SnapshotTests(unittest.TestCase):
    def test_paths_manifest_bounds_and_hardlinks(self):
        for name in ("../escape", "a/../b", "file:ads", "NUL.txt", "folder/.git", "PROJEC~1/test", ".env"):
            with self.subTest(name=name), self.assertRaises(ProjectError):
                snapshot_path(name)
        with self.assertRaises(ProjectError):
            unique_names({"Foo/a.txt", "foo/b.txt"})
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "z.txt").write_bytes(b"z")
            (root / "a.txt").write_bytes(b"a")
            self.assertEqual([row["path"] for row in manifest(collect(root))], ["a.txt", "z.txt"])
            with patch("bridge_snapshots.MAX_TOTAL", 1), self.assertRaises(ProjectError):
                collect(root)
            os.link(root / "z.txt", root / "alias.txt")
            with self.assertRaises(ProjectError):
                collect(root)


class FixtureRuntime(AppContainerBackend):
    def __init__(self, test, plan_data):
        self.test = test
        self.plan = plan_data

    def require_ready(self):
        pass  # Offline fixture transport has no provider access or credentials.

    def discover_models(self, config, root):
        return CATALOG

    def call(self, provider, adapter, prompt, engineering):
        journal = json.loads((engineering.history.path / "session.json").read_text(encoding="utf-8"))
        self.test.assertEqual(journal["calls"][-1]["status"], "started")
        if provider == "antigravity":
            command = (
                "import json,sys; from pathlib import Path\n"
                "assert not Path('.git').exists()\n"
                "for name in json.load(sys.stdin):\n"
                "    path = Path(name)\n"
                "    if path.name == 'remove.txt': path.unlink()\n"
                "    else: path.write_text('updated\\n')\n"
                "print(json.dumps({'status':'SUCCESS','response':'Edited snapshot files.'}))\n"
            )
            def transport(argv, cwd, timeout, stdin):
                self.test.assertIn("--sandbox", argv)
                self.test.assertIn("accept-edits", argv)
                return self.run_snapshot(
                    engineering, lambda python: [str(python), "-I", "-B", "-c", command], 20,
                    stdin=json.dumps(sorted(engineering.task_paths)).encode(), write=True)
        else:
            if adapter.schema.name == "manager-plan.schema.json":
                message = self.plan
            elif adapter.schema.name == "manager-assessment.schema.json":
                message = {"verdict": "COMPLETE", "summary": "Verified fixture.", "criteria_met": ["A1", "A2"],
                           "blockers": [], "recommendations": []}
            else:
                message = {"verdict": "APPROVE", "summary": "Reviewed fixture diff.", "findings": []}
            lines = "\n".join(map(json.dumps, [
                {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(message)}},
                {"type": "turn.completed"},
            ]))
            def transport(argv, cwd, timeout, stdin):
                self.test.assertIn("read-only", argv)
                self.test.assertIn("shell_tool", argv)
                with isolated_checkout({}, ()) as (windows, sid, package, python, source, env):
                    return execute_isolated(
                        windows, [str(python), "-I", "-B", "-c", "import sys; print(sys.stdin.read())"],
                        source, env, sid, package, 20, stdin=lines.encode())
        response = adapter.run(prompt, transport=transport)
        self.test.assertIsNone(response.error)
        self.test.assertEqual(response.exit_code, 0)
        return response


@unittest.skipUnless(os.name == "nt", "requires Windows AppContainer")
class WindowsRuntimeTests(unittest.TestCase):
    def fixture(self):
        folder = ROOT / "runs"
        folder.mkdir(exist_ok=True)
        root = Path(self.enterContext(TemporaryDirectory(dir=folder)))
        target = root / "disposable-projects" / "fixture"
        (target / "nested").mkdir(parents=True)
        (target / "nested" / "remove.txt").write_text("remove\n")
        (target / "nested" / "change.txt").write_text("before\n")
        (target / "verify.py").write_text(
            "from pathlib import Path\n"
            "assert Path('nested/change.txt').read_text() == 'updated\\n'\n"
            "assert not Path('nested/remove.txt').exists()\n"
            "assert not Path('.git').exists()\n"
        )
        git = Git(find_git())
        git.run(target, "init", "-b", "main")
        git.run(target, "add", "--", ".")
        git.run(target, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Fixture")
        project = Project.from_dict("fixture", {
            "repository": str(target), "working_directories": ["."], "allowed_paths": ["nested/", "verify.py"],
            "verification": [{"argv": [sys.executable, "-B", "verify.py"]}],
            "instructions": "Validate the disposable files.",
        }, "autonomous")
        history = History(root / "runs")
        engineering = EngineeringRun(project, "autonomous", git, history, root / "worktrees")
        return root, target, git, history, engineering

    def test_engine_checkpoints_dependencies_and_reservations_through_isolated_processes(self):
        root, target, git, history, engineering = self.fixture()
        first = item("update", "nested/change.txt", "A1") | {"paths": ["nested/change.txt", "nested/remove.txt"]}
        second = item("add", "nested/add.txt", "A2", ["update"])
        criteria = ["Update and remove fixtures.", "Add the next fixture."]
        policy = prepare_autonomous(root, engineering.project, "Update the fixture", criteria,
                                    AUTHORITY | {"max_invocations": 6})
        config = resolve_config(json.loads((ROOT / "config.json").read_text()), argparse.Namespace())
        pinned = git.text(target, "rev-parse", "HEAD")
        with redirect_stdout(io.StringIO()):
            result = AutonomousSession(root, engineering, config, "Update the fixture", criteria, policy,
                                       runtime=FixtureRuntime(self, plan(second, first))).run()
        self.assertEqual(result["outcome"], "objective_completed", result)
        self.assertEqual(result["invocations"], 6)
        self.assertEqual(result["remaining_invocations"], 0)
        journal = json.loads((history.path / "session.json").read_text(encoding="utf-8"))
        self.assertEqual([row["role"] for row in journal["calls"]],
                         ["manager", "engineer", "reviewer", "engineer", "reviewer", "manager"])
        self.assertEqual(journal["tasks"]["add"]["baseline"], journal["tasks"]["update"]["checkpoint"])
        self.assertEqual(git.text(target, "rev-parse", "HEAD"), pinned)
        self.assertTrue(git.clean(target))
        self.assertFalse((engineering.root / "nested/remove.txt").exists())
        self.assertEqual((engineering.root / "nested/add.txt").read_text(), "updated\n")

    def test_unauthorized_snapshot_changes_do_not_reach_host(self):
        _, _, _, _, engineering = self.fixture()
        runtime = AppContainerBackend()
        with engineering.session():
            engineering.task_paths = {"nested/change.txt"}
            source = ("from pathlib import Path; Path('nested/change.txt').write_text('edited'); "
                      "Path('nested/unauthorized.txt').write_text('outside task'); "
                      "Path('verify.py').write_text('modified verifier')")
            with self.assertRaises(ProjectError) as failure:
                runtime.run_snapshot(engineering, lambda python: [str(python), "-c", source], 20, write=True)
            self.assertEqual(failure.exception.kind, "out_of_scope")
            self.assertEqual((engineering.root / "nested/change.txt").read_text(), "before\n")
            self.assertFalse((engineering.root / "nested/unauthorized.txt").exists())

    def test_job_cancels_running_process_and_descendant(self):
        with isolated_checkout({}, (), writable=True) as (windows, sid, package, python, source, env):
            rejected, _, _ = execute_isolated(
                windows, [str(python), "-c", "from pathlib import Path; Path('wrong-token').touch()"],
                source, env, sid, "S-1-15-2-1", 15)
            self.assertEqual(rejected.error["kind"], "execution_failed")
            self.assertFalse((source / "wrong-token").exists())
            child = "from pathlib import Path; import time; Path('started').touch(); time.sleep(1); Path('escaped').touch()"
            parent = "import subprocess,sys,time; subprocess.Popen([sys.executable, '-c', sys.argv[1]]); time.sleep(20)"
            token = CANCEL_REQUESTED.set((source / "started").exists)
            try:
                result, _, _ = execute_isolated(windows, [str(python), "-c", parent, child], source, env,
                                                sid, package, 15)
            finally:
                CANCEL_REQUESTED.reset(token)
            self.assertEqual(result.error["kind"], "cancelled")
            self.assertTrue((source / "started").exists())
            self.assertFalse((source / "escaped").exists())

    def test_provider_child_can_read_own_home_but_verifier_cannot(self):
        windows = Windows()
        name = f"AgentBridge.RuntimeTest.{uuid4().hex}"
        self.addCleanup(windows.DeleteAppContainerProfile, name)
        with auth_profile(windows, name) as (sid, package, state), TemporaryDirectory() as temp:
            home = provider_home(state)
            marker = home / "credential-fixture"
            marker.write_bytes(b"synthetic")
            root = Path(temp)
            python, _ = stage_runtime(root)
            icacls(root, "/grant", f"*{package}:(RX)")
            icacls(python.parent, "/grant", f"*{package}:(OI)(CI)(RX)")
            child = "from pathlib import Path; import sys; assert Path(sys.argv[1]).read_bytes() == b'synthetic'"
            parent = "import subprocess,sys; sys.exit(subprocess.call([sys.executable, '-c', *sys.argv[1:]]))"
            result, _, error = execute_isolated(
                windows, [str(python), "-c", parent, child, str(marker)], home, isolated_environment(home, home),
                sid, package, 20)
            self.assertEqual(result.exit_code, 0, error)
            self.assertIsNone(result.error)
            with isolated_checkout({}, ()) as (verifier, verify_sid, verify_package, executable, source, env):
                attempt = ("from pathlib import Path\nimport sys\n"
                           "try: Path(sys.argv[1]).read_bytes()\n"
                           "except PermissionError: pass\n"
                           "else: raise AssertionError('Provider home was readable')\n")
                result, _, error = execute_isolated(verifier, [str(executable), "-c", attempt, str(marker)],
                                                    source, env, verify_sid, verify_package, 20)
                self.assertEqual(result.exit_code, 0, error)
                self.assertIsNone(result.error)
