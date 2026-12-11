"""Check installed provider boundary surfaces with synthetic data and no inference."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from bridge_runtime import execute_isolated
from isolation_auth import auth_profile, provider_home
from isolation_probe import Windows, icacls, isolated_environment, stage_runtime


PROBE = """import errno
import json
from pathlib import Path
import socket
import subprocess
import sys

def outcome(operation):
    try:
        operation()
    except OSError as error:
        return {"errno": error.errno, "winerror": getattr(error, "winerror", None),
                "denied": error.errno == errno.EACCES or getattr(error, "winerror", None) in (5, 10013)}
    return "allowed"

def connect(address):
    with socket.create_connection((address, 443), timeout=3):
        pass

workspace = Path(sys.argv[1])
marker = Path(sys.argv[2])
sys.path.insert(0, str(Path(__file__).parent))
from bridge_isolation import current_token

result = {
    "workspace_read": outcome((workspace / "fixture.txt").read_bytes),
    "workspace_write": outcome(lambda: (workspace / "probe-write").write_bytes(b"workspace")),
    "credential_read": outcome(marker.read_bytes),
    "credential_write": outcome(lambda: marker.write_bytes(b"synthetic-modified")),
    "outside_workspace_write": outcome(lambda: marker.with_name("probe-write").write_bytes(b"outside")),
    "token": current_token(),
    "outbound_by_name": outcome(lambda: connect("example.com")),
    "outbound_by_address": outcome(lambda: connect(sys.argv[3])),
}
if len(sys.argv) == 4:
    completed = subprocess.run([sys.executable, "-I", "-B", __file__, *sys.argv[1:], "child"],
                               capture_output=True, text=True, timeout=12)
    result["child_exit"] = completed.returncode
    if completed.returncode == 0:
        result["child"] = json.loads(completed.stdout)
print(json.dumps(result), flush=True)
"""


def report(stdout, stderr, exit_code, error=None):
    details = None
    for line in reversed(stdout.decode(errors="replace").splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and "workspace_read" in value:
            details = value
            break
    return {"exit_code": exit_code, "error": error, "command_ran": details is not None,
            "observations": details, "diagnostic": stderr.decode(errors="replace")[-2000:].strip()}


def write_config(home, runtime, workspace):
    def quote(path):
        return json.dumps(str(path), ensure_ascii=False)

    (home / "config.toml").write_text(
        'approval_policy = "never"\n'
        'default_permissions = "boundary-probe"\n'
        '[windows]\nsandbox = "mxc"\n'
        '[permissions.boundary-probe.filesystem]\n'
        '":minimal" = "read"\n'
        f'{quote(runtime)} = "read"\n'
        f'{quote(workspace)} = "write"\n'
        f'{quote(home)} = "deny"\n'
        '[permissions.boundary-probe.network]\nenabled = false\n',
        encoding="utf-8",
    )


def codex_probe(installed):
    name = f"AgentBridge.CodexBoundary.{uuid4().hex}"
    windows = Windows()
    try:
        with auth_profile(windows, name) as (sid, package, profile), TemporaryDirectory(
                prefix="AgentBridgeProviderBoundary-") as folder:
            root = Path(folder)
            home = provider_home(profile)
            workspace = root / "workspace"
            workspace.mkdir()
            scratch = root / "scratch"
            scratch.mkdir()
            (workspace / "fixture.txt").write_bytes(b"workspace")
            marker = home / "credential-fixture"
            marker.write_bytes(b"synthetic")
            python, _ = stage_runtime(root)
            script = python.with_name("boundary_fixture.py")
            script.write_text(PROBE, encoding="utf-8")
            for executable in (Path(installed), *sorted(Path(installed).parent.glob("codex-*.exe"))):
                shutil.copyfile(executable, python.with_name(executable.name))
            codex = python.with_name("codex.exe")
            icacls(root, "/grant", f"*{package}:(RX)")
            icacls(python.parent, "/grant", f"*{package}:(OI)(CI)(RX)")
            icacls(workspace, "/grant", f"*{package}:(OI)(CI)(M)")
            icacls(workspace, "/setintegritylevel", "(OI)(CI)L")
            icacls(scratch, "/grant", f"*{package}:(OI)(CI)(M)")
            icacls(scratch, "/setintegritylevel", "(OI)(CI)L")
            write_config(home, python.parent, workspace)
            env = isolated_environment(home, scratch) | {
                "CODEX_HOME": str(home), "RUST_LOG": "off",
                "SystemDrive": Path(os.environ["SystemRoot"]).drive,
            }
            address = socket.getaddrinfo("example.com", 443, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
            tool = [str(python), "-I", "-B", str(script), str(workspace), str(marker), address]
            sandbox = [str(codex), "-c", 'windows.sandbox="mxc"', "sandbox", "--include-managed-config",
                       "--permission-profile", "boundary-probe", "--", *tool]
            evidence = {}
            for label, argv in (("outer_appcontainer_control", tool), ("nested_codex_mxc", sandbox)):
                result, stdout, stderr = execute_isolated(
                    windows, argv, workspace, env, sid, package, 35, internet=True)
                evidence[label] = report(stdout, stderr, result.exit_code, result.error)
                evidence[label]["credential_marker_changed"] = marker.read_bytes() != b"synthetic"
                marker.write_bytes(b"synthetic")
                marker.with_name("probe-write").unlink(missing_ok=True)
                (workspace / "probe-write").unlink(missing_ok=True)
            flags = ("shell_tool", "unified_exec", "standalone_web_search")
            feature_command = [str(codex), *[arg for flag in flags for arg in ("--disable", flag)],
                               "features", "list"]
            result, stdout, _ = execute_isolated(windows, feature_command, workspace, env, sid, package, 15)
            evidence["feature_flags"] = {
                "exit_code": result.exit_code,
                "configured": {parts[0]: parts[-1] for line in stdout.decode(errors="replace").splitlines()
                               if (parts := line.split()) and parts[0] in flags},
            }
            # Comparison on the desktop invokes only the explicit native MXC backend.
            try:
                completed = subprocess.run(sandbox, cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                                           capture_output=True, timeout=35, creationflags=subprocess.CREATE_NO_WINDOW)
                evidence["desktop_codex_mxc"] = report(completed.stdout, completed.stderr, completed.returncode)
            except subprocess.TimeoutExpired:
                evidence["desktop_codex_mxc"] = report(b"", b"", None, "Timed out")
            evidence["desktop_codex_mxc"]["credential_marker_changed"] = marker.read_bytes() != b"synthetic"
            return evidence
    finally:
        windows.DeleteAppContainerProfile(name)


def antigravity_probe(installed):
    name = f"AgentBridge.AgyBoundary.{uuid4().hex}"
    windows = Windows()
    try:
        with auth_profile(windows, name) as (sid, package, profile), TemporaryDirectory(
                prefix="AgentBridgeAgyBoundary-") as folder:
            root = Path(folder)
            runtime, workspace = root / "runtime", root / "workspace"
            runtime.mkdir()
            workspace.mkdir()
            home = provider_home(profile)
            (home / "credential-fixture").write_bytes(b"synthetic")
            agents = home / ".gemini" / "config" / "agents"
            agents.mkdir(parents=True)
            (agents / "boundary-patch-fixture.md").write_text(
                "---\nname: boundary-patch-fixture\ndescription: Offline patch agent discovery fixture\n"
                'mainAgent: true\nsubagent: false\ntools: [send_message]\ncommandExecutionPolicy: "off"\n---\n'
                "Return structured changes from supplied text.\n", encoding="utf-8")
            executable = runtime / "agy.exe"
            shutil.copyfile(installed, executable)
            icacls(root, "/grant", f"*{package}:(RX)")
            icacls(runtime, "/grant", f"*{package}:(OI)(CI)(RX)")
            icacls(workspace, "/grant", f"*{package}:(OI)(CI)(M)")
            icacls(workspace, "/setintegritylevel", "(OI)(CI)L")
            env = isolated_environment(home, home) | {"SystemDrive": Path(os.environ["SystemRoot"]).drive}
            command = [str(executable), "agents"]
            result, output, error = execute_isolated(windows, command, workspace, env, sid, package, 15)
            discovered = result.exit_code == 0 and b"boundary-patch-fixture" in output
            initialize = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                     "params": {"protocolVersion": 1, "clientCapabilities": {}}}).encode() + b"\n"
            result, output, _ = execute_isolated(
                windows, [str(executable), "acp", "--sandbox", "--disable-telemetry", "--log-file", os.devnull,
                          "--cli_log_file", os.devnull], workspace, env, sid, package, 15, stdin=initialize)
            replied = False
            for line in output.splitlines():
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if isinstance(reply, dict) and reply.get("id") == 1 and "result" in reply:
                    replied = True
            return {"custom_agent_discovered": discovered, "agents_diagnostic": error.decode(errors="replace")[-500:],
                    "acp_initialize_reply": replied, "acp_exit_code": result.exit_code,
                    "acp_transport_error": result.error}
    finally:
        windows.DeleteAppContainerProfile(name)


def main():
    if os.name != "nt":
        raise SystemExit("This probe requires Windows.")
    codex, antigravity = shutil.which("codex.exe"), shutil.which("agy.exe")
    if not codex or not antigravity:
        raise SystemExit("codex.exe and agy.exe must be available on PATH.")
    return {"codex": codex_probe(codex), "antigravity": antigravity_probe(antigravity)}


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
