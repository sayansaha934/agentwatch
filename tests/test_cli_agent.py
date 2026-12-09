from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentwatch.cli import app
from agentwatch.core import eventlog

runner = CliRunner()


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(eventlog.STATE_DIR_ENV, str(tmp_path))
    return tmp_path


def test_enroll_refuses_plain_http_without_the_flag(state: Path) -> None:
    result = runner.invoke(app, ["enroll", "--server", "http://aw.local:8080", "--secret", "s"])
    assert result.exit_code == 1
    assert "--allow-http" in result.output
    assert not (state / "device.json").exists()


def test_enroll_reports_an_unreachable_server(state: Path) -> None:
    result = runner.invoke(app, ["enroll", "--server", "http://127.0.0.1:9", "--secret", "s", "--allow-http"])
    assert result.exit_code == 1
    assert "Could not reach" in result.output


def test_enroll_reads_the_secret_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTWATCH_ENROLL_SECRET", "from-env")
    result = runner.invoke(app, ["enroll", "--server", "http://aw.local", "--allow-http"], input="")
    assert "Enrollment secret" not in result.output  # no prompt


def test_daemon_without_enrolling_says_how_to_fix() -> None:
    result = runner.invoke(app, ["daemon", "--once"])
    assert result.exit_code == 1
    assert "agentwatch enroll" in result.output
