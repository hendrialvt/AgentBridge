"""Execution contract for the owner-authorized autonomous controller."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from agentbridge import Config
    from bridge_adapters import AntigravityAdapter, CodexAdapter, Response
    from bridge_projects import EngineeringRun, Verification


DEFAULT_BACKEND = "appcontainer"
NATIVE_BACKEND = "native-cli"
POLICY_VERSIONS = {DEFAULT_BACKEND: "appcontainer-v1", NATIVE_BACKEND: "native-cli-v1"}


def execution_binding(name=DEFAULT_BACKEND):
    if not isinstance(name, str) or name not in POLICY_VERSIONS:
        raise ValueError("Unknown autonomous execution backend.")
    return {"backend": name, "policy": POLICY_VERSIONS[name]}


def validate_execution(binding):
    name = binding.get("backend") if isinstance(binding, dict) else None
    if not isinstance(name, str) or name not in POLICY_VERSIONS:
        raise ValueError("The original autonomous execution policy is missing or invalid.")
    if binding != execution_binding(name):
        raise ValueError("The original autonomous execution policy is no longer available.")
    return name


class ExecutionBackend(Protocol):
    """Supply execution and model metadata to the controller."""

    name: str

    def require_ready(self) -> None: ...

    def discover_models(self, config: Config, root: Path) -> dict: ...

    def call(self, provider: str, adapter: AntigravityAdapter | CodexAdapter,
             prompt: str, engineering: EngineeringRun) -> Response: ...

    def verify(self, engineering: EngineeringRun, command: Verification) -> tuple[Response, bytes, bytes]: ...


def select_backend(name=DEFAULT_BACKEND) -> ExecutionBackend:
    execution_binding(name)
    if name == NATIVE_BACKEND:
        from bridge_native import NativeCLIBackend

        return NativeCLIBackend()
    from bridge_runtime import AppContainerBackend

    return AppContainerBackend()


def default_backend() -> ExecutionBackend:
    return select_backend()
