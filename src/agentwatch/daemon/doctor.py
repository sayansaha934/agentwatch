"""`agentwatch doctor`: is this laptop protected, and if not, how to fix it.

Runs as the developer, without sudo. It reads only files anyone can read: the
install link, the policy, Claude Code's managed settings, and `daemon.status`,
which the daemon writes after each round because `device.json` is root-only.
"""

import json
import os
import shlex
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

from agentwatch.core import eventlog
from agentwatch.core.policy import Policy
from agentwatch.daemon.agent import DEVICE_FILE, STATUS_FILE
from agentwatch.hooksetup import SettingsError, installed_command, managed_settings_path, read_settings

PREFIX = "/opt/agentwatch"  # same as install.sh
STALE = timedelta(minutes=2)
INSTALL = "From the AgentWatch clone: sudo sh install.sh --server https://your-server"


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""


def _ago(moment: datetime, now: datetime) -> str:
    seconds = int((now - moment).total_seconds())
    if seconds < 120:
        return f"{seconds} seconds ago"
    if seconds < 7200:
        return f"{seconds // 60} minutes ago"
    return f"{seconds // 3600} hours ago"


def _restart(system: str) -> str:
    if system == "darwin":
        return (
            "sudo launchctl kickstart -k system/dev.agentwatch.daemon "
            "(log: /Library/Logs/AgentWatch/daemon.log)"
        )
    return "sudo systemctl restart agentwatch (log: journalctl -u agentwatch)"


def _installed(prefix: str) -> Check:
    current = os.path.join(prefix, "current")
    if os.path.isdir(current):
        return Check("Installed", True, os.path.basename(os.path.realpath(current)))
    return Check("Installed", False, f"{current} is missing", INSTALL)


def _enrolled(state_dir: str) -> Check:
    if os.path.exists(os.path.join(state_dir, DEVICE_FILE)):
        return Check("Enrolled", True, state_dir)
    return Check("Enrolled", False, "this laptop has no device key", INSTALL)


def _status(state_dir: str) -> dict[str, object] | None:
    try:
        with open(os.path.join(state_dir, STATUS_FILE), encoding="utf-8") as fh:
            data: object = json.load(fh)
    except (OSError, ValueError):
        return None
    status = _mapping(data)
    return status or None


def _mapping(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _time(value: object) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _daemon(status: dict[str, object] | None, now: datetime, system: str) -> Check:
    updated = _time(status.get("updated_at")) if status else None
    if updated is None:
        return Check("Daemon running", False, "it has never run", _restart(system))
    if now - updated > STALE:
        return Check("Daemon running", False, f"last active {_ago(updated, now)}", _restart(system))
    return Check("Daemon running", True, f"last active {_ago(updated, now)}")


def _hook(settings_path: Path) -> Check:
    fix = f"sudo agentwatch hook install --command {PREFIX}/current/bin/agentwatch-hook"
    try:
        command = installed_command(read_settings(settings_path))
    except SettingsError as exc:
        return Check("Hook installed", False, str(exc), fix)
    if command is None:
        return Check("Hook installed", False, f"no AgentWatch hook in {settings_path}", fix)
    program = shlex.split(command)[0]
    if not os.access(program, os.X_OK):
        return Check("Hook installed", False, f"{program} doesn't exist or can't run", fix)
    return Check("Hook installed", True, str(settings_path))


def _server(status: dict[str, object] | None, now: datetime) -> Check:
    if status is None:
        return Check("Server reachable", False, "the daemon hasn't run yet", "Fix the daemon first")
    server = str(status.get("server", "the server"))
    fix = f"Check that {server} is up and that this laptop can reach it: curl -sI {server}/login"
    errors = _mapping(status.get("errors"))
    if errors:
        detail = "; ".join(f"{task}: {message}" for task, message in errors.items())
        return Check("Server reachable", False, detail, fix)
    contact = _time(_mapping(status.get("last_ok")).get("policy"))
    if contact is None or now - contact > STALE:
        when = _ago(contact, now) if contact else "never"
        return Check("Server reachable", False, f"{server}: last contact {when}", fix)
    return Check("Server reachable", True, f"{server}, last contact {_ago(contact, now)}")


def _policy(state_dir: str) -> Check:
    path = eventlog.policy_path(state_dir)
    fix = (
        "Save a policy on the server's Policies page; the daemon fetches it within 30 seconds. "
        "Until then the built-in protection applies."
    )
    if not os.path.exists(path):
        return Check("Policy", False, "none fetched yet", fix)
    try:
        policy = Policy.load(path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return Check("Policy", False, str(exc), fix)
    return Check("Policy", True, f"version {policy.revision}, {policy.mode.value}")


def run_checks(
    *, prefix: str, state_dir: str, settings_path: Path, now: datetime, system: str
) -> list[Check]:
    installed = _installed(prefix)
    if not installed.ok:
        return [installed]  # nothing else can work; one clear fix
    status = _status(state_dir)
    return [
        installed,
        _enrolled(state_dir),
        _daemon(status, now, system),
        _hook(settings_path),
        _server(status, now),
        _policy(state_dir),
    ]


def doctor_checks(now: datetime) -> list[Check]:
    return run_checks(
        prefix=PREFIX,
        state_dir=eventlog.state_dir(),
        settings_path=managed_settings_path(),
        now=now,
        system=sys.platform,
    )
