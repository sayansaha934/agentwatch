import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentwatch.cli import app
from agentwatch.core.policy import Policy

RULES = """\
format: 1
mode: {mode}
default: allow
rules:
  - id: allow-build
    actions: [write, delete]
    paths: ["${{PROJECT}}/build/**"]
    decision: allow
  - id: protect-ssh
    actions: [read, write, delete]
    paths: ["~/.ssh/**"]
    decision: deny
    message: SSH keys are off limits.
"""

runner = CliRunner()


@pytest.fixture
def rules_file(tmp_path: Path) -> Path:
    file = tmp_path / "rules.yaml"
    file.write_text(RULES.format(mode="enforce"))
    return file


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path.resolve() / "home"
    (home / ".ssh").mkdir(parents=True)
    return home


def test_validate_accepts_good_file(rules_file: Path) -> None:
    result = runner.invoke(app, ["policy", "validate", str(rules_file)])
    assert result.exit_code == 0, result.output
    assert "2 rules" in result.output
    assert "enforce" in result.output


def test_validate_reports_errors_and_fails(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(RULES.format(mode="enforce").replace("[read, write, delete]", "[raed]"))
    result = runner.invoke(app, ["policy", "validate", str(bad)])
    assert result.exit_code == 1
    assert "rule 2 (protect-ssh): actions.0" in result.output


def test_test_command_shows_blocking_rule(rules_file: Path, home: Path) -> None:
    result = runner.invoke(
        app,
        [
            "policy",
            "test",
            str(rules_file),
            "--action",
            "read",
            "--path",
            "~/.ssh/id_rsa",
            "--home",
            str(home),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "deny (blocked)" in result.output
    assert "protect-ssh" in result.output
    assert "SSH keys are off limits." in result.output
    assert str(home / ".ssh" / "id_rsa") in result.output


def test_test_command_explains_monitor_mode(tmp_path: Path, home: Path) -> None:
    file = tmp_path / "monitor.yaml"
    file.write_text(RULES.format(mode="monitor"))
    result = runner.invoke(
        app, ["policy", "test", str(file), "-a", "read", "-p", "~/.ssh/id_rsa", "--home", str(home)]
    )
    assert "deny (logged only, policy is in monitor mode)" in result.output


def test_test_command_uses_cwd_for_project(rules_file: Path, home: Path) -> None:
    project = home / "app"
    (project / ".git").mkdir(parents=True)
    result = runner.invoke(
        app,
        [
            "policy",
            "test",
            str(rules_file),
            "-a",
            "write",
            "-p",
            "build/x.js",
            "--cwd",
            str(project),
            "--home",
            str(home),
        ],
    )
    assert "allow-build" in result.output


def test_test_command_reports_default_when_no_rule_matches(rules_file: Path, home: Path) -> None:
    result = runner.invoke(
        app, ["policy", "test", str(rules_file), "-a", "read", "-p", "/etc/hosts", "--home", str(home)]
    )
    assert "(no rule matched; policy default)" in result.output


def test_test_command_rejects_unknown_action(rules_file: Path) -> None:
    result = runner.invoke(app, ["policy", "test", str(rules_file), "-a", "teleport", "-p", "/x"])
    assert result.exit_code == 2


def test_compile_writes_json_core_can_load(rules_file: Path, tmp_path: Path) -> None:
    out = tmp_path / "policy.compiled.json"
    result = runner.invoke(app, ["policy", "compile", str(rules_file), "--output", str(out)])
    assert result.exit_code == 0, result.output
    policy = Policy.load(str(out))
    assert [r.id for r in policy.rules] == ["allow-build", "protect-ssh"]


def test_compile_prints_to_stdout_without_output(rules_file: Path) -> None:
    result = runner.invoke(app, ["policy", "compile", str(rules_file)])
    assert json.loads(result.stdout)["rules"][1]["id"] == "protect-ssh"


def test_compile_fails_on_invalid_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("format: 1\n")
    result = runner.invoke(app, ["policy", "compile", str(bad)])
    assert result.exit_code == 1


def test_default_prints_shipped_policy(tmp_path: Path) -> None:
    result = runner.invoke(app, ["policy", "default"])
    assert result.exit_code == 0
    file = tmp_path / "rules.yaml"
    file.write_text(result.stdout)
    assert runner.invoke(app, ["policy", "validate", str(file)]).exit_code == 0
