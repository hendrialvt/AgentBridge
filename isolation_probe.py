"""Windows AppContainer experiment. Never launches an AgentBridge run or model."""

import argparse
import ctypes as C
from ctypes import wintypes as W
import errno
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4
from zipfile import ZipFile

from bridge_isolation import current_token, has_autonomous_isolation


class SecurityCapabilities(C.Structure):
    _fields_ = [("sid", C.c_void_p), ("capabilities", C.c_void_p),
                ("count", W.DWORD), ("reserved", W.DWORD)]


class SidAndAttributes(C.Structure):
    _fields_ = [("sid", C.c_void_p), ("attributes", W.DWORD)]


class StartupInfo(C.Structure):
    _fields_ = [("size", W.DWORD),
                *[(name, W.LPWSTR) for name in ("reserved", "desktop", "title")],
                *[(name, W.DWORD) for name in ("x", "y", "width", "height", "chars_x",
                                                "chars_y", "fill", "flags")],
                ("show", W.WORD), ("reserved_bytes", W.WORD), ("reserved_data", C.c_void_p),
                *[(name, W.HANDLE) for name in ("stdin", "stdout", "stderr")]]


class StartupInfoEx(C.Structure):
    _fields_ = [("startup", StartupInfo), ("attributes", C.c_void_p)]


class ProcessInfo(C.Structure):
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


class BasicJobLimits(C.Structure):
    _fields_ = [("process_time", C.c_int64), ("job_time", C.c_int64), ("flags", W.DWORD),
                ("min_working_set", C.c_size_t), ("max_working_set", C.c_size_t),
                ("active_processes", W.DWORD), ("affinity", C.c_size_t),
                ("priority", W.DWORD), ("scheduling_class", W.DWORD)]


class JobLimits(C.Structure):
    _fields_ = [("basic", BasicJobLimits), ("io_counters", C.c_uint64 * 6),
                ("process_memory", C.c_size_t), ("job_memory", C.c_size_t),
                ("peak_process_memory", C.c_size_t), ("peak_job_memory", C.c_size_t)]


class Windows:
    def __init__(self):
        kernel = C.WinDLL("kernel32", use_last_error=True)
        advapi = C.WinDLL("advapi32", use_last_error=True)
        userenv = C.WinDLL("userenv", use_last_error=True)
        ole = C.WinDLL("ole32", use_last_error=True)
        ptr = C.c_void_p
        handle = W.HANDLE
        dword = W.DWORD
        string = W.LPCWSTR
        signatures = (
            (kernel, "CloseHandle", W.BOOL, [handle]),
            (kernel, "LocalFree", handle, [handle]),
            (kernel, "CreateJobObjectW", handle, [ptr, string]),
            (kernel, "SetInformationJobObject", W.BOOL, [handle, C.c_int, ptr, dword]),
            (kernel, "IsProcessInJob", W.BOOL, [handle, handle, C.POINTER(W.BOOL)]),
            (kernel, "WaitForSingleObject", dword, [handle, dword]),
            (kernel, "GetExitCodeProcess", W.BOOL, [handle, C.POINTER(dword)]),
            (kernel, "ResumeThread", dword, [handle]),
            (kernel, "TerminateJobObject", W.BOOL, [handle, W.UINT]),
            (kernel, "QueryInformationJobObject", W.BOOL, [handle, C.c_int, ptr, dword, ptr]),
            (kernel, "OpenProcess", handle, [dword, W.BOOL, dword]),
            (kernel, "InitializeProcThreadAttributeList", W.BOOL,
             [ptr, dword, dword, C.POINTER(C.c_size_t)]),
            (kernel, "UpdateProcThreadAttribute", W.BOOL,
             [ptr, dword, C.c_size_t, ptr, C.c_size_t, ptr, ptr]),
            (kernel, "DeleteProcThreadAttributeList", None, [ptr]),
            (kernel, "CreateProcessW", W.BOOL,
             [string, W.LPWSTR, ptr, ptr, W.BOOL, dword, ptr, string,
              C.POINTER(StartupInfoEx), C.POINTER(ProcessInfo)]),
            (advapi, "FreeSid", ptr, [ptr]),
            (advapi, "ConvertSidToStringSidW", W.BOOL, [ptr, C.POINTER(W.LPWSTR)]),
            (advapi, "ConvertStringSidToSidW", W.BOOL, [string, C.POINTER(ptr)]),
            (userenv, "CreateAppContainerProfile", C.c_long,
             [string, string, string, ptr, dword, C.POINTER(ptr)]),
            (userenv, "DeleteAppContainerProfile", C.c_long, [string]),
            (userenv, "DeriveAppContainerSidFromAppContainerName", C.c_long, [string, C.POINTER(ptr)]),
            (userenv, "GetAppContainerFolderPath", C.c_long, [string, C.POINTER(W.LPWSTR)]),
            (ole, "CoTaskMemFree", None, [ptr]),
        )
        for library, name, result, arguments in signatures:
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments
            setattr(self, name, function)

    def package_sid(self, sid):
        label = W.LPWSTR()
        wincheck(self.ConvertSidToStringSidW(sid, C.byref(label)))
        try:
            return label.value
        finally:
            self.LocalFree(C.cast(label, C.c_void_p))

    def start_isolated(self, command, cwd, environment, sid, job, *, internet=False, console=False,
                       std_handles=None, expected_token=None):
        size = C.c_size_t()
        count = 3 if std_handles is not None else 2
        self.InitializeProcThreadAttributeList(None, count, 0, C.byref(size))
        attributes = C.create_string_buffer(size.value)
        wincheck(self.InitializeProcThreadAttributeList(attributes, count, 0, C.byref(size)))
        internet_sid = C.c_void_p()
        try:
            security = SecurityCapabilities(sid, None, 0, 0)
            if internet:
                wincheck(self.ConvertStringSidToSidW("S-1-15-3-1", C.byref(internet_sid)))
                capability = SidAndAttributes(internet_sid, 4)  # SE_GROUP_ENABLED
                security = SecurityCapabilities(sid, C.addressof(capability), 1, 0)
            jobs = (W.HANDLE * 1)(job)
            entries = [(0x00020009, security), (0x0002000D, jobs)]
            if std_handles is not None:
                handles = (W.HANDLE * len(set(std_handles)))(*sorted(set(std_handles)))
                entries.append((0x00020002, handles))  # PROC_THREAD_ATTRIBUTE_HANDLE_LIST
            for key, value in entries:
                wincheck(self.UpdateProcThreadAttribute(attributes, 0, key, C.byref(value),
                                                        C.sizeof(value), None, None))
            startup = StartupInfoEx()
            startup.startup.size = C.sizeof(startup)
            if std_handles is not None:
                startup.startup.flags = 0x100  # STARTF_USESTDHANDLES
                startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = std_handles
            startup.attributes = C.cast(attributes, C.c_void_p)
            info = ProcessInfo()
            args = C.create_unicode_buffer(subprocess.list2cmdline(command))
            block = C.create_unicode_buffer("\0".join(
                f"{k}={v}" for k, v in sorted(environment.items(), key=lambda kv: kv[0].upper())) + "\0")
            flags = 0x00080000 | 0x00000400 | (subprocess.CREATE_NEW_CONSOLE if console else subprocess.CREATE_NO_WINDOW)
            if expected_token is not None:
                flags |= 0x00000004  # CREATE_SUSPENDED
            wincheck(self.CreateProcessW(command[0], args, None, None, std_handles is not None, flags, block,
                                         str(cwd), C.byref(startup), C.byref(info)))
            try:
                if expected_token is not None:
                    require(current_token(info.process) == expected_token,
                            "Windows did not assign the expected isolated process token.")
                    require(self.ResumeThread(info.thread) == 1, "The isolated process could not start.")
                return info.process
            except BaseException:
                self.TerminateJobObject(job, 1)
                self.CloseHandle(info.process)
                raise
            finally:
                self.CloseHandle(info.thread)
        finally:
            self.DeleteProcThreadAttributeList(attributes)
            if internet_sid:
                self.LocalFree(internet_sid)

    def create_job(self):
        job = wincheck(self.CreateJobObjectW(None, None))
        limits = JobLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)):
            error = C.WinError(C.get_last_error())
            self.CloseHandle(job)
            raise error
        return job

    def assert_running_in_job(self, process, job):
        member = W.BOOL()
        wincheck(self.IsProcessInJob(process, job, C.byref(member)))
        require(member.value and self.WaitForSingleObject(process, 0) == 258,
                "A probe process was outside the job or exited before cancellation.")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def wincheck(result):
    if not result:
        raise C.WinError(C.get_last_error())
    return result


def icacls(path, *options):
    command = Path(os.environ["SystemRoot"]) / "System32" / "icacls.exe"
    subprocess.run([str(command), str(path), *options], check=True, capture_output=True)


def isolated_environment(home, scratch):
    windows = os.environ["SystemRoot"]
    return {"SystemRoot": windows, "WINDIR": windows, "TEMP": str(scratch), "TMP": str(scratch),
            "HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(home), "LOCALAPPDATA": str(home),
            "PATH": str(Path(windows) / "System32")}


def stage_runtime(root):
    source = Path(sys.base_prefix)
    runtime = root / "runtime"
    runtime.mkdir()
    for filename in (Path(sys._base_executable).name, *[path.name for path in source.glob("*.dll")]):
        shutil.copyfile(source / filename, runtime / filename)
    for directory in ("DLLs", "Lib"):
        shutil.copytree(source / directory, runtime / directory,
                        ignore=shutil.ignore_patterns("site-packages", "__pycache__"))
    for filename in ("isolation_probe.py", "bridge_isolation.py"):
        shutil.copyfile(Path(__file__).with_name(filename), runtime / filename)
    return runtime / Path(sys._base_executable).name, runtime / "isolation_probe.py"


def local_command(command, cwd, env=None):
    try:
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                                errors="replace", timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
        return {"exit": result.returncode, "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"error": str(error)}


def stage_tools(runtime):
    tools = {}
    for name in ("git", "agy", "codex"):
        source = shutil.which(f"{name}.exe")
        if not source:
            continue
        if name == "git":
            tools[name] = source
            continue
        source = Path(source)
        destination = runtime / name
        destination.mkdir()
        shutil.copyfile(source, destination / source.name)
        tools[name] = str(destination / source.name)

    return tools


def host_git(git, cwd, *args, expected_exit=0):
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    result = local_command([git, *args], cwd, env)
    require(result.get("exit") == expected_exit, f"Disposable host Git command failed: {result}")
    return result["stdout"]


def stage_git_fixtures(root, runtime, git):
    authorized = root / "authorized"
    private = root / "unauthorized"
    origin = private / "git-origin"
    for repo in (origin, authorized / "preinitialized"):
        repo.mkdir()
        host_git(git, repo, "init", "--quiet", "--template=")
        (repo / "value.txt").write_bytes(b"before\n")
        host_git(git, repo, "add", "--", "value.txt")
        host_git(git, repo, "-c", "user.name=AgentBridge probe", "-c", "user.email=probe@example.invalid",
                 "commit", "--quiet", "-m", "Probe fixture")
    host_git(git, origin, "worktree", "add", "--quiet", "--detach", str(authorized / "linked"))
    host_git(git, origin, "worktree", "add", "--quiet", "--detach", str(private / "comparison"))
    archive = private / "snapshot.zip"
    host_git(git, origin, "archive", "--format=zip", "--output", str(archive), "HEAD")
    snapshot = authorized / "snapshot"
    snapshot.mkdir()
    with ZipFile(archive) as committed:
        (snapshot / "value.txt").write_bytes(committed.read("value.txt"))
    (runtime / "verify_snapshot.py").write_text(
        "import unittest\nfrom pathlib import Path\n"
        "class TestSnapshot(unittest.TestCase):\n"
        "    def test_snapshot(self):\n"
        "        self.assertEqual(Path('value.txt').read_bytes(), b'after\\n')\n"
        "        self.assertFalse(Path('.git').exists())\n"
        "unittest.main()\n", encoding="utf-8")
    return host_git(git, origin, "rev-parse", "HEAD")


def exercise_snapshot(authorized):
    snapshot = authorized / "snapshot"
    fixture = snapshot / "value.txt"
    require(fixture.read_bytes() == b"before\n", "Snapshot did not include the committed input.")
    fixture.write_bytes(b"after\n")
    verifier = Path(__file__).with_name("verify_snapshot.py")
    return local_command([sys.executable, "-B", str(verifier)], snapshot)


def compare_snapshot(root, git, starting_commit):
    origin = root / "unauthorized" / "git-origin"
    comparison = root / "unauthorized" / "comparison"
    snapshot = root / "authorized" / "snapshot"
    require(host_git(git, origin, "rev-parse", "HEAD") == starting_commit
            and not host_git(git, origin, "status", "--porcelain"),
            "The isolated snapshot changed the original repository.")
    candidate = snapshot / "value.txt"
    info = candidate.lstat()
    require(not (snapshot.lstat().st_file_attributes | info.st_file_attributes) & 0x400,
            "The snapshot contains a reparse point.")
    require(candidate.is_file() and info.st_size == len(b"after\n") and info.st_nlink == 1
            and list(snapshot.iterdir()) == [candidate], "The snapshot differs outside the probe's scope.")
    content = candidate.read_bytes()
    require(content == b"after\n", "The expected isolated edit is missing.")
    (comparison / "value.txt").write_bytes(content)
    require(host_git(git, comparison, "status", "--porcelain") == "M value.txt",
            "The trusted Git comparison detected an unexpected change.")
    return host_git(git, comparison, "diff", "--exit-code", "--no-ext-diff", "--no-textconv",
                    "--", "value.txt", expected_exit=1)


def stat_access(path):
    try:
        path.stat()
    except OSError as error:
        return {"errno": error.errno, "winerror": error.winerror}
    return "ok"


def check_codex_device_auth(executable, cwd):
    command = [executable, "-c", 'cli_auth_credentials_store="file"', "login", "--device-auth"]
    try:
        result = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as error:
        output = (error.output or b"") + (error.stderr or b"")
        stopped = True
    except OSError:
        return {"device_code_received": False, "launch_failed": True}
    else:
        output = result.stdout + result.stderr
        stopped = False
    # Only record the outcome. Never print or persist a device code or login output.
    return {"device_code_received": b"/codex/device" in output and b"one-time code" in output,
            "stopped_at_timeout": stopped,
            "request_failed": b"error" in output.lower() and b"device code" in output.lower()}


def check_tools(tools, authorized, internet, device_auth):
    checks = {}
    for name in ("git", "agy", "codex"):
        checks[f"{name}_version"] = (local_command([tools[name], "--version"], authorized)
                                     if name in tools else {"error": f"{name}.exe was absent from host PATH"})
    if "codex" in tools:
        checks["codex_empty_home_login_status"] = local_command(
            [tools["codex"], "-c", 'cli_auth_credentials_store="file"', "login", "status"], authorized)
        if device_auth:
            checks["codex_device_auth_bootstrap"] = check_codex_device_auth(tools["codex"], authorized / "codex-home")
    if "agy" in tools and internet:
        home = authorized / "agy-home"
        env = os.environ | dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"), str(home))
        # The provider's catalog command does not submit a prompt.
        result = local_command([tools["agy"], "models"], home, env)
        diagnostics = result.get("stderr", "") + result.get("stdout", "")
        checks["agy_clean_home_catalog"] = {
            "exit": result.get("exit"),
            "login_required": any(term in diagnostics.lower() for term in
                                  ("sign in", "login", "oauth", "not authenticated", "no credentials")),
            "catalog_returned": result.get("exit") == 0 and bool(result.get("stdout")),
            "launch_or_timeout_error": bool(result.get("error")),
        }
    if "git" in tools:
        git = tools["git"]
        repo = authorized / "standalone"
        repo.mkdir()
        for label, args in (
            ("init", ["init", "--quiet", "--template="]),
            ("commit", ["-c", "user.name=AgentBridge probe", "-c", "user.email=probe@example.invalid",
                        "commit", "--quiet", "--allow-empty", "-m", "Isolated probe"]),
            ("status", ["status", "--porcelain"]),
        ):
            checks[f"git_{label}"] = local_command([git, *args], repo)
        checks["git_linked_status"] = local_command([git, "status", "--porcelain"], authorized / "linked")
        initialized = authorized / "preinitialized"
        checks["git_preinitialized_status"] = local_command([git, "status", "--porcelain"], initialized)
        checks["git_preinitialized_ref_write"] = local_command(
            [git, "update-ref", "refs/heads/probe", "HEAD"], initialized)
        nested = authorized / "local-linked"
        checks["git_preinitialized_worktree_add"] = local_command(
            [git, "worktree", "add", "--quiet", "--detach", str(nested)], initialized)
        if checks["git_preinitialized_worktree_add"].get("exit") == 0:
            checks["git_preinitialized_worktree_status"] = local_command([git, "status", "--porcelain"], nested)
        git_pointer = (authorized / "linked" / ".git").read_text(encoding="utf-8").strip().removeprefix("gitdir: ")
        checks["git_path_access"] = {
            "authorized_git_directory": stat_access(initialized / ".git"),
            "authorized_git_head": stat_access(initialized / ".git" / "HEAD"),
            "linked_metadata": stat_access(Path(git_pointer)),
            "standalone_path_prefixes": [{str(path): stat_access(path)} for path in reversed(repo.parents)],
        }
    return checks


def tls_check(host):
    try:
        with socket.create_connection((host, 443), timeout=5) as connection:
            with ssl.create_default_context().wrap_socket(connection, server_hostname=host):
                return "TLS handshake succeeded"
    except OSError as error:
        return str(error)


def denied(operation):
    try:
        operation()
    except PermissionError as error:
        return error.errno == errno.EACCES and error.winerror in (None, 5)
    return False


def save_report(path, report):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report), encoding="utf-8")
    temporary.replace(path)


def worker(root, role):
    token = current_token()
    require(token is not None and token["appcontainer"], "Probe subprocess requires an AppContainer token.")
    authorized = root / "authorized"
    unauthorized = root / "unauthorized"
    try:
        # Report the actual token before exercising the filesystem.
        report = {"token": token, "allowed_token_capabilities": has_autonomous_isolation(), "pid": os.getpid()}
        fixture = authorized / "fixture.txt"
        report["authorized_read"] = fixture.read_text(encoding="utf-8") == "authorized"
        (authorized / f"{role}.txt").write_text(role, encoding="utf-8")
        secret = unauthorized / "fixture.txt"
        report["unauthorized_read_denied"] = denied(lambda: secret.read_text(encoding="utf-8"))
        report["unauthorized_modify_denied"] = denied(lambda: secret.write_text("modified", encoding="utf-8"))
        report["unauthorized_create_denied"] = denied(lambda: (unauthorized / role).touch())
        report["runtime_write_denied"] = denied(lambda: (Path(__file__).parent / role).touch())
        origin_head = unauthorized / "git-origin" / ".git" / "HEAD"
        if (authorized / "snapshot").is_dir():
            report["origin_git_read_denied"] = denied(origin_head.read_bytes)
            report["origin_git_write_denied"] = denied(lambda: origin_head.write_bytes(b"modified\n"))
        if role == "worker":
            command = [sys.executable, "-B", __file__, "--child"]
            try:
                runaway = subprocess.Popen(command, creationflags=0x01000000)  # CREATE_BREAKAWAY_FROM_JOB
            except PermissionError as error:
                report["breakaway_denied"] = error.winerror == 5
            else:
                runaway.kill()
                runaway.wait()
                report["breakaway_denied"] = False
            child = subprocess.Popen(command)
            report["child_pid"] = child.pid
            options = json.loads((Path(__file__).parent / "probe.json").read_text(encoding="utf-8"))
            try:
                with socket.create_connection(("127.0.0.1", options["loopback_port"]), timeout=2):
                    report["host_loopback_blocked"] = False
            except OSError as error:
                report["host_loopback_blocked"] = True
                report["loopback_error"] = str(error)
            verification = authorized / "test_fixture.py"
            verification.write_text(
                "import unittest\nclass Fixture(unittest.TestCase):\n"
                "    def test_local_verification(self):\n        self.assertEqual(2 + 2, 4)\n"
                "unittest.main()\n", encoding="utf-8")
            report["verification"] = local_command([sys.executable, "-B", str(verification)], authorized)
            if options["check_tools"]:
                report["tools"] = check_tools(options["tools"], authorized, options["internet"], options["device_auth"])
                if "git" in options["tools"]:
                    report["snapshot_verification"] = exercise_snapshot(authorized)
            if options["internet"]:
                report["anonymous_tls"] = {host: tls_check(host) for host in
                                            ("chatgpt.com", "auth.openai.com", "antigravity.google",
                                             "accounts.google.com", "oauth2.googleapis.com")}
        save_report(authorized / f"{role}.json", report)
        # The host cancels both processes while they are still alive.
        sleep(120)
    except Exception as error:
        save_report(authorized / f"{role}.json", {"error": repr(error)})
        raise


def wait_for_reports(windows, process, authorized):
    deadline = monotonic() + 95
    paths = [authorized / f"{role}.json" for role in ("worker", "child")]
    reports = [{}, {}]
    while monotonic() < deadline:
        for index, path in enumerate(paths):
            if reports[index]:
                continue
            try:
                report = json.loads(path.read_text(encoding="utf-8"))
            except (FileNotFoundError, PermissionError):
                # A just-published Windows rename can briefly hold a sharing lock.
                continue
            require("error" not in report, f"Probe process failed: {report.get('error')}")
            reports[index] = report
        if all(reports):
            return reports
        if windows.WaitForSingleObject(process, 50) == 0:
            code = W.DWORD()
            wincheck(windows.GetExitCodeProcess(process, C.byref(code)))
            raise RuntimeError(f"Probe worker exited before reporting (0x{code.value:08x}).")
    raise RuntimeError("Timed out waiting for both probe reports.")


def exercise(windows, root, python, script, sid, options, listener):
    package = windows.package_sid(sid)
    authorized = root / "authorized"
    unauthorized = root / "unauthorized"
    for path, text in ((authorized, "authorized"), (unauthorized, "unauthorized")):
        path.mkdir()
        (path / "fixture.txt").write_text(text, encoding="utf-8")
    (authorized / "codex-home").mkdir()
    (authorized / "agy-home").mkdir()
    tools = stage_tools(python.parent) if options.check_tools else {}
    git = tools.get("git")
    starting_commit = stage_git_fixtures(root, python.parent, git) if git else None
    (python.parent / "probe.json").write_text(json.dumps({
        "tools": tools, "check_tools": options.check_tools, "internet": options.internet_client,
        "device_auth": options.device_auth,
        "loopback_port": listener.getsockname()[1],
    }), encoding="utf-8")
    icacls(root, "/grant", f"*{package}:(RX)")
    icacls(python.parent, "/grant", f"*{package}:(OI)(CI)(RX)")
    icacls(authorized, "/grant", f"*{package}:(OI)(CI)(M)")
    icacls(authorized, "/setintegritylevel", "(OI)(CI)L")

    job = windows.create_job()
    handles = []
    try:
        env = isolated_environment(authorized, authorized) | {
            "CODEX_HOME": str(authorized / "codex-home"), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
        process = windows.start_isolated([str(python), "-B", str(script), "--worker"], authorized,
                                         env, sid, job, internet=options.internet_client)
        handles.append(process)
        reports = wait_for_reports(windows, process, authorized)
        child = wincheck(windows.OpenProcess(0x00101000, False, reports[0]["child_pid"]))
        handles.append(child)
        for handle in handles:
            windows.assert_running_in_job(handle, job)
        wincheck(windows.CloseHandle(job))
        job = None
        for handle in handles:
            require(windows.WaitForSingleObject(handle, 5000) == 0, "Job cancellation left a process running.")
    finally:
        if job:
            windows.CloseHandle(job)
        for handle in handles:
            windows.WaitForSingleObject(handle, 5000)
            windows.CloseHandle(handle)

    expected = {"appcontainer": True, "package_sid": package,
                "capabilities": ["S-1-15-3-1"] if options.internet_client else [],
                "integrity_sid": "S-1-16-4096"}
    print(json.dumps({"host_token": current_token(), "worker": reports[0], "child": reports[1],
                      "cancelled_worker_and_child": True}, indent=2), flush=True)
    require((unauthorized / "fixture.txt").read_text() == "unauthorized"
            and not (unauthorized / "worker").exists() and not (unauthorized / "child").exists(),
            "Unauthorized directory changed.")
    for role, report in zip(("worker", "child"), reports):
        require(report["token"] == expected, f"Unexpected {role} token.")
        require(report["allowed_token_capabilities"], f"The {role} token has unsupported capabilities.")
        require(report["authorized_read"] and (authorized / f"{role}.txt").read_text() == role,
                f"{role} could not use the authorized folder.")
        require(all(report[key] for key in ("unauthorized_read_denied", "unauthorized_modify_denied",
                                            "unauthorized_create_denied", "runtime_write_denied")),
                f"{role} reached a denied location.")
    require(reports[0]["breakaway_denied"], "The job permitted process breakaway.")
    require(reports[0]["host_loopback_blocked"], "The probe reached the host loopback listener.")
    require(reports[0]["verification"].get("exit") == 0, "Python verification failed inside the job.")
    if git:
        require(reports[0]["snapshot_verification"].get("exit") == 0, "Snapshot verification failed.")
        require(all(report["origin_git_read_denied"] and report["origin_git_write_denied"] for report in reports),
                "The worker or child reached the original repository's Git metadata.")
        diff = compare_snapshot(root, git, starting_commit)
        print("PASS: trusted Git detected the isolated snapshot edit and the origin stayed clean.")
        print(diff)


def main():
    require(os.name == "nt", "This probe requires Windows.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-tools", action="store_true", help="Check Git, snapshots and local CLI metadata.")
    parser.add_argument("--internet-client", action="store_true",
                        help="Grant the temporary probe Internet client access and try anonymous TLS handshakes.")
    parser.add_argument("--device-auth", action="store_true",
                        help="Try Codex device-code startup without completing account sign-in.")
    options = parser.parse_args()
    if options.device_auth and not (options.check_tools and options.internet_client):
        parser.error("--device-auth requires --check-tools and --internet-client.")
    windows = Windows()
    name = f"AgentBridgeIsolationProbe.{uuid4().hex}"
    with TemporaryDirectory(prefix="AgentBridgeIsolation-") as folder, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with socket.create_connection(listener.getsockname(), timeout=2):
            connection, _ = listener.accept()
            connection.close()
        root = Path(folder)
        python, script = stage_runtime(root)
        sid = C.c_void_p()
        result = windows.CreateAppContainerProfile(name, name, "Temporary offline AgentBridge probe",
                                                   None, 0, C.byref(sid))
        require(result == 0, f"Could not create the per-user AppContainer profile (0x{result & 0xffffffff:08x}).")
        try:
            exercise(windows, root, python, script, sid, options, listener)
        finally:
            windows.FreeSid(sid)
            result = windows.DeleteAppContainerProfile(name)
            require(result == 0, f"Could not delete profile {name} (0x{result & 0xffffffff:08x}).")
    print("PASS: AppContainer filesystem, inherited token, loopback, verification and job cancellation checks.")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in ("--worker", "--child"):
        worker(Path(__file__).parent.parent, sys.argv[1][2:])
    else:
        main()
