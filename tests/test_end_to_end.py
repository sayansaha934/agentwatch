"""The whole M3 device path with real processes.

A server on localhost, then on the "laptop": enroll, the daemon pulls the policy,
the hook blocks a file, and the daemon ships that event to the server.
"""

import json
import os
import pwd
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from agentwatch import __version__
from agentwatch.core import eventlog
from agentwatch.server.db import create_admin, make_engine, migrate, rotate_enroll_secret, save_policy

CLI = [sys.executable, "-c", "from agentwatch.cli import main; main()"]
HOOK = [sys.executable, "-c", "from agentwatch.hook.main import main; main()", "claude-code"]

POLICY = """\
format: 1
mode: enforce
default: allow
rules:
  - id: protect-keys
    actions: [read, write, delete]
    paths: ["~/secrets/**"]
    decision: deny
    message: Keys are off limits.
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def server(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    db = tmp_path / "server.db"
    port = _free_port()
    proc = subprocess.Popen(
        [*CLI, "server", "run", "--db", str(db), "--port", str(port), "--allow-http"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                httpx.get(f"{url}/login", timeout=0.5)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            proc.kill()
            pytest.fail(f"server did not start: {proc.stderr.read().decode() if proc.stderr else ''}")
        yield url, db
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _run(cmd: list[str], env: dict[str, str], stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, env=env, timeout=60, check=False)


def test_policy_reaches_the_laptop_and_the_block_reaches_the_server(
    server: tuple[str, Path], tmp_path: Path
) -> None:
    url, db = server
    engine = make_engine(str(db))
    migrate(engine)
    secret = rotate_enroll_secret(engine)
    save_policy(engine, POLICY, author="priya", note="Block keys")

    home = tmp_path / "home"
    (home / "secrets").mkdir(parents=True)
    (home / "code" / "app" / ".git").mkdir(parents=True)
    state = tmp_path / "state"
    env = {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin",
        eventlog.STATE_DIR_ENV: str(state),
        "AGENTWATCH_ENROLL_SECRET": secret,
    }

    enrolled = _run([*CLI, "enroll", "--server", url, "--allow-http"], env)
    assert enrolled.returncode == 0, enrolled.stderr
    assert "WARNING" in enrolled.stderr

    synced = _run([*CLI, "daemon", "--once"], env)
    assert synced.returncode == 0, synced.stderr
    policy = json.loads((state / eventlog.POLICY_NAME).read_text())
    assert policy["revision"] == "1"

    payload = {
        "session_id": "s1",
        "cwd": str(home / "code" / "app"),
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": str(home / "secrets" / "key")},
    }
    hooked = _run(HOOK, env, json.dumps(payload))
    assert hooked.returncode == 0, hooked.stderr
    reason = json.loads(hooked.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "protect-keys" in reason

    shipped = _run([*CLI, "daemon", "--once"], env)
    assert shipped.returncode == 0, shipped.stderr
    with engine.connect() as conn:
        event = conn.execute(
            text(
                "SELECT e.id, e.rule_id, e.decision, e.policy_revision, d.policy_revision AS applied "
                "FROM events e JOIN devices d ON d.id = e.device_id"
            )
        ).one()
    assert event.id in reason  # the id in the block message finds the event on the server
    assert (event.rule_id, event.decision, event.policy_revision, event.applied) == (
        "protect-keys",
        "deny",
        "1",
        "1",
    )

    # S3: the lead finds the block by user and time window, then by the id in the message.
    create_admin(engine, "lead", "correct horse battery")
    with httpx.Client(base_url=url, headers={"Origin": url}) as browser:
        login = browser.post("/login", data={"username": "lead", "password": "correct horse battery"})
        assert login.status_code == 303
        now = datetime.now(UTC)
        window = {
            "user": pwd.getpwuid(os.getuid()).pw_name,
            "start": (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M"),
            "end": (now + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M"),
        }
        found = browser.get("/events", params=window)
        assert f'href="/events/{event.id}"' in found.text
        detail = browser.get(f"/events/{event.id}")
        assert detail.status_code == 200
        assert str(home / "secrets" / "key") in detail.text
        assert "Keys are off limits." in detail.text

        # S4: the lead can see the daemon's heartbeat and compare its build with the rollout target.
        fleet = browser.get("/fleet")
        assert fleet.status_code == 200
        assert f"1 on {__version__}" in fleet.text
        assert ">ok</td>" in fleet.text
        assert ">Unknown</td>" not in fleet.text
        assert browser.post("/fleet", data={"expected_version": "9.9.9-abcdef1"}).status_code == 303
        assert ">outdated</td>" in browser.get("/fleet").text
