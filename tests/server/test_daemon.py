# Starlette's TestClient is typed against httpx2, which isn't installed (we use httpx),
# so pyright can't see its response types here.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from agentwatch import __version__
from agentwatch.core import eventlog
from agentwatch.core.event import Action, Decision, Event, Mode
from agentwatch.core.policy import Policy
from agentwatch.daemon.agent import (
    STATUS_FILE,
    Agent,
    EnrollError,
    check_server_url,
    enroll,
    installed_version,
    load_config,
    os_name,
)
from agentwatch.server.db import rotate_enroll_secret, save_policy

POLICY = """\
format: 1
mode: enforce
default: allow
rules:
  - id: protect-keys
    actions: [read]
    paths: ["~/secrets/**"]
    decision: deny
"""


@pytest.fixture
def state(tmp_path: Path) -> Path:
    folder = tmp_path / "state"
    folder.mkdir()
    return folder


@pytest.fixture
def agent(client: TestClient, engine: Engine, state: Path) -> Agent:
    secret = rotate_enroll_secret(engine)
    config = enroll("http://testserver", secret, allow_http=True, state_dir=str(state), client=client)
    client.headers["Authorization"] = f"Bearer {config.device_key}"
    return Agent(config, str(state), client)


def _event(n: int) -> Event:
    return Event(
        agent="claude-code",
        tool="Read",
        action=Action.READ,
        path=f"/home/priya/file{n}",
        cwd="/home/priya",
        decision=Decision.ALLOW,
        enforced=True,
        mode=Mode.ENFORCE,
        rule_id=None,
        policy_revision="1",
        user="priya",
    )


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608 - fixed names


# Server URL


@pytest.mark.parametrize("url", ["https://aw.example.com", "https://aw.example.com/"])
def test_https_urls_are_accepted(url: str) -> None:
    assert check_server_url(url, allow_http=False) == "https://aw.example.com"


def test_http_url_needs_allow_http() -> None:
    with pytest.raises(EnrollError, match="--allow-http"):
        check_server_url("http://aw.local:8080", allow_http=False)
    assert check_server_url("http://aw.local:8080", allow_http=True) == "http://aw.local:8080"


@pytest.mark.parametrize("url", ["ftp://aw", "aw.example.com", ""])
def test_other_urls_are_refused(url: str) -> None:
    with pytest.raises(EnrollError):
        check_server_url(url, allow_http=True)


# Enroll


def test_enroll_writes_a_private_device_file_and_opens_the_folder(agent: Agent, state: Path) -> None:
    device_file = state / "device.json"
    assert stat.S_IMODE(device_file.stat().st_mode) == 0o600
    saved = json.loads(device_file.read_text())
    assert saved["server"] == "http://testserver"
    assert saved["allow_http"] is True
    assert load_config(str(state)) == agent.config
    assert stat.S_IMODE(state.stat().st_mode) == 0o1777


def test_enroll_with_a_wrong_secret_says_why(client: TestClient, engine: Engine, state: Path) -> None:
    rotate_enroll_secret(engine)
    with pytest.raises(EnrollError, match="Wrong enrollment secret"):
        enroll("http://testserver", "wrong", allow_http=True, state_dir=str(state), client=client)
    assert not (state / "device.json").exists()


def test_load_config_without_enrolling_says_how_to_fix(state: Path) -> None:
    with pytest.raises(EnrollError, match="agentwatch enroll"):
        load_config(str(state))


# Policy


def test_sync_writes_the_policy_the_hook_loads(agent: Agent, engine: Engine, state: Path) -> None:
    assert agent.sync_policy() is False  # nothing saved on the server yet
    save_policy(engine, POLICY, author="priya", note="v1")
    assert agent.sync_policy() is True
    policy_file = state / eventlog.POLICY_NAME
    assert Policy.load(str(policy_file)).revision == "1"
    assert stat.S_IMODE(policy_file.stat().st_mode) == 0o644
    assert agent.sync_policy() is False  # 304: unchanged
    save_policy(engine, POLICY, author="priya", note="v2")
    assert agent.sync_policy() is True
    assert Policy.load(str(policy_file)).revision == "2"


def test_sync_keeps_the_old_policy_if_the_server_sends_a_broken_one(agent: Agent, state: Path) -> None:
    policy_file = state / eventlog.POLICY_NAME
    policy_file.write_text(
        json.dumps({"format": 1, "revision": "5", "mode": "enforce", "default": "allow", "rules": []})
    )

    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"format": 99}, headers={"ETag": '"v6"'})

    agent.client = httpx.Client(base_url="http://testserver", transport=httpx.MockTransport(broken))
    with pytest.raises(ValueError, match="format"):
        agent.sync_policy()
    assert Policy.load(str(policy_file)).revision == "5"


# Events


def test_ship_sends_new_log_lines_once(agent: Agent, engine: Engine, state: Path) -> None:
    eventlog.append([_event(n) for n in range(3)], str(state))
    assert agent.ship_events() == 3
    assert agent.ship_events() == 0
    eventlog.append([_event(3)], str(state))
    assert agent.ship_events() == 1
    assert _count(engine, "events") == 4


def test_ship_sends_in_batches(agent: Agent, engine: Engine, state: Path) -> None:
    eventlog.append([_event(n) for n in range(1203)], str(state))
    assert agent.ship_events() == 1203
    assert _count(engine, "events") == 1203


def test_ship_resumes_after_a_restart(agent: Agent, client: TestClient, engine: Engine, state: Path) -> None:
    eventlog.append([_event(n) for n in range(2)], str(state))
    agent.ship_events()
    restarted = Agent(load_config(str(state)), str(state), client)
    eventlog.append([_event(2)], str(state))
    assert restarted.ship_events() == 1
    assert _count(engine, "events") == 3


def test_failed_upload_keeps_the_position(agent: Agent, engine: Engine, state: Path) -> None:
    eventlog.append([_event(1)], str(state))
    good_client = agent.client
    agent.client = httpx.Client(
        base_url="http://testserver", transport=httpx.MockTransport(lambda r: httpx.Response(503))
    )
    with pytest.raises(httpx.HTTPStatusError):
        agent.ship_events()
    agent.client = good_client
    assert agent.ship_events() == 1
    assert _count(engine, "events") == 1


# Heartbeat and the loop


def test_heartbeat_reports_version_and_applied_policy(agent: Agent, engine: Engine) -> None:
    save_policy(engine, POLICY, author="priya", note="v1")
    agent.sync_policy()
    agent.heartbeat()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT policy_revision FROM devices")).scalar_one() == "1"


def test_run_once_does_all_three_and_survives_a_server_outage(
    agent: Agent, engine: Engine, state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    save_policy(engine, POLICY, author="priya", note="v1")
    eventlog.append([_event(1)], str(state))
    agent.run(once=True)
    assert (state / eventlog.POLICY_NAME).exists()
    assert _count(engine, "events") == 1

    agent.client = httpx.Client(
        base_url="http://testserver",
        transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))),
    )
    agent.run(once=True)  # must not raise
    assert "down" in capsys.readouterr().err


def test_loop_checks_policy_every_30s_events_every_5s_heartbeat_every_60s(agent: Agent) -> None:
    now = [0.0]
    calls: list[tuple[str, float]] = []
    agent.sync_policy = lambda: calls.append(("policy", now[0])) or False  # type: ignore[method-assign]
    agent.ship_events = lambda: calls.append(("events", now[0])) or 0  # type: ignore[method-assign]
    agent.heartbeat = lambda: calls.append(("heartbeat", now[0]))  # type: ignore[method-assign]

    class Stop(Exception):
        pass

    def sleep(seconds: float) -> None:
        now[0] += seconds
        if now[0] > 61:
            raise Stop

    with pytest.raises(Stop):
        agent.run(sleep=sleep, clock=lambda: now[0])
    assert [t for name, t in calls if name == "policy"] == [0, 30, 60]
    assert [t for name, t in calls if name == "heartbeat"] == [0, 60]
    assert [t for name, t in calls if name == "events"] == [float(t) for t in range(0, 61, 5)]


# Status file for `agentwatch doctor`


def _status(state: Path) -> dict[str, Any]:
    return json.loads((state / STATUS_FILE).read_text())


def test_run_writes_a_status_file_anyone_can_read(agent: Agent, engine: Engine, state: Path) -> None:
    save_policy(engine, POLICY, author="priya", note="v1")
    agent.run(once=True)
    assert stat.S_IMODE((state / STATUS_FILE).stat().st_mode) == 0o644
    status = _status(state)
    assert status["server"] == "http://testserver"
    assert set(status["last_ok"]) == {"policy", "events", "heartbeat"}
    assert status["errors"] == {}
    assert datetime.fromisoformat(status["updated_at"]) > datetime.now(UTC) - timedelta(minutes=1)


def test_status_keeps_the_last_error_until_that_task_works_again(agent: Agent, state: Path) -> None:
    good_client = agent.client
    agent.client = httpx.Client(
        base_url="http://testserver",
        transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("server down"))),
    )
    agent.run(once=True)
    status = _status(state)
    assert "server down" in status["errors"]["policy"]
    assert "policy" not in status["last_ok"]

    agent.client = good_client
    agent.run(once=True)
    status = _status(state)
    assert status["errors"] == {}
    assert "policy" in status["last_ok"]


# Version and OS reported to the fleet page


def test_installed_version_is_the_install_label(tmp_path: Path) -> None:
    build = tmp_path / "opt" / "versions" / "0.0.1-abc1234"
    build.mkdir(parents=True)
    (tmp_path / "opt" / "current").symlink_to("versions/0.0.1-abc1234")
    assert installed_version(str(tmp_path / "opt" / "current")) == "0.0.1-abc1234"
    assert installed_version(str(build)) == "0.0.1-abc1234"


def test_installed_version_outside_an_install_is_the_package_version(tmp_path: Path) -> None:
    assert installed_version(str(tmp_path / ".venv")) == __version__


def test_os_name_on_linux_uses_os_release(tmp_path: Path) -> None:
    release = tmp_path / "os-release"
    release.write_text('NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\nID=ubuntu\n')
    assert os_name("linux", str(release)) == "Ubuntu 24.04.1 LTS"
    assert os_name("linux", str(tmp_path / "missing"))  # falls back to the kernel name


def test_os_name_on_macos() -> None:
    assert os_name("darwin").startswith("macOS")


def test_heartbeat_reports_the_install_label_and_os(agent: Agent, engine: Engine) -> None:
    agent.version = "0.0.1-abc1234"
    agent.heartbeat()
    with engine.connect() as conn:
        row = conn.execute(text("SELECT agent_version, os FROM devices")).one()
    assert row.agent_version == "0.0.1-abc1234"
    assert row.os
