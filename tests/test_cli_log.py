import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentwatch.cli import app
from agentwatch.cli.log import parse_since
from agentwatch.core import eventlog
from agentwatch.core.event import Action, Decision, Event, Mode

runner = CliRunner()
NOW = datetime.now(UTC)


def _event(minutes_ago: int, **overrides: object) -> Event:
    fields: dict[str, object] = {
        "agent": "claude-code",
        "tool": "Read",
        "action": Action.READ,
        "path": f"/home/dev/project/{minutes_ago}.txt",
        "cwd": "/home/dev/project",
        "decision": Decision.ALLOW,
        "enforced": True,
        "mode": Mode.ENFORCE,
        "rule_id": "project-files",
        "policy_revision": "7",
        "ts": (NOW - timedelta(minutes=minutes_ago)).isoformat(timespec="milliseconds"),
    }
    fields.update(overrides)
    return Event(**fields)  # type: ignore[arg-type]


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(eventlog.STATE_DIR_ENV, str(tmp_path))
    eventlog.append(
        [
            _event(300),
            _event(90, decision=Decision.DENY, rule_id="protect-keys", path="/home/dev/secrets/key"),
            _event(30, decision=Decision.DENY, enforced=False, mode=Mode.MONITOR, rule_id="protect-keys"),
            _event(5, tool="Bash", action=Action.EXEC, command="make test"),
        ],
        str(tmp_path),
    )
    return tmp_path


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("45s", timedelta(seconds=45)),
        ("30m", timedelta(minutes=30)),
        ("2h", timedelta(hours=2)),
        ("7d", timedelta(days=7)),
        (" 3H ", timedelta(hours=3)),
    ],
)
def test_parse_since(text: str, expected: timedelta) -> None:
    assert parse_since(text) == expected


@pytest.mark.parametrize("text", ["", "2", "h", "2w", "-1h", "1.5h"])
def test_parse_since_rejects_bad_input(text: str) -> None:
    with pytest.raises(ValueError, match="like 30m, 2h or 7d"):
        parse_since(text)


def test_log_shows_recent_events_oldest_first(state: Path) -> None:
    result = runner.invoke(app, ["log", "--since", "2h"])
    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert len(lines) == 3
    assert "deny" in lines[0] and "protect-keys" in lines[0] and "/home/dev/secrets/key" in lines[0]
    assert "logged only" in lines[1]
    assert "make test" in lines[2]


def test_log_filters_by_decision(state: Path) -> None:
    result = runner.invoke(app, ["log", "--since", "1d", "--decision", "deny"])
    assert result.exit_code == 0, result.output
    assert len(result.output.strip().splitlines()) == 2


def test_log_finds_an_event_by_id_from_a_block_message(state: Path) -> None:
    wanted = list(eventlog.read(str(state)))[1]
    result = runner.invoke(app, ["log", "--id", wanted.id, "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == json.loads(wanted.to_json_line())


def test_log_json_prints_one_object_per_line(state: Path) -> None:
    result = runner.invoke(app, ["log", "--since", "1d", "--rule", "protect-keys", "--json"])
    rows = [json.loads(line) for line in result.output.splitlines()]
    assert [r["rule_id"] for r in rows] == ["protect-keys", "protect-keys"]


def test_log_says_so_when_nothing_matches(state: Path) -> None:
    result = runner.invoke(app, ["log", "--since", "1m"])
    assert result.exit_code == 0
    assert "No events" in result.output


def test_log_rejects_a_bad_since(state: Path) -> None:
    result = runner.invoke(app, ["log", "--since", "soon"])
    assert result.exit_code == 2
    assert "like 30m, 2h or 7d" in result.output
