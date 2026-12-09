"""Register the AgentWatch hook in Claude Code's settings.

Not on the hook path. The installer writes the hook into Claude Code's managed
settings file, which only root can change. Claude Code merges managed hooks with
the developer's own hooks, and a developer's `disableAllHooks` cannot turn off
managed hooks (https://code.claude.com/docs/en/hooks).

Every other key in the settings file is kept as it is.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, cast

HOOK_MARKER = "agentwatch-hook"
HOOK_TIMEOUT_SECONDS = 10


def managed_settings_path() -> Path:
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode/managed-settings.json")
    return Path("/etc/claude-code/managed-settings.json")


def default_hook_command() -> str:
    """The `agentwatch-hook` script installed next to the running Python."""
    return str(Path(sys.executable).parent / HOOK_MARKER)


class SettingsError(ValueError):
    """The settings file cannot be read or has an unexpected shape."""


def _is_ours(handler: Any) -> bool:
    if not isinstance(handler, dict):
        return False
    return HOOK_MARKER in str(cast(dict[str, Any], handler).get("command", ""))


def _handlers(group: Any) -> list[Any] | None:
    """The handler list of a matcher group, or None if the group has another shape."""
    if not isinstance(group, dict):
        return None
    handlers = cast(dict[str, Any], group).get("hooks")
    return cast(list[Any], handlers) if isinstance(handlers, list) else None


def _pre_tool_use(settings: dict[str, Any]) -> list[Any]:
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise SettingsError("'hooks' is not an object")
    groups = cast(dict[str, Any], hooks).setdefault("PreToolUse", [])
    if not isinstance(groups, list):
        raise SettingsError("'hooks.PreToolUse' is not a list")
    return cast(list[Any], groups)


def remove_hook(settings: dict[str, Any]) -> bool:
    """Drop every AgentWatch handler. Returns True if any was found."""
    groups = _pre_tool_use(settings)
    found = False
    kept: list[Any] = []
    for group in groups:
        handlers = _handlers(group)
        if handlers is not None:
            others = [h for h in handlers if not _is_ours(h)]
            if len(others) != len(handlers):
                found = True
                if not others:
                    continue
                handlers[:] = others
        kept.append(group)
    groups[:] = kept
    hooks = cast(dict[str, Any], settings["hooks"])
    if not groups:
        del hooks["PreToolUse"]
    if not hooks:
        del settings["hooks"]
    return found


def add_hook(settings: dict[str, Any], *, command: str, matcher: str) -> None:
    """Add the AgentWatch handler, replacing any earlier one, so running it twice is safe."""
    remove_hook(settings)
    _pre_tool_use(settings).append(
        {
            "matcher": matcher,
            "hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}],
        }
    )


def installed_command(settings: dict[str, Any]) -> str | None:
    """The command of the installed AgentWatch handler, or None."""
    for group in _pre_tool_use(settings):
        for handler in _handlers(group) or []:
            if _is_ours(handler):
                return str(cast(dict[str, Any], handler)["command"])
    return None


def read_settings(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise SettingsError(f"{path}: {exc.strerror}") from None
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SettingsError(f"{path}: not valid JSON ({exc}); fix or move it, then try again") from None
    if not isinstance(data, dict):
        raise SettingsError(f"{path}: top level must be a JSON object")
    return cast(dict[str, Any], data)


def write_settings(path: Path, settings: dict[str, Any]) -> None:
    """Write through a temporary file and rename, so Claude Code never reads half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(prefix=".agentwatch-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(settings, fh, indent=2)
            fh.write("\n")
        Path(tmp).chmod(mode)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
