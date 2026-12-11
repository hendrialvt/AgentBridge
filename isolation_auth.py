"""Run provider sign-in and status commands in dedicated Windows AppContainers."""

import argparse
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import shutil
from stat import FILE_ATTRIBUTE_REPARSE_POINT
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from bridge_isolation import current_token
from isolation_probe import Windows, icacls, isolated_environment, require, stage_runtime, wincheck


EXECUTABLES = {"codex": "codex.exe", "antigravity": "agy.exe"}
LOGIN = {
    "codex": ["-c", 'cli_auth_credentials_store="file"', "login", "--device-auth"],
    "antigravity": ["acp", "--login", "--disable-telemetry", "--log-file", os.devnull,
                    "--cli_log_file", os.devnull],
}
STATUS = {
    "codex": ["-c", 'cli_auth_credentials_store="file"', "login", "status"],
    "antigravity": ["models"],
}


@contextmanager
def auth_profile(windows, name):
    sid = C.c_void_p()
    result = windows.CreateAppContainerProfile(name, name, "AgentBridge isolated provider sign-in",
                                               None, 0, C.byref(sid))
    if result & 0xffffffff == 0x800700b7:  # HRESULT_FROM_WIN32(ERROR_ALREADY_EXISTS)
        result = windows.DeriveAppContainerSidFromAppContainerName(name, C.byref(sid))
    require(result == 0, f"Windows could not open the provider AppContainer (0x{result & 0xffffffff:08x}).")
    try:
        package = windows.package_sid(sid)
        path = W.LPWSTR()
        result = windows.GetAppContainerFolderPath(package, C.byref(path))
        require(result == 0, f"Windows could not locate provider state (0x{result & 0xffffffff:08x}).")
        try:
            yield sid, package, Path(path.value)
        finally:
            windows.CoTaskMemFree(C.cast(path, C.c_void_p))
    finally:
        windows.FreeSid(sid)


def provider_home(profile_path):
    home = profile_path / "AgentBridgeAuth"
    home.mkdir(exist_ok=True)
    require(home.is_dir() and not home.lstat().st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT,
            "The provider home must be an ordinary directory in its Windows AppContainer profile.")
    return home


def run_isolated(windows, command, cwd, environment, sid, *, internet=False, console=False, timeout=45):
    job = windows.create_job()
    process = None
    try:
        process = windows.start_isolated(command, cwd, environment, sid, job, internet=internet, console=console)
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            outcome = windows.WaitForSingleObject(process, 100)
            if outcome == 0:
                code = W.DWORD()
                wincheck(windows.GetExitCodeProcess(process, C.byref(code)))
                return code.value
            require(outcome == 258, "Windows could not wait for the provider process.")
        raise TimeoutError("The isolated authentication command timed out.")
    finally:
        windows.CloseHandle(job)
        if process:
            windows.WaitForSingleObject(process, 5000)
            windows.CloseHandle(process)


def run_worker(provider, action, package, *, internet):
    token = current_token()
    expected = {"appcontainer": True, "package_sid": package, "integrity_sid": "S-1-16-4096",
                "capabilities": ["S-1-15-3-1"] if internet else []}
    if token != expected:
        return 2
    executable = str(Path(__file__).with_name(EXECUTABLES[provider]))
    config = []
    if provider == "codex":
        log_path = json.dumps(str(Path(os.environ["TEMP"]) / "diagnostics"), ensure_ascii=False)
        config = ["-c", f"log_dir={log_path}"]
    if action == "login":
        # The provider talks directly to the private console. Do not capture login output.
        require(sys.stdin.isatty() and sys.stdout.isatty(), "The provider login requires an interactive console.")
        return subprocess.run([executable, *config, *LOGIN[provider]], check=False).returncode
    result = subprocess.run([executable, *config, *STATUS[provider]], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=35)
    if result.returncode != 0:
        return 1
    if provider == "codex":
        return int(b"Logged in using ChatGPT" not in result.stdout + result.stderr)
    return int(not any(model and separator and label for model, separator, label in
                       (line.partition(b"\t") for line in result.stdout.splitlines())))


def authenticate(provider, action, *, announce=True):
    from bridge_lock import Lease

    executable = shutil.which(EXECUTABLES[provider])
    require(executable, f"{EXECUTABLES[provider]} was not found on PATH.")
    profile = f"AgentBridge.Auth.{provider}.v1"
    windows = Windows()
    with auth_profile(windows, profile) as (sid, package, profile_path), Lease(
            profile_path.parent / "AgentBridgeAuth.lock") as acquired, TemporaryDirectory(
            prefix="AgentBridgeAuth-") as folder:
        require(acquired, f"Another isolated {provider} authentication command is active.")
        home = provider_home(profile_path)
        root = Path(folder)
        scratch = root / "scratch"
        scratch.mkdir()
        python, _ = stage_runtime(root)
        runtime = python.parent
        script = runtime / Path(__file__).name
        shutil.copyfile(__file__, script)
        shutil.copyfile(executable, runtime / EXECUTABLES[provider])
        icacls(root, "/grant", f"*{package}:(RX)")
        icacls(runtime, "/grant", f"*{package}:(OI)(CI)(RX)")
        icacls(scratch, "/grant", f"*{package}:(OI)(CI)(M)")
        icacls(scratch, "/setintegritylevel", "(OI)(CI)L")
        env = isolated_environment(home, scratch) | {"CODEX_HOME": str(home), "RUST_LOG": "off"}
        if action == "login":
            print(f"Complete {provider} sign-in in the new private console and your browser.", flush=True)
            result = run_isolated(windows, [str(python), "-B", str(script), "--worker",
                                           provider, "login", package, "internet"], home, env, sid,
                                  internet=True, console=True, timeout=16 * 60)
            require(result == 0, f"The isolated {provider} login exited with code {result}.")
        internet = provider == "antigravity"
        result = run_isolated(windows, [str(python), "-B", str(script), "--worker", provider,
                                       "status", package, "internet" if internet else "offline"],
                              home, env, sid, internet=internet)
        require(result in (0, 1), f"The isolated {provider} status check exited with code {result}.")
        message = ("ChatGPT sign-in verified" if provider == "codex" else "Authenticated model catalog verified")
        if announce:
            print(f"{provider}: {message if not result else 'authentication not verified'} in a fresh AppContainer process.")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=EXECUTABLES)
    parser.add_argument("action", choices=("login", "status"))
    args = parser.parse_args()
    try:
        require(os.name == "nt", "The isolated authentication helper requires Windows.")
        if args.action == "login":
            require(sys.stdin.isatty() and sys.stdout.isatty(),
                    "Run login directly in an interactive PowerShell session without redirection.")
        return authenticate(args.provider, args.action)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        category = f"Windows error {error.winerror}" if getattr(error, "winerror", None) else type(error).__name__
        message = str(error) if isinstance(error, RuntimeError) else f"Isolated authentication failed ({category})."
        print(message, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Isolated authentication cancelled.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--worker":
        _, _, provider, action, package, network = sys.argv
        sys.exit(run_worker(provider, action, package, internet=network == "internet"))
    sys.exit(main())
