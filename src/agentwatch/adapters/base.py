"""Shared types for agent adapters.

Standard library only: the hook imports adapters on every agent tool call.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from agentwatch.core.event import Action

MAX_COMMAND_CHARS = 500


@dataclass(frozen=True, slots=True)
class Access:
    """One path a tool call touches.

    `recursive` marks searches (Grep, Glob) that read everything under `path`.
    """

    action: Action
    path: str
    recursive: bool = False


@dataclass(frozen=True, slots=True)
class ToolCall:
    agent: str
    tool: str
    session_id: str
    cwd: str
    accesses: tuple[Access, ...]
    command: str = ""


class Adapter(Protocol):
    name: str

    def parse(self, payload: dict[str, Any], *, home: str) -> ToolCall | None:
        """Return the paths this tool call touches, or None if AgentWatch does not check it."""
        ...

    def deny_output(self, reason: str) -> str:
        """Text to print on standard output to block the call, with `reason` shown to the agent."""
        ...
