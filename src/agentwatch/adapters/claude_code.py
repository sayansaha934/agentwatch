"""Adapter for Claude Code PreToolUse hooks.

Standard library only: the hook imports this module.

Input: the JSON Claude Code writes to the hook's standard input
(https://code.claude.com/docs/en/hooks). Output to block a call: exit 0 with
`hookSpecificOutput.permissionDecision = "deny"`. To allow, AgentWatch prints
nothing, so Claude Code's own permission rules and prompts still apply.
"""

from __future__ import annotations

import json
import os
from typing import Any

from agentwatch.adapters.base import MAX_COMMAND_CHARS, Access, ToolCall
from agentwatch.adapters.bash import accesses_from_command
from agentwatch.core.event import Action

# tool name -> (input field holding the path, action, searches everything below the path)
_PATH_TOOLS: dict[str, tuple[str, Action, bool]] = {
    "Read": ("file_path", Action.READ, False),
    "Write": ("file_path", Action.WRITE, False),
    "Edit": ("file_path", Action.WRITE, False),
    "MultiEdit": ("file_path", Action.WRITE, False),
    "NotebookEdit": ("notebook_path", Action.WRITE, False),
    "LS": ("path", Action.READ, False),
    "Glob": ("path", Action.READ, True),
    "Grep": ("path", Action.READ, True),
}
_DEFAULTS_TO_CWD = {"LS", "Glob", "Grep"}


def _glob_pattern_root(pattern: str) -> str | None:
    """Fixed folder at the start of an absolute Glob pattern, e.g. /a/b for /a/b/**/*.pem."""
    if not pattern.startswith(("/", "~")):
        return None
    fixed: list[str] = []
    for segment in pattern.split("/"):
        if "*" in segment or "?" in segment or "[" in segment:
            break
        fixed.append(segment)
    return "/".join(fixed) or "/"


class ClaudeCodeAdapter:
    name = "claude-code"
    handled_tools: tuple[str, ...] = (*_PATH_TOOLS, "Bash")
    matcher = "|".join(handled_tools)

    def parse(self, payload: dict[str, Any], *, home: str) -> ToolCall | None:
        if payload.get("hook_event_name") != "PreToolUse":
            return None
        tool = str(payload.get("tool_name", ""))
        tool_input: dict[str, Any] = payload.get("tool_input") or {}
        cwd = str(payload.get("cwd") or os.getcwd())
        command = ""
        accesses: list[Access]

        if tool in _PATH_TOOLS:
            field, action, recursive = _PATH_TOOLS[tool]
            path = tool_input.get(field) or (cwd if tool in _DEFAULTS_TO_CWD else None)
            if not path:
                return None
            accesses = [Access(action, str(path), recursive)]
            if tool == "Glob":
                root = _glob_pattern_root(str(tool_input.get("pattern", "")))
                if root is not None:
                    accesses.append(Access(Action.READ, root, True))
        elif tool == "Bash":
            full = str(tool_input.get("command", ""))
            command = full[:MAX_COMMAND_CHARS]
            accesses = accesses_from_command(full, home=home) or [Access(Action.EXEC, cwd)]
        else:
            return None

        return ToolCall(
            agent=self.name,
            tool=tool,
            session_id=str(payload.get("session_id", "")),
            cwd=cwd,
            accesses=tuple(accesses),
            command=command,
        )

    def deny_output(self, reason: str) -> str:
        return json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
