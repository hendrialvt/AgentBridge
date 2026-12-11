"""Trusted host transport for the autonomous engine's isolated subprocesses."""

from contextlib import ExitStack, contextmanager
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
from subprocess import SubprocessError
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Event, Thread
from time import monotonic, sleep
from uuid import uuid4

from bridge_adapters import CANCEL_REQUESTED, Response
from bridge_isolation import isolation_readiness
from bridge_models import discover_models
from bridge_projects import ProjectError, require, safe_path
from bridge_snapshots import apply_changes, collect, directory_set, export_worktree, manifest, materialize
from isolation_auth import auth_profile
from isolation_probe import Windows, icacls, isolated_environment, stage_runtime, wincheck


MAX_STREAM = 2 * 1024 * 1024


class JobAccounting(C.Structure):
    _fields_ = [("times", C.c_int64 * 4), ("faults", W.DWORD), ("total", W.DWORD),
                ("active", W.DWORD), ("terminated", W.DWORD)]


def drain_job(windows, job):
    wincheck(windows.TerminateJobObject(job, 1))
    deadline = monotonic() + 5
    accounting = JobAccounting()
    while True:
        wincheck(windows.QueryInformationJobObject(job, 1, C.byref(accounting), C.sizeof(accounting), None))
        if not accounting.active:
            return
        if monotonic() >= deadline:
            raise OSError("Windows did not confirm termination of the isolated process tree.")
        sleep(0.02)


def read_pipe(stream, output, exceeded):
    try:
        while chunk := stream.read1(65536):
            if len(output) + len(chunk) > MAX_STREAM:
                exceeded.set()
                return
            output.extend(chunk)
    except OSError:
        exceeded.set()


def execute_isolated(windows, command, cwd, env, sid, package, timeout, *, stdin=None, internet=False):
    """Return bounded output and actual process status after the entire job has stopped."""
    import msvcrt

    result = Response()
    started = monotonic()
    cancelled = CANCEL_REQUESTED.get()
    exceeded = Event()
    buffers = [bytearray(), bytearray()]
    readers = []
    process = None
    job = None
    with ExitStack() as streams:
        try:
            if cancelled is not None and cancelled():
                raise KeyboardInterrupt
            require(stdin is None or len(stdin) <= MAX_STREAM, "runtime_limit", "The isolated input exceeded its limit.")
            source = streams.enter_context(TemporaryFile())
            source.write(stdin or b"")
            source.seek(0)
            output_handles = []
            writers = []
            for output in buffers:
                read_fd, write_fd = os.pipe()
                reader = streams.enter_context(os.fdopen(read_fd, "rb"))
                writer = streams.enter_context(os.fdopen(write_fd, "wb", buffering=0))
                writers.append(writer)
                output_handles.append(msvcrt.get_osfhandle(write_fd))
                readers.append(Thread(target=read_pipe, args=(reader, output, exceeded), daemon=True))
            handles = [msvcrt.get_osfhandle(source.fileno()), *output_handles]
            job = windows.create_job()
            try:
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                expected = {"appcontainer": True, "package_sid": package, "integrity_sid": "S-1-16-4096",
                            "capabilities": ["S-1-15-3-1"] if internet else []}
                process = windows.start_isolated(command, cwd, env, sid, job, internet=internet,
                                                 std_handles=handles, expected_token=expected)
            finally:
                os.set_handle_inheritable(handles[0], False)
                for stream in writers:
                    stream.close()
            for reader in readers:
                reader.start()
            while monotonic() < started + timeout and not exceeded.is_set():
                if cancelled is not None and cancelled():
                    raise KeyboardInterrupt
                wait = windows.WaitForSingleObject(process, 50)
                if wait == 0:
                    code = W.DWORD()
                    wincheck(windows.GetExitCodeProcess(process, C.byref(code)))
                    result.exit_code = code.value
                    break
                if wait != 258:
                    raise OSError("Windows could not wait for the isolated process.")
            else:
                if not exceeded.is_set():
                    result.fail("timeout", "The isolated process timed out.")
        except KeyboardInterrupt:
            result.fail("cancelled", "The owner cancelled the isolated process.")
        except (OSError, RuntimeError, SubprocessError):
            result.fail("execution_failed", "Windows could not launch or wait for the isolated process.")
        finally:
            try:
                if job:
                    drain_job(windows, job)
            finally:
                if job:
                    windows.CloseHandle(job)
                if process:
                    windows.CloseHandle(process)
                for reader in readers:
                    if reader.ident is not None:
                        reader.join(5)
        if exceeded.is_set() or any(thread.is_alive() for thread in readers):
            result.fail("execution_failed", "The isolated process exceeded its output limit.")
            buffers = [b"", b""]
    result.duration_seconds = round(monotonic() - started, 3)
    return result, *map(bytes, buffers)


@contextmanager
def isolated_checkout(files, working_directories, *, writable=False):
    name = f"AgentBridge.Job.{uuid4().hex}"
    windows = Windows()
    with TemporaryDirectory(prefix="AgentBridgeJob-") as folder:
        root = Path(folder)
        source, scratch = root / "source", root / "scratch"
        source.mkdir()
        scratch.mkdir()
        materialize(source, files, working_directories)
        python, _ = stage_runtime(root)
        try:
            with auth_profile(windows, name) as (sid, package, _):
                icacls(root, "/grant", f"*{package}:(RX)")
                for path in (python.parent, source, scratch):
                    access = "M" if path == scratch or (path == source and writable) else "RX"
                    icacls(path, "/grant", f"*{package}:(OI)(CI)({access})")
                    if access == "M":
                        icacls(path, "/setintegritylevel", "(OI)(CI)L")
                yield windows, sid, package, python, source, isolated_environment(scratch, scratch)
        finally:
            windows.DeleteAppContainerProfile(name)


class AppContainerBackend:
    """Restricted Windows execution with the existing fail-closed readiness gate."""

    def require_ready(self):
        status = isolation_readiness()
        require(status["available"], "isolation_unavailable", status["message"])

    def discover_models(self, config, root):
        return discover_models(config, root)

    def call(self, provider, adapter, prompt, engineering):
        # Provider credentials and executable tools must be separated before binding a live transport.
        raise ProjectError("isolation_unavailable", f"{provider} has no credential-separated execution transport.")

    def run_snapshot(self, engineering, build_command, timeout, *, stdin=None, write=False, cwd="."):
        before = export_worktree(engineering)
        directories = tuple(directory_set(before, engineering.project.working_directories))
        snapshot_id = uuid4().hex
        with isolated_checkout(before, directories, writable=write) as (windows, sid, package, python, source, env):
            command = build_command(python)
            result, stdout, stderr = execute_isolated(
                windows, command, source / cwd, env, sid, package, timeout, stdin=stdin)
            if not result.error:
                after = collect(source, directories)
                engineering.history.write(f"snapshot-{snapshot_id}.json", {
                    "commit": engineering.worktree_head or engineering.head,
                    "input": manifest(before), "output": manifest(after), "writable": write,
                })
                if write and result.exit_code == 0:
                    apply_changes(engineering, before, after, snapshot_id)
                elif not write:
                    require(after == before, "verification_changed_files",
                            "The isolated verifier changed the source snapshot.")
        return result, stdout, stderr

    def verify(self, engineering, command):
        executable = Path(command.argv[0])
        safe_path(executable)
        require(any(executable.samefile(item) for item in (sys.executable, sys._base_executable)),
                "verification_unavailable", "This runtime can stage only AgentBridge's installed Python.")
        return self.run_snapshot(engineering, lambda python: [str(python), "-E", "-s", "-B", *command.argv[1:]],
                                 command.timeout_seconds, cwd=command.cwd)
