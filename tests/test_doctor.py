import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentwatch.cli import app
from agentwatch.core import eventlog
from agentwatch.daemon import doctor
from agentwatch.daemon.agent import DEVICE_FILE, STATUS_FILE
from agentwatch.hooksetup import add_hook, write_settings

NOW = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
POLICY: dict[str, object] = {"format": 1, "revision": "4", "mode": "enforce", "default": "allow", "rules": []}


class Laptop:
    """A healthy install in temporary folders; tests break one piece at a time."""

    def __init__(self, root: Path) -> None:
        self.prefix = root / "opt"
        self.state = root / "state"
        self.settings = root / "managed-settings.json"
        hook = self.prefix / "versions" / "0.0.1-abc1234" / "bin" / "agentwatch-hook"
        hook.parent.mkdir(parents=True)
        hook.write_text("#!/bin/sh\n")
        hook.chmod(0o755)
        (self.prefix / "current").symlink_to("versions/0.0.1-abc1234")
        self.state.mkdir()
        (self.state / DEVICE_FILE).write_text("{}")
        (self.state / eventlog.POLICY_NAME).write_text(json.dumps(POLICY))
        settings: dict[str, object] = {}
        add_hook(settings, command=f"{self.prefix}/current/bin/agentwatch-hook claude-code", matcher="*")
        write_settings(self.settings, settings)
        self.write_status()

    def write_status(self, *, age: timedelta = timedelta(seconds=10), **changes: object) -> None:
        at = (NOW - age).isoformat()
        status: dict[str, object] = {
            "server": "https://aw.example.com",
            "updated_at": at,
            "last_ok": {"policy": at, "events": at, "heartbeat": at},
            "errors": {},
        }
        status.update(changes)
        (self.state / STATUS_FILE).write_text(json.dumps(status))

    def check(self, system: str = "linux") -> dict[str, doctor.Check]:
        checks = doctor.run_checks(
            prefix=str(self.prefix),
            state_dir=str(self.state),
            settings_path=self.settings,
            now=NOW,
            system=system,
        )
        return {c.name: c for c in checks}


@pytest.fixture
def laptop(tmp_path: Path) -> Laptop:
    return Laptop(tmp_path)


def test_a_healthy_laptop_passes_every_check(laptop: Laptop) -> None:
    checks = laptop.check()
    assert list(checks) == [
        "Installed",
        "Enrolled",
        "Daemon running",
        "Hook installed",
        "Server reachable",
        "Policy",
    ]
    assert all(c.ok for c in checks.values()), checks
    assert checks["Installed"].detail == "0.0.1-abc1234"
    assert "https://aw.example.com" in checks["Server reachable"].detail
    assert checks["Policy"].detail == "version 4, enforce"


def test_not_installed(laptop: Laptop) -> None:
    (laptop.prefix / "current").unlink()
    checks = laptop.check()
    assert list(checks) == ["Installed"]  # the other checks would only repeat the same cause
    assert not checks["Installed"].ok
    assert "sudo sh install.sh" in checks["Installed"].fix


def test_not_enrolled(laptop: Laptop) -> None:
    (laptop.state / DEVICE_FILE).unlink()
    check = laptop.check()["Enrolled"]
    assert not check.ok
    assert "--server" in check.fix


@pytest.mark.parametrize(
    ("system", "fix"),
    [
        ("linux", "systemctl restart agentwatch"),
        ("darwin", "launchctl kickstart -k system/dev.agentwatch.daemon"),
    ],
)
def test_daemon_silent_for_minutes_says_how_to_restart_it(laptop: Laptop, system: str, fix: str) -> None:
    laptop.write_status(age=timedelta(minutes=10))
    check = laptop.check(system)["Daemon running"]
    assert not check.ok
    assert "10 minutes ago" in check.detail
    assert fix in check.fix


def test_daemon_never_ran(laptop: Laptop) -> None:
    (laptop.state / STATUS_FILE).unlink()
    checks = laptop.check()
    assert not checks["Daemon running"].ok
    assert not checks["Server reachable"].ok


def test_hook_missing_from_settings(laptop: Laptop) -> None:
    laptop.settings.write_text("{}")
    check = laptop.check()["Hook installed"]
    assert not check.ok
    assert "sudo agentwatch hook install --command" in check.fix


def test_hook_program_missing(laptop: Laptop) -> None:
    (laptop.prefix / "current" / "bin" / "agentwatch-hook").unlink()
    check = laptop.check()["Hook installed"]
    assert not check.ok
    assert "doesn't exist" in check.detail


def test_server_error_is_shown_with_the_fix(laptop: Laptop) -> None:
    laptop.write_status(errors={"policy": "[Errno 61] Connection refused"}, last_ok={})
    check = laptop.check()["Server reachable"]
    assert not check.ok
    assert "Connection refused" in check.detail
    assert "https://aw.example.com" in check.fix


def test_no_policy_yet(laptop: Laptop) -> None:
    (laptop.state / eventlog.POLICY_NAME).unlink()
    check = laptop.check()["Policy"]
    assert not check.ok
    assert check.detail == "none fetched yet"
    assert "Policies page" in check.fix


def test_command_prints_fixes_and_exits_1_on_failure(laptop: Laptop, monkeypatch: pytest.MonkeyPatch) -> None:
    (laptop.state / DEVICE_FILE).unlink()
    monkeypatch.setattr(doctor, "PREFIX", str(laptop.prefix))
    monkeypatch.setattr(doctor, "managed_settings_path", lambda: laptop.settings)
    monkeypatch.setenv(eventlog.STATE_DIR_ENV, str(laptop.state))
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert "FAIL  Enrolled" in result.output
    assert "Fix:" in result.output
    assert "ok    Hook installed" in result.output
