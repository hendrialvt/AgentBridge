"""Execution contract for the owner-authorized autonomous controller."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from agentbridge import Config
    from bridge_adapters import AntigravityAdapter, CodexAdapter, Response
    from bridge_projects import EngineeringRun, Verification


class ExecutionBackend(Protocol):
    """Supply execution and model metadata to the controller."""

    def require_ready(self) -> None: ...

    def discover_models(self, config: Config, root: Path) -> dict: ...

    def call(self, provider: str, adapter: AntigravityAdapter | CodexAdapter,
             prompt: str, engineering: EngineeringRun) -> Response: ...

    def verify(self, engineering: EngineeringRun, command: Verification) -> tuple[Response, bytes, bytes]: ...


def default_backend() -> ExecutionBackend:
    """Keep the restricted backend as the default for CLI and web sessions."""
    from bridge_runtime import AppContainerBackend

    return AppContainerBackend()
