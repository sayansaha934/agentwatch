import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agentwatch.core import eventlog
from agentwatch.core.event import Decision, Event
from agentwatch.hook.main import MAX_LOGGED_PER_CALL, main, run

RULES: list[dict[str, Any]] = [
    {
        "id": "protect-keys",
        "actions": ["read", "write", "delete"],
        "paths": ["~/.ssh/**"],
        "decision": "deny",
        "message": "SSH keys are off limits.",
    },
    {
        "id": "project-files",
        "actions": ["read", "write", "exec"],
        "paths": ["${PROJECT}/**"],
        "decision": "allow",
    },
]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path.resolve() / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_rsa").write_text("key")
    (home / ".aws").mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def project(home: Path) -> Path:
    project = home / "code" / "app"
    (project / ".git").mkdir(parents=True)
    (project / "src").mkdir()
    return project


@pytest.fixture
def state(tmp_path: Path) -> Path:
    state = tmp_path / "state"
    state.mkdir()
    return state


def _write_policy(state: Path, mode: str = "enforce") -> None:
    policy = {"format": 1, "revision": "r9", "mode": mode, "default": "allow", "rules": RULES}
    (state / eventlog.POLICY_NAME).write_text(json.dumps(policy))


def _payload(project: Path, tool: str, **tool_input: Any) -> dict[str, Any]:
    return {
        "session_id": "sess-1",
        "cwd": str(project),
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
    }


def _run(state: Path, payload: object, agent: str = "claude-code") -> tuple[int, str, str, list[Event]]:
    stdin = io.StringIO(payload if isinstance(payload, str) else json.dumps(payload))
    stdout, stderr = io.StringIO(), io.StringIO()
    code = run(agent, stdin, stdout, stderr, str(state))
    return code, stdout.getvalue(), stderr.getvalue(), list(eventlog.read(str(state)))


def _denial(stdout: str) -> dict[str, Any]:
    output = json.loads(stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "deny"
    return output


def test_enforce_mode_blocks_reading_a_key_and_logs_it(state: Path, project: Path, home: Path) -> None:
    _write_policy(state)
    code, stdout, _, events = _run(state, _payload(project, "Read", file_path=str(home / ".ssh" / "id_rsa")))
    assert code == 0
    [event] = events
    assert (event.decision, event.enforced, event.rule_id) == (Decision.DENY, True, "protect-keys")
    assert event.path == str(home / ".ssh" / "id_rsa")
    assert (event.policy_revision, event.session_id, event.tool) == ("r9", "sess-1", "Read")
    reason = _denial(stdout)["permissionDecisionReason"]
    assert "protect-keys" in reason
    assert "SSH keys are off limits." in reason
    assert event.id in reason
    assert "Do not retry" in reason


def test_allowed_read_prints_nothing_and_logs_it(state: Path, project: Path) -> None:
    _write_policy(state)
    code, stdout, _, events = _run(state, _payload(project, "Read", file_path="src/main.py"))
    assert (code, stdout) == (0, "")
    [event] = events
    assert (event.decision, event.rule_id) == (Decision.ALLOW, "project-files")


def test_monitor_mode_logs_the_deny_without_blocking(state: Path, project: Path, home: Path) -> None:
    _write_policy(state, mode="monitor")
    _, stdout, _, events = _run(state, _payload(project, "Read", file_path=str(home / ".ssh" / "id_rsa")))
    assert stdout == ""
    [event] = events
    assert (event.decision, event.enforced) == (Decision.DENY, False)


def test_search_of_home_is_blocked(state: Path, project: Path, home: Path) -> None:
    _write_policy(state)
    _, stdout, _, events = _run(state, _payload(project, "Grep", pattern="BEGIN", path=str(home)))
    assert _denial(stdout)
    assert events[0].rule_id == "protect-keys"
    assert events[0].path == str(home)


def test_shell_command_reading_a_key_is_blocked_and_the_command_kept(state: Path, project: Path) -> None:
    _write_policy(state)
    _, stdout, _, events = _run(state, _payload(project, "Bash", command="cat src/a.txt ~/.ssh/id_rsa"))
    assert _denial(stdout)
    assert [e.decision for e in events] == [Decision.ALLOW, Decision.DENY]
    assert all(e.command == "cat src/a.txt ~/.ssh/id_rsa" for e in events)


def test_a_key_after_many_harmless_paths_is_still_blocked(state: Path, project: Path) -> None:
    _write_policy(state)
    padding = " ".join(f"src/f{n}.txt" for n in range(200))
    _, stdout, _, events = _run(state, _payload(project, "Bash", command=f"cat {padding} ~/.ssh/id_rsa"))
    assert _denial(stdout)
    # The log keeps every deny but caps the allowed paths of one call.
    assert len(events) == MAX_LOGGED_PER_CALL
    assert events[-1].decision is Decision.DENY


def test_missing_policy_falls_back_to_the_builtin_secrets_list(
    state: Path, project: Path, home: Path
) -> None:
    _, stdout, stderr, events = _run(
        state, _payload(project, "Read", file_path=str(home / ".aws" / "credentials"))
    )
    assert _denial(stdout)
    assert events[0].rule_id == "builtin-protect-secrets"
    assert events[0].policy_revision == "builtin"
    assert "built-in" in stderr
    _, stdout, _, _ = _run(state, _payload(project, "Read", file_path="src/main.py"))
    assert stdout == ""


def test_broken_policy_in_monitor_mode_logs_but_does_not_block(
    state: Path, project: Path, home: Path
) -> None:
    (state / eventlog.POLICY_NAME).write_text(json.dumps({"format": 1, "mode": "monitor", "rules": "oops"}))
    _, stdout, _, events = _run(
        state, _payload(project, "Read", file_path=str(home / ".aws" / "credentials"))
    )
    assert stdout == ""
    assert (events[0].decision, events[0].enforced) == (Decision.DENY, False)


def test_unreadable_json_policy_enforces_the_builtin_list(state: Path, project: Path, home: Path) -> None:
    (state / eventlog.POLICY_NAME).write_text("{not json")
    _, stdout, _, _ = _run(state, _payload(project, "Read", file_path=str(home / ".aws" / "credentials")))
    assert _denial(stdout)


@pytest.mark.parametrize("stdin", ["", "not json", "[1, 2]"])
def test_unreadable_input_lets_the_call_through(state: Path, stdin: str) -> None:
    _write_policy(state)
    code, stdout, _, events = _run(state, stdin)
    assert (code, stdout, events) == (0, "", [])


def test_tools_agentwatch_does_not_check_are_not_logged(state: Path, project: Path) -> None:
    _write_policy(state)
    _, stdout, _, events = _run(state, _payload(project, "WebFetch", url="https://example.com"))
    assert (stdout, events) == ("", [])


def test_unknown_agent_lets_the_call_through(state: Path, project: Path) -> None:
    code, stdout, stderr, _ = _run(state, _payload(project, "Read", file_path="x"), agent="nope")
    assert (code, stdout) == (0, "")
    assert "usage" in stderr


def test_block_still_happens_when_the_log_cannot_be_written(state: Path, project: Path, home: Path) -> None:
    _write_policy(state)
    (state / eventlog.LOG_NAME).mkdir()  # a folder where the log file should be
    payload = _payload(project, "Read", file_path=str(home / ".ssh" / "id_rsa"))
    stdout, stderr = io.StringIO(), io.StringIO()
    code = run("claude-code", io.StringIO(json.dumps(payload)), stdout, stderr, str(state))
    assert code == 0
    assert _denial(stdout.getvalue())
    assert "could not write the event log" in stderr.getvalue()


def test_main_rejects_missing_agent_argument(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2
    assert "usage" in capsys.readouterr().err


def test_hook_runs_as_its_own_process(state: Path, project: Path, home: Path, tmp_path: Path) -> None:
    _write_policy(state)
    payload = json.dumps(_payload(project, "Read", file_path=str(home / ".ssh" / "id_rsa")))
    result = subprocess.run(
        [sys.executable, "-c", "from agentwatch.hook.main import main; main()", "claude-code"],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
        env={"HOME": str(home), eventlog.STATE_DIR_ENV: str(state), "PATH": "/usr/bin:/bin"},
    )
    assert result.returncode == 0, result.stderr
    assert _denial(result.stdout)
    assert [e.rule_id for e in eventlog.read(str(state))] == ["protect-keys"]
