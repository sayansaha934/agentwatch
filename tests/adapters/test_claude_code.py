import json
from pathlib import Path
from typing import Any

import pytest

from agentwatch.adapters.claude_code import ClaudeCodeAdapter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "claude_code"
adapter = ClaudeCodeAdapter()


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _accesses(name: str) -> list[tuple[str, str, bool]]:
    call = adapter.parse(_fixture(name), home="/home/dev")
    assert call is not None
    return [(a.action.value, a.path, a.recursive) for a in call.accesses]


def test_common_fields_are_carried_over() -> None:
    call = adapter.parse(_fixture("read"), home="/home/dev")
    assert call is not None
    assert call.agent == "claude-code"
    assert call.tool == "Read"
    assert call.session_id == "sess-123"
    assert call.cwd == "/home/dev/code/app"


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("read", [("read", "/home/dev/code/app/src/main.py", False)]),
        ("write", [("write", "/home/dev/code/app/build/out.js", False)]),
        ("edit", [("write", "/home/dev/code/app/src/main.py", False)]),
        ("multiedit", [("write", "/home/dev/code/app/src/util.py", False)]),
        ("notebookedit", [("write", "/home/dev/code/app/analysis.ipynb", False)]),
        ("glob_default_path", [("read", "/home/dev/code/app", True)]),
        ("glob_with_path", [("read", "/home/dev/secrets", True)]),
        (
            "glob_absolute_pattern",
            [("read", "/home/dev/code/app", True), ("read", "/home/dev/secrets", True)],
        ),
        ("grep_with_path", [("read", "/home/dev", True)]),
        ("grep_file", [("read", "/home/dev/code/app/src/main.py", True)]),
        ("ls", [("read", "/home/dev/secrets", False)]),
        ("bash_with_paths", [("read", "~/secrets/token", False), ("write", "out.txt", False)]),
    ],
)
def test_tool_inputs_map_to_accesses(fixture: str, expected: list[tuple[str, str, bool]]) -> None:
    assert _accesses(fixture) == expected


def test_bash_without_paths_is_logged_as_exec_in_cwd() -> None:
    assert _accesses("bash_no_paths") == [("exec", "/home/dev/code/app", False)]


def test_bash_command_is_kept_and_truncated() -> None:
    payload = _fixture("bash_with_paths")
    call = adapter.parse(payload, home="/home/dev")
    assert call is not None and call.command == payload["tool_input"]["command"]
    payload["tool_input"]["command"] = "echo " + "x" * 2000
    long_call = adapter.parse(payload, home="/home/dev")
    assert long_call is not None and len(long_call.command) == 500


@pytest.mark.parametrize("fixture", ["mcp_tool", "web_fetch", "post_tool_use"])
def test_calls_without_file_access_are_ignored(fixture: str) -> None:
    assert adapter.parse(_fixture(fixture), home="/home/dev") is None


def test_missing_path_field_is_ignored() -> None:
    payload = _fixture("read")
    del payload["tool_input"]["file_path"]
    assert adapter.parse(payload, home="/home/dev") is None


def test_deny_response_is_claude_code_json() -> None:
    out = json.loads(adapter.deny_output("Blocked: reason here"))
    assert out == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "Blocked: reason here",
        }
    }


def test_matcher_lists_every_handled_tool() -> None:
    assert set(adapter.matcher.split("|")) == set(adapter.handled_tools)
