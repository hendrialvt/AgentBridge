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
from bridge_adapters import AntigravityAdapter, CANCEL_REQUESTED, Response, run_process
from bridge_autonomous import AutonomousSession, next_task, prepare_autonomous
from bridge_backend import select_backend, validate_execution
from bridge_native import NativeCLIBackend
from bridge_projects import EngineeringRun, Git, Project, ProjectError, find_git
from bridge_runtime import AppContainerBackend, MAX_STREAM, execute_isolated, isolated_checkout
from bridge_snapshots import collect, manifest, snapshot_path, unique_names
from isolation_auth import auth_profile, provider_home
from isolation_probe import Windows, icacls, isolated_environment, stage_runtime
from test_autonomous import AUTHORITY, CATALOG, item, plan


class SnapshotTests(unittest.TestCase):
    def test_backend_selection_and_policy_versions_fail_closed(self):
        self.assertIsInstance(select_backend(), AppContainerBackend)
        runtime = select_backend("native-cli")
        self.assertIsInstance(runtime, NativeCLIBackend)
        with self.assertRaisesRegex(ProjectError, "owner acceptance"):
            runtime.require_ready()
        with self.assertRaises(ValueError):
            select_backend("other")
        with self.assertRaises(ValueError):
            validate_execution({"backend": "native-cli", "policy": "native-cli-v0"})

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


class NativeFixture(NativeCLIBackend):
    def require_ready(self):
        pass  # The test replaces every provider launch with a local fixture.

    def discover_models(self, config, root):
        return CATALOG


class BoundedTransportTests(unittest.TestCase):
    def test_accepts_exact_stream_limits_and_delivers_stdin(self):
        with TemporaryDirectory() as folder:
            result, stdout, stderr = run_process(
                [sys.executable, "-c", "import sys; data=sys.stdin.buffer.read(); "
                 "sys.stdout.buffer.write(data); sys.stderr.buffer.write(data)"],
                folder, 10, b"x" * 65536, output_limit=65536)
        self.assertIsNone(result.error)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(stdout, b"x" * 65536)
        self.assertEqual(stderr, stdout)

    def test_stops_on_either_stream_limit_while_process_is_running(self):
        with TemporaryDirectory() as folder:
            for stream in ("stdout", "stderr"):
                with self.subTest(stream=stream):
                    result, stdout, stderr = run_process(
                        [sys.executable, "-c", "import sys,time; stream=getattr(sys,sys.argv[1]).buffer; "
                         "stream.write(b'x'*65537); stream.flush(); time.sleep(30)", stream],
                        folder, 10, output_limit=65536)
                    self.assertEqual(result.error["kind"], "execution_failed")
                    self.assertIn("exceeded", result.error["message"])
                    self.assertIsNotNone(result.exit_code)
                    self.assertEqual((stdout, stderr), (b"", b""))

    def test_timeout_stops_running_process(self):
        with TemporaryDirectory() as folder:
            result, stdout, stderr = run_process(
                [sys.executable, "-c", "import time; print('partial',flush=True); time.sleep(30)"],
                folder, 1, output_limit=65536)
        self.assertEqual(result.error["kind"], "timeout")
        self.assertIsNotNone(result.exit_code)
        self.assertEqual((stdout, stderr), (b"", b""))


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

    def test_native_backend_runs_existing_controller_and_binds_recovery(self):
        root, target, git, history, engineering = self.fixture()
        first = item("update", "nested/change.txt", "A1") | {"paths": ["nested/change.txt", "nested/remove.txt"]}
        second = item("add", "nested/add.txt", "A2", ["update"])
        criteria = ["Update and remove fixtures.", "Add the next fixture."]
        policy = prepare_autonomous(root, engineering.project, "Update the fixture", criteria,
                                    AUTHORITY | {"max_invocations": 6})
        config = resolve_config(json.loads((ROOT / "config.json").read_text()), argparse.Namespace())
        pinned = git.text(target, "rev-parse", "HEAD")
        roles = []

        def fixture(command, cwd, timeout, stdin, env, *, output_limit):
            entry = json.loads((history.path / "session.json").read_text(encoding="utf-8"))["calls"][-1]
            self.assertEqual(entry["status"], "started")
            roles.append(entry["role"])
            self.assertFalse((cwd / ".git").exists())
            self.assertFalse(cwd.is_relative_to(engineering.root))
            self.assertFalse(cwd.is_relative_to(history.path))
            self.assertEqual(output_limit, MAX_STREAM)
            script = "import sys; from pathlib import Path; "
            if entry["provider"] == "antigravity":
                self.assertIn("--sandbox", command)
                self.assertIn("accept-edits", command)
                settings = json.loads(next(flag.split("=", 1)[1] for flag in command if flag.startswith("--settings=")))
                self.assertTrue(settings["enableTerminalSandbox"])
                self.assertEqual(settings["toolPermission"], "proceed-in-sandbox")
                self.assertNotIn("allow", settings["permissions"])
                if entry["task"] == "update":
                    script += "Path('nested/change.txt').write_text('updated\\n'); Path('nested/remove.txt').unlink(); "
                else:
                    script += "Path('nested/add.txt').write_text('updated\\n'); "
                output = json.dumps({"status": "SUCCESS", "response": "Native fixture edits."})
            else:
                self.assertIn("read-only", command)
                self.assertIn('approval_policy="never"', command)
                self.assertIn('windows.sandbox="mxc"', command)
                self.assertIn("--skip-git-repo-check", command)
                self.assertEqual(list(cwd.iterdir()), [])
                schema = Path(command[command.index("--output-schema") + 1])
                self.assertEqual(schema.parent, cwd.parent)
                if entry["purpose"] == "plan":
                    value = plan(second, first)
                elif entry["purpose"] == "assessment":
                    value = {"verdict": "COMPLETE", "summary": "Verified fixture.", "criteria_met": ["A1", "A2"],
                             "blockers": [], "recommendations": []}
                else:
                    value = {"verdict": "APPROVE", "summary": "Reviewed fixture.", "findings": []}
                output = "\n".join(map(json.dumps, [
                    {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(value)}},
                    {"type": "turn.completed"},
                ]))
            return run_process([sys.executable, "-c", script + "sys.stdout.buffer.write(sys.stdin.buffer.read())"],
                               cwd, 10, output.encode(), env, output_limit=output_limit)

        def pause_after_checkpoint(tasks, states):
            if len(roles) == 3 and states["update"] == "completed":
                raise KeyboardInterrupt
            return next_task(tasks, states)

        with patch("bridge_native.run_process", side_effect=fixture), redirect_stdout(io.StringIO()):
            session = AutonomousSession(root, engineering, config, "Update the fixture", criteria, policy,
                                        runtime=NativeFixture())
            with patch("bridge_autonomous.next_task", side_effect=pause_after_checkpoint):
                paused = session.run()
            self.assertEqual(paused["error"]["kind"], "cancelled")
            self.assertEqual(paused["remaining_invocations"], 3)
            first_checkpoint, = session.state["checkpoints"]
            other = AutonomousSession(root, engineering, config, "Update the fixture", criteria, policy,
                                      runtime=FixtureRuntime(self, {}))
            with self.assertRaises(ProjectError) as error:
                other.run(resume=True)
            self.assertEqual(error.exception.kind, "resume_policy")
            session = AutonomousSession(root, engineering, config, "Update the fixture", criteria, policy,
                                        runtime=NativeFixture())
            result = session.run(resume=True)
        self.assertEqual(result["outcome"], "objective_completed", result)
        self.assertEqual(result["remaining_invocations"], 0)
        self.assertEqual(result["execution"], {"backend": "native-cli", "policy": "native-cli-v1"})
        self.assertEqual(roles, ["manager", "engineer", "reviewer", "engineer", "reviewer", "manager"])
        self.assertEqual(len(session.state["checkpoints"]), 2)
        self.assertEqual(session.state["checkpoints"][0], first_checkpoint)
        self.assertEqual(git.text(target, "rev-parse", "HEAD"), pinned)
        self.assertTrue(git.clean(target))

    def test_native_cancel_and_untrusted_replies_do_not_import_edits(self):
        _, _, _, _, engineering = self.fixture()
        config = resolve_config(json.loads((ROOT / "config.json").read_text()), argparse.Namespace())
        runtime = NativeFixture()
        success = b'{"status":"SUCCESS","response":"Edited fixture."}'
        with engineering.session(), redirect_stdout(io.StringIO()):
            engineering.task_paths = {"nested/change.txt"}
            adapter = AntigravityAdapter(config, engineering.cwd, implement=True)
            ready_file = None

            def cancel_process(command, cwd, timeout, stdin, env, *, output_limit):
                nonlocal ready_file
                ready_file = cwd / "started"
                text = ("from pathlib import Path; import time; Path('nested/change.txt').write_text('changed'); "
                        "Path('started').touch(); time.sleep(20)")
                return run_process([sys.executable, "-c", text], cwd, 10, env=env, output_limit=output_limit)

            token = CANCEL_REQUESTED.set(lambda: ready_file is not None and ready_file.exists())
            try:
                with patch("bridge_native.run_process", side_effect=cancel_process):
                    result = runtime.call("antigravity", adapter, "Fixture", engineering)
                self.assertEqual(result.error["kind"], "cancelled")
            finally:
                CANCEL_REQUESTED.reset(token)

            for output, diagnostics, expected in ((b"malformed", b"", "malformed_output"),
                                                   (success, b"outside permission required", "execution_failed")):
                def conflicting_reply(command, cwd, timeout, stdin, env, *, output_limit):
                    (cwd / "nested/change.txt").write_text("changed")
                    return Response(exit_code=0), output, diagnostics

                with patch("bridge_native.run_process", side_effect=conflicting_reply):
                    result = runtime.call("antigravity", adapter, "Fixture", engineering)
                self.assertEqual(result.error["kind"], expected)
            self.assertEqual((engineering.root / "nested/change.txt").read_text(), "before\n")

            def oversized_reply(command, cwd, timeout, stdin, env, *, output_limit):
                script = ("import sys; from pathlib import Path; Path('nested/change.txt').write_text('changed'); "
                          "print('x'*int(sys.argv[1]))")
                return run_process([sys.executable, "-c", script, str(output_limit)], cwd, 10,
                                   env=env, output_limit=output_limit)

            with patch("bridge_native.run_process", side_effect=oversized_reply):
                result = runtime.call("antigravity", adapter, "Fixture", engineering)
            self.assertIn("exceeded", result.error["message"])
            self.assertEqual((engineering.root / "nested/change.txt").read_text(), "before\n")

            def outside_edit(command, cwd, timeout, stdin, env, *, output_limit):
                (cwd / "verify.py").write_text("modified verifier")
                return Response(exit_code=0), success, b""

            with patch("bridge_native.run_process", side_effect=outside_edit), self.assertRaises(ProjectError) as error:
                runtime.call("antigravity", adapter, "Fixture", engineering)
            self.assertEqual(error.exception.kind, "out_of_scope")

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
