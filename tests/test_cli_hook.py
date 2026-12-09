import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentwatch.cli import app
from agentwatch.hooksetup import managed_settings_path

runner = CliRunner()
USER_HOOK = {"matcher": "Bash", "hooks": [{"type": "command", "command": "/usr/local/bin/my-lint"}]}


@pytest.fixture
def settings(tmp_path: Path) -> Path:
    path = tmp_path / "managed-settings.json"
    path.write_text(json.dumps({"model": "opus", "hooks": {"PreToolUse": [USER_HOOK]}}))
    return path


def _install(settings: Path, *extra: str) -> None:
    result = runner.invoke(
        app, ["hook", "install", "--settings", str(settings), "--command", "/opt/aw/agentwatch-hook", *extra]
    )
    assert result.exit_code == 0, result.output


def test_install_adds_the_hook_and_keeps_other_settings(settings: Path) -> None:
    _install(settings)
    data = json.loads(settings.read_text())
    assert data["model"] == "opus"
    groups = data["hooks"]["PreToolUse"]
    assert groups[0] == USER_HOOK
    ours = groups[1]
    assert ours["matcher"] == "Read|Write|Edit|MultiEdit|NotebookEdit|LS|Glob|Grep|Bash"
    assert ours["hooks"] == [
        {"type": "command", "command": "/opt/aw/agentwatch-hook claude-code", "timeout": 10}
    ]


def test_install_twice_leaves_one_hook(settings: Path) -> None:
    _install(settings)
    _install(settings)
    groups = json.loads(settings.read_text())["hooks"]["PreToolUse"]
    assert len(groups) == 2


def test_install_creates_a_missing_file_and_folder(tmp_path: Path) -> None:
    path = tmp_path / "claude-code" / "managed-settings.json"
    _install(path)
    assert json.loads(path.read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"].endswith(
        "claude-code"
    )


def test_install_keeps_file_permissions(settings: Path) -> None:
    settings.chmod(0o600)
    _install(settings)
    assert settings.stat().st_mode & 0o777 == 0o600


def test_uninstall_removes_only_our_hook(settings: Path) -> None:
    _install(settings)
    result = runner.invoke(app, ["hook", "uninstall", "--settings", str(settings)])
    assert result.exit_code == 0, result.output
    assert json.loads(settings.read_text()) == {"model": "opus", "hooks": {"PreToolUse": [USER_HOOK]}}


def test_uninstall_drops_empty_hook_sections(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    _install(path)
    runner.invoke(app, ["hook", "uninstall", "--settings", str(path)])
    assert json.loads(path.read_text()) == {}


def test_uninstall_when_not_installed_changes_nothing(settings: Path) -> None:
    before = settings.read_text()
    result = runner.invoke(app, ["hook", "uninstall", "--settings", str(settings)])
    assert result.exit_code == 0
    assert "No AgentWatch hook" in result.output
    assert settings.read_text() == before


def test_status_reports_both_states(settings: Path) -> None:
    result = runner.invoke(app, ["hook", "status", "--settings", str(settings)])
    assert result.exit_code == 1
    _install(settings)
    result = runner.invoke(app, ["hook", "status", "--settings", str(settings)])
    assert result.exit_code == 0
    assert "/opt/aw/agentwatch-hook claude-code" in result.output


@pytest.mark.parametrize("content", ["{broken", "[1]", '{"hooks": []}', '{"hooks": {"PreToolUse": {}}}'])
def test_install_refuses_to_overwrite_a_file_it_does_not_understand(tmp_path: Path, content: str) -> None:
    path = tmp_path / "s.json"
    path.write_text(content)
    result = runner.invoke(app, ["hook", "install", "--settings", str(path)])
    assert result.exit_code == 1
    assert path.read_text() == content


def test_install_without_permission_says_how_to_fix(tmp_path: Path) -> None:
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        result = runner.invoke(app, ["hook", "install", "--settings", str(folder / "s.json")])
    finally:
        folder.chmod(0o700)
    assert result.exit_code == 1
    assert "sudo" in result.output


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("darwin", "/Library/Application Support/ClaudeCode/managed-settings.json"),
        ("linux", "/etc/claude-code/managed-settings.json"),
    ],
)
def test_managed_settings_path_per_platform(
    monkeypatch: pytest.MonkeyPatch, platform: str, expected: str
) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    assert str(managed_settings_path()) == expected


def test_install_quotes_a_command_path_with_spaces(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    result = runner.invoke(
        app,
        [
            "hook",
            "install",
            "--settings",
            str(path),
            "--command",
            "/Applications/Agent Watch/agentwatch-hook",
        ],
    )
    assert result.exit_code == 0, result.output
    command = json.loads(path.read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert command == "'/Applications/Agent Watch/agentwatch-hook' claude-code"
