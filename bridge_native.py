"""Desktop CLI candidate using native provider sandboxes and disposable snapshots."""

import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from bridge_adapters import CANCEL_REQUESTED, child_env, run_process
from bridge_backend import NATIVE_BACKEND
from bridge_models import discover_models
from bridge_projects import require, safe_path
from bridge_runtime import AppContainerBackend, MAX_STREAM
from bridge_snapshots import ProjectSnapshot, collect, materialize


def native_readiness():
    return {
        "available": False,
        "code": "native_cli_unapproved",
        "message": "Native CLI is available for dry runs only. The Codex read-only sandbox probe allowed "
                   "synthetic profile reads, and detached descendant cleanup failed. Antigravity tool protections "
                   "remain unverified. A verified policy requires separate owner acceptance.",
        "checks": {
            "codex": "Desktop sign-in unverified for this backend",
            "antigravity": "Desktop sign-in unverified for this backend",
            "isolation": "Read-only Codex shell could read a synthetic profile marker; Antigravity tools unverified",
            "cleanup": "Detached grandchild survived timeout and cancellation in the local transport probe",
            "snapshots": "Host validation of disposable snapshots",
            "verification": "Existing credential-free AppContainer verifier",
        },
    }


ANTIGRAVITY_SETTINGS = {
    "enableTerminalSandbox": True,
    "toolPermission": "proceed-in-sandbox",
    "allowNonWorkspaceAccess": False,
    "permissions": {"deny": ["unsandboxed(*)", "mcp(*)", "read_url(*)", "execute_url(*)", "download_url(*)"]},
}


class NativeCLIBackend:
    name = NATIVE_BACKEND

    def require_ready(self):
        # This release has no activation mechanism. A run's invocation authorization
        # cannot substitute for reviewing the native tools and execution policy.
        status = native_readiness()
        require(status["available"], "isolation_unavailable", status["message"])

    def discover_models(self, config, root):
        self.require_ready()
        with TemporaryDirectory(prefix="AgentBridgeCatalog-") as folder:
            return discover_models(config, Path(folder), output_limit=MAX_STREAM)

    def call(self, provider, adapter, prompt, engineering):
        self.require_ready()
        require(provider in {"antigravity", "codex"}, "execution_failed", "Unsupported native CLI provider.")
        writes = provider == "antigravity"
        snapshot = ProjectSnapshot(engineering) if writes else None
        with TemporaryDirectory(prefix="AgentBridgeNative-") as folder:
            root = Path(folder)
            source = root / "source"
            scratch = root / "scratch"
            source.mkdir()
            scratch.mkdir()
            if snapshot is not None:
                materialize(source, snapshot.files, snapshot.directories)
            cwd = source / engineering.project.working_directories[0] if writes else source
            env = child_env() | {"TEMP": str(scratch), "TMP": str(scratch), "TMPDIR": str(scratch)}

            def transport(command, _cwd, timeout, stdin):
                command = list(command)
                if writes:
                    command.insert(1, "--settings=" + json.dumps(ANTIGRAVITY_SETTINGS, separators=(",", ":")))
                else:
                    schema_index = command.index("--output-schema") + 1
                    schema = Path(command[schema_index])
                    safe_path(schema)
                    shutil.copyfile(schema, root / "schema.json")
                    command[schema_index] = str(root / "schema.json")
                    command[2:2] = ["--skip-git-repo-check", "-c", 'windows.sandbox="mxc"']
                result, stdout, stderr = run_process(command, cwd, timeout, stdin, env=env, output_limit=MAX_STREAM)
                if writes and stderr.strip() and result.exit_code == 0 and not result.error:
                    result.fail("execution_failed", "Antigravity reported diagnostics during a headless run. "
                                "Its snapshot was not accepted.")
                return result, stdout, stderr

            response = adapter.run(prompt, transport=transport)
            if response.error:
                return response
            cancelled = CANCEL_REQUESTED.get()
            if cancelled is not None and cancelled():
                response.fail("cancelled", "The owner cancelled before snapshot validation.")
                return response
            if snapshot is None:
                require(not collect(source), "review_changed_files", "Codex changed its disposable review workspace.")
            else:
                after = snapshot.record(source, writable=True)
                if cancelled is not None and cancelled():
                    response.fail("cancelled", "The owner cancelled before snapshot import.")
                else:
                    snapshot.accept(after)
            return response

    def verify(self, engineering, command):
        self.require_ready()
        return AppContainerBackend().verify(engineering, command)
