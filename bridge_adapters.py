"""Subprocess transport and structured output parsing for the two local CLIs."""

import json
import os
from pathlib import Path
import re
import subprocess
from dataclasses import dataclass, field
from contextvars import ContextVar
from tempfile import TemporaryFile
from time import monotonic, sleep


TOKEN_FIELDS = (
    "input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens",
    "total_tokens",
)
API_ENV = {
    "OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "AZURE_OPENAI_API_KEY",
    "GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_GENAI_USE_VERTEXAI", "ANTIGRAVITY_API_KEY",
}
SECRET_ENV = re.compile(
    r"api[_-]?key|access[_-]?token|refresh[_-]?token|session[_-]?token|"
    r"auth[_-]?token|client[_-]?secret|password|passwd|credential", re.I,
)
CANCEL_REQUESTED = ContextVar("cancel_requested", default=None)
TOOL_DENIAL = re.compile(
    r"permission check failed for (?:command|tool)|user denied permission to (?:run command|edit|write)|"
    r"soft-denying tool confirmation|(?:file[- ]edit|write_file) permission denied", re.I,
)


@dataclass
class Response:
    exit_code: int | None = None
    duration_seconds: float = 0
    session_id: str | None = None
    usage: dict = field(default_factory=lambda: dict.fromkeys(TOKEN_FIELDS))
    text: str | None = None
    error: dict | None = None
    diagnostics: dict | None = None
    reported_session_usage: dict | None = None

    def fail(self, kind, message):
        self.error = {"kind": kind, "message": message}

    def capture_usage(self, usage):
        if not isinstance(usage, dict):
            return
        for name in TOKEN_FIELDS:
            value = usage.get(name)
            if type(value) is int and value >= 0:
                self.usage[name] = value


class OutputFormatError(ValueError):
    """A validation error with a fixed, safe-to-report message."""


def failure_kind(diagnostic):
    if re.search(r"\b(429|resource_exhausted|rate_limit_exceeded|insufficient_quota)\b|"
                 r"\b(rate limit|usage limit|quota|capacity limit)\b", diagnostic, re.I):
        return "quota_exhausted"
    if re.search(r"\b(401|403|unauthenticated|unauthorized|permission_denied|invalid_api_key)\b|"
                 r"\b(sign in|log in|login required|authentication|invalid credential)\b",
                 diagnostic, re.I):
        return "authentication_failed"
    return "execution_failed"


def terminate_process(process):
    """Attempt to stop the Windows process tree, with a direct-child fallback."""
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/taskkill.exe"
        try:
            subprocess.run(
                [str(taskkill), "/pid", str(process.pid), "/t", "/f"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, check=False, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass


def stop_process(process):
    terminate_process(process)
    try:
        return process.communicate(timeout=5)
    except subprocess.TimeoutExpired as exc:
        # A surviving descendant may still hold a pipe open.
        return exc.output or b"", exc.stderr or b""
    except OSError:
        return b"", b""


def child_env():
    return {
        key: os.environ[key] for key in os.environ
        if key.upper() not in API_ENV and not SECRET_ENV.search(key)
        and not key.upper().startswith("GIT_")
    }


class OutputLimitExceeded(Exception):
    pass


def collect_bounded(process, deadline, cancellation, limit):
    streams = {process.stdout.fileno(): bytearray(), process.stderr.fileno(): bytearray()}
    active = list(streams)
    for fd in active:
        os.set_blocking(fd, False)
    while active or process.poll() is None:
        if cancellation is not None and cancellation():
            raise KeyboardInterrupt
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, 0)
        progress = False
        for fd in active[:]:
            buffer = streams[fd]
            allowance = limit - len(buffer)
            try:
                chunk = os.read(fd, min(65536, allowance + 1))
            except BlockingIOError:
                continue
            if len(chunk) > allowance:
                raise OutputLimitExceeded
            if chunk:
                buffer.extend(chunk)
                progress = True
            else:
                active.remove(fd)
        if not progress and (active or process.poll() is None):
            sleep(min(0.02, remaining))
    return tuple(bytes(buffer) for buffer in streams.values())


def run_process(command, cwd, timeout, stdin=None, env=None, *, output_limit=None):
    result = Response()
    started = monotonic()
    process = None
    input_file = None
    stdout = stderr = b""
    cancellation = CANCEL_REQUESTED.get()
    try:
        if cancellation is not None and cancellation():
            raise KeyboardInterrupt
        input_stream = subprocess.PIPE if stdin is not None else subprocess.DEVNULL
        if output_limit is not None and stdin is not None:
            input_file = TemporaryFile(dir=env.get("TEMP") if env is not None else None)
            input_file.write(stdin)
            input_file.seek(0)
            input_stream = input_file
        process = subprocess.Popen(
            command, cwd=cwd, env=child_env() if env is None else env, shell=False,
            stdin=input_stream,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )
        if output_limit is not None:
            stdout, stderr = collect_bounded(process, started + timeout, cancellation, output_limit)
        elif cancellation is None:
            stdout, stderr = process.communicate(stdin, timeout=timeout)
        else:
            deadline = started + timeout
            while True:
                if cancellation():
                    raise KeyboardInterrupt
                try:
                    stdout, stderr = process.communicate(stdin, timeout=max(0, min(0.25, deadline - monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    if monotonic() >= deadline:
                        raise
                    stdin = None
    except subprocess.TimeoutExpired:
        result.fail("timeout", f"The process exceeded its {timeout:g}-second timeout.")
    except KeyboardInterrupt:
        result.fail("cancelled", "The owner cancelled the request.")
    except OutputLimitExceeded:
        result.fail("execution_failed", "The CLI output exceeded its accepted size.")
    except (OSError, ValueError):
        result.fail("execution_failed", "The process could not be started or its pipes failed.")
    finally:
        if process is not None:
            if result.error:
                if output_limit is None:
                    stdout, stderr = stop_process(process)
                elif process.poll() is None:
                    terminate_process(process)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        result.fail("execution_failed", "Process termination could not be confirmed.")
            result.exit_code = process.poll()
            for pipe in (process.stdin, process.stdout, process.stderr):
                if pipe is not None:
                    pipe.close()
        if input_file is not None:
            input_file.close()
        result.duration_seconds = round(monotonic() - started, 3)

    return result, stdout, stderr


def invoke(command, cwd, timeout, parser, stdin=None, *, transport=None, diagnose_antigravity=False,
           diagnose_codex=False):
    result, stdout, stderr = (transport or run_process)(command, cwd, timeout, stdin)
    diagnostic = stderr.decode("utf-8", errors="replace")

    def report_failure(default_message):
        if diagnose_antigravity and TOOL_DENIAL.search(diagnostic):
            result.fail("permission_denied", "Antigravity reported a tool permission denial. See the agent diagnostics.")
        else:
            kind = failure_kind(diagnostic)
            if diagnose_codex:
                default_message = {
                    "authentication_failed": "Codex sign-in failed. Check the configured CLI with codex login status.",
                    "quota_exhausted": "Codex reported a usage limit. Check your allowance before sending again.",
                    "execution_failed": "Codex did not complete the turn. Open Technical details for the CLI error.",
                }.get(kind, default_message)
                if "Not inside a trusted directory and --skip-git-repo-check was not specified." in diagnostic:
                    default_message = "Codex rejected the working directory. Check Git setup in Technical details."
            result.fail(kind, default_message)

    try:
        failure = parser(stdout.decode("utf-8-sig"), result)
        if failure is not None:
            diagnostic += "\n" + failure
            if result.error is None:
                report_failure("The CLI reported an unsuccessful response.")
    except (ValueError, RecursionError) as exc:
        if result.error is None and result.exit_code == 0:
            kind = failure_kind(diagnostic)
            if diagnose_antigravity and TOOL_DENIAL.search(diagnostic):
                report_failure("The CLI reported an unsuccessful response.")
            elif kind == "execution_failed":
                if isinstance(exc, OutputFormatError):
                    message = str(exc)
                elif isinstance(exc, UnicodeDecodeError):
                    message = "CLI stdout is not valid UTF-8."
                elif isinstance(exc, json.JSONDecodeError):
                    message = "CLI stdout contains invalid JSON."
                else:
                    message = "CLI stdout could not be parsed as structured output."
                result.fail("malformed_output", message)
            else:
                result.fail(kind, "The CLI reported an authentication or usage error.")
    if result.error is None and diagnose_antigravity and TOOL_DENIAL.search(diagnostic):
        report_failure("The CLI reported an unsuccessful response.")
    if result.error is None and result.exit_code != 0:
        report_failure("The CLI reported failure. See its exit code in the run history.")
    if result.error and (diagnose_antigravity or diagnose_codex):
        # History.write redacts and bounds the streams before persisting them.
        result.diagnostics = {"cwd": str(cwd), "argv": command,
                              "stdout": stdout.decode("utf-8", errors="replace"),
                              "stderr": stderr.decode("utf-8", errors="replace")}
        if diagnose_codex:
            result.text = None
    return result


def parse_antigravity(stdout, result):
    data = json.loads(stdout)
    if not isinstance(data, dict):
        raise OutputFormatError("Antigravity stdout must contain a JSON object.")
    if "status" not in data:
        raise OutputFormatError("Antigravity JSON is missing the status field.")
    if not isinstance(data["status"], str) or not data["status"].strip():
        raise OutputFormatError("Antigravity JSON status must be a non-blank string.")
    result.capture_usage(data.get("usage"))
    for key in ("session_id", "sessionId", "conversation_id", "conversationId"):
        if isinstance(data.get(key), str):
            result.session_id = data[key]
            break
    if data["status"] != "SUCCESS" or data.get("error"):
        diagnostic = {key: data[key] for key in ("status", "error", "message", "response") if key in data}
        return json.dumps(diagnostic)
    if "response" not in data:
        raise OutputFormatError("Antigravity reported SUCCESS but omitted the response field.")
    response = data["response"]
    if response is None:
        raise OutputFormatError("Antigravity reported SUCCESS but the response field is null.")
    if not isinstance(response, str):
        raise OutputFormatError("Antigravity reported SUCCESS but the response field is not a string.")
    if not response.strip():
        raise OutputFormatError("Antigravity reported SUCCESS but the response field is blank.")
    result.text = response
    return None


def parse_codex(stdout, result):
    errors = []
    completed = False
    for line in stdout.split("\n"):
        if not line.strip():
            continue
        event = json.loads(line)
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise ValueError("Invalid Codex event")
        kind = event["type"]
        if kind == "thread.started" and isinstance(event.get("thread_id"), str):
            result.session_id = event["thread_id"]
        elif kind in ("turn.failed", "error"):
            errors.append(line)
        elif kind == "turn.completed":
            if completed:
                raise ValueError("Multiple completed turns")
            completed = True
            result.capture_usage(event.get("usage"))
        elif kind == "item.completed":
            item = event.get("item")
            if not isinstance(item, dict):
                raise ValueError("Invalid completed item")
            if item.get("type") == "agent_message":
                if completed or not isinstance(item.get("text"), str):
                    raise ValueError("Invalid Codex agent message")
                result.text = item["text"]
    if errors:
        return "\n".join(errors)
    if not completed or not result.text:
        raise ValueError("Missing Codex completion")
    return None


class AntigravityAdapter:
    def __init__(self, config, root, *, implement=False, conversation=None):
        self.config = config
        self.root = root
        self.mode = "accept-edits" if implement else "plan"
        self.conversation = conversation

    def run(self, prompt, *, transport=None):
        command = [
            self.config.antigravity_executable, "--model", self.config.antigravity_model,
            "--mode", self.mode, "--sandbox", "--disable-slash-commands", "--output-format", "json",
        ]
        if self.conversation is not None:
            command.extend(["--conversation", self.conversation])
        command.append("--print=" + prompt)
        result = invoke(command, self.root, self.config.timeout_seconds, parse_antigravity, transport=transport,
                        diagnose_antigravity=transport is None)
        if self.conversation is not None:
            # The resumed CLI envelope may report session totals. Keep the readings without adding them to per-call sums.
            result.reported_session_usage = result.usage
            result.usage = dict.fromkeys(TOKEN_FIELDS)
        return result


class CodexAdapter:
    def __init__(self, config, root, *, schema=None, no_tools=False, plain_text=False):
        self.config = config
        self.root = root
        self.schema = None if plain_text else schema if schema is not None else root / "review.schema.json"
        self.no_tools = no_tools

    def run(self, prompt, *, transport=None):
        command = [
            self.config.codex_executable, "exec", "--ignore-user-config", "--ephemeral",
            "--sandbox", "read-only", "--json", "--color", "never",
            "--model", self.config.codex_model,
            "-c", 'approval_policy="never"',
            "-c", 'forced_login_method="chatgpt"',
            "-c", f'model_reasoning_effort="{self.config.codex_reasoning_effort}"',
            "--disable", "hooks", "--disable", "plugins", "--disable", "multi_agent",
        ]
        if self.no_tools:
            command += ["--disable", "shell_tool", "--disable", "unified_exec", "--disable", "standalone_web_search",
                        "-c", "mcp_servers={}", "-c", 'web_search="disabled"']
        if self.schema is not None:
            command += ["--output-schema", str(self.schema)]
        command.append("-")
        return invoke(command, self.root, self.config.timeout_seconds, parse_codex, prompt.encode("utf-8"),
                      transport=transport, diagnose_codex=True)
