# Starlette's TestClient is typed against httpx2, which isn't installed (we use httpx),
# so pyright can't see its response types here.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from agentwatch.core.event import Action, Decision, Event, Mode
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
def secret(engine: Engine) -> str:
    return rotate_enroll_secret(engine)


def _enroll(client: TestClient, secret: str, hostname: str = "priya-mbp") -> dict[str, str]:
    response = client.post(
        "/api/v1/enroll",
        json={"secret": secret, "hostname": hostname, "os_user": "priya", "agent_version": "0.1.0"},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def device(client: TestClient, secret: str) -> dict[str, str]:
    return _enroll(client, secret)


def _auth(device: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {device['device_key']}"}


def _event(n: int = 0, **overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "agent": "claude-code",
        "tool": "Read",
        "action": Action.READ,
        "path": f"/home/priya/secrets/key{n}",
        "cwd": "/home/priya/app",
        "decision": Decision.DENY,
        "enforced": True,
        "mode": Mode.ENFORCE,
        "rule_id": "protect-keys",
        "policy_revision": "1",
        "user": "priya",
    }
    data: dict[str, Any] = json.loads(Event(**fields).to_json_line())
    data.update(overrides)  # applied after building, so tests can send values Event would refuse
    return data


# Enrollment


def test_enroll_returns_a_device_key_stored_only_as_a_hash(
    client: TestClient, secret: str, engine: Engine
) -> None:
    device = _enroll(client, secret)
    assert len(device["device_key"]) >= 40
    with engine.connect() as conn:
        row = conn.execute(text("SELECT id, key_hash, hostname, os_user FROM devices")).one()
    assert (row.id, row.hostname, row.os_user) == (device["device_id"], "priya-mbp", "priya")
    assert device["device_key"] not in row.key_hash


def test_enroll_with_a_wrong_secret_is_refused(client: TestClient, secret: str) -> None:
    response = client.post(
        "/api/v1/enroll",
        json={"secret": "wrong", "hostname": "h", "os_user": "u", "agent_version": "0.1.0"},
    )
    assert response.status_code == 403


def test_enroll_before_any_secret_exists_is_refused(client: TestClient) -> None:
    response = client.post(
        "/api/v1/enroll",
        json={"secret": "anything", "hostname": "h", "os_user": "u", "agent_version": "0.1.0"},
    )
    assert response.status_code == 403
    assert "enroll-secret" in response.json()["detail"]


def test_rotating_the_secret_stops_new_enrollments_but_keeps_devices(
    client: TestClient, secret: str, engine: Engine
) -> None:
    device = _enroll(client, secret)
    new_secret = rotate_enroll_secret(engine)
    assert new_secret != secret
    old = client.post(
        "/api/v1/enroll", json={"secret": secret, "hostname": "h", "os_user": "u", "agent_version": "0"}
    )
    assert old.status_code == 403
    assert (
        client.post("/api/v1/heartbeat", json={"agent_version": "0.1.0"}, headers=_auth(device)).status_code
        == 204
    )


def test_api_needs_no_browser_origin(client: TestClient, secret: str) -> None:
    del client.headers["Origin"]
    _enroll(client, secret)


# Authentication


@pytest.mark.parametrize("header", [None, "Bearer nope", "Basic abc"])
def test_device_calls_need_a_valid_key(client: TestClient, header: str | None) -> None:
    headers = {"Authorization": header} if header else {}
    assert client.get("/api/v1/policy", headers=headers).status_code == 401
    assert client.post("/api/v1/events", json={"events": []}, headers=headers).status_code == 401
    assert client.post("/api/v1/heartbeat", json={}, headers=headers).status_code == 401


# Policy


def test_policy_is_404_until_one_is_saved(client: TestClient, device: dict[str, str]) -> None:
    assert client.get("/api/v1/policy", headers=_auth(device)).status_code == 404


def test_policy_returns_the_latest_compiled_version_with_an_etag(
    client: TestClient, device: dict[str, str], engine: Engine
) -> None:
    save_policy(engine, POLICY, author="priya", note="v1")
    save_policy(engine, POLICY.replace("protect-keys", "protect-keys-2"), author="priya", note="v2")
    response = client.get("/api/v1/policy", headers=_auth(device))
    assert response.status_code == 200
    assert response.headers["etag"] == '"v2"'
    body = response.json()
    assert body["revision"] == "2"
    assert body["rules"][0]["id"] == "protect-keys-2"


def test_policy_is_304_when_the_laptop_already_has_it(
    client: TestClient, device: dict[str, str], engine: Engine
) -> None:
    save_policy(engine, POLICY, author="priya", note="v1")
    headers = {**_auth(device), "If-None-Match": '"v1"'}
    response = client.get("/api/v1/policy", headers=headers)
    assert response.status_code == 304
    save_policy(engine, POLICY, author="priya", note="v2")
    assert client.get("/api/v1/policy", headers=headers).status_code == 200


# Events


def _upload(client: TestClient, device: dict[str, str], events: list[Any]) -> Any:
    return client.post("/api/v1/events", json={"events": events}, headers=_auth(device))


def test_upload_stores_events_under_the_sending_device(
    client: TestClient, device: dict[str, str], engine: Engine
) -> None:
    event = _event(1, device_id="someone-else")
    response = _upload(client, device, [event])
    assert response.json() == {"accepted": 1, "duplicates": 0, "invalid": 0}
    with engine.connect() as conn:
        row = conn.execute(text("SELECT id, device_id, user, path, decision, enforced FROM events")).one()
    assert row.id == event["id"]
    assert row.device_id == device["device_id"]
    assert (row.user, row.path, row.decision, row.enforced) == ("priya", event["path"], "deny", 1)


def test_upload_drops_events_it_already_has(client: TestClient, device: dict[str, str]) -> None:
    events = [_event(1), _event(2)]
    _upload(client, device, events)
    response = _upload(client, device, [*events, _event(3), _event(3) | {"id": events[0]["id"]}])
    assert response.json() == {"accepted": 1, "duplicates": 3, "invalid": 0}


def test_upload_skips_invalid_events_and_keeps_the_rest(client: TestClient, device: dict[str, str]) -> None:
    bad = [
        {"id": "evt_x"},
        _event(1) | {"action": "launch"},
        _event(2) | {"ts": "yesterday"},
        _event(3) | {"path": "x" * 5000},
        "not an object",
    ]
    response = _upload(client, device, [*bad, _event(4)])
    assert response.json() == {"accepted": 1, "duplicates": 0, "invalid": 5}


def test_upload_of_more_than_500_events_is_refused(client: TestClient, device: dict[str, str]) -> None:
    assert _upload(client, device, [_event(n) for n in range(501)]).status_code == 413


def test_upload_over_2_mb_is_refused(client: TestClient, device: dict[str, str]) -> None:
    body = b'{"events": [], "pad": "' + b"x" * 2_100_000 + b'"}'
    response = client.post(
        "/api/v1/events", content=body, headers={**_auth(device), "Content-Type": "application/json"}
    )
    assert response.status_code == 413


def test_upload_body_must_be_json_with_an_events_list(client: TestClient, device: dict[str, str]) -> None:
    response = client.post("/api/v1/events", content=b"nope", headers=_auth(device))
    assert response.status_code == 400
    response = client.post("/api/v1/events", json={"events": "x"}, headers=_auth(device))
    assert response.status_code == 400


def test_event_time_is_stored_in_utc(client: TestClient, device: dict[str, str], engine: Engine) -> None:
    local = datetime(2026, 12, 10, 15, 2, tzinfo=UTC) + timedelta(hours=5, minutes=30)
    event = _event(1, ts=local.replace(tzinfo=None).isoformat() + "+05:30")
    _upload(client, device, [event])
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT ts FROM events")).scalar_one()
    assert str(stored).startswith("2026-12-10 15:02:00")


# Heartbeat


def test_heartbeat_records_version_and_policy(
    client: TestClient, device: dict[str, str], engine: Engine
) -> None:
    response = client.post(
        "/api/v1/heartbeat", json={"agent_version": "0.2.0", "policy_revision": "7"}, headers=_auth(device)
    )
    assert response.status_code == 204
    with engine.connect() as conn:
        row = conn.execute(text("SELECT agent_version, policy_revision, last_seen_at FROM devices")).one()
    assert (row.agent_version, row.policy_revision) == ("0.2.0", "7")
    assert row.last_seen_at is not None


def test_heartbeat_records_the_os_and_keeps_it_when_an_older_daemon_leaves_it_out(
    client: TestClient, device: dict[str, str], engine: Engine
) -> None:
    client.post(
        "/api/v1/heartbeat", json={"agent_version": "0.2.0", "os": "macOS 15.2"}, headers=_auth(device)
    )
    client.post("/api/v1/heartbeat", json={"agent_version": "0.2.0"}, headers=_auth(device))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT os FROM devices")).scalar_one() == "macOS 15.2"


def test_only_a_successful_heartbeat_updates_the_heartbeat_time(
    client: TestClient, device: dict[str, str], engine: Engine
) -> None:
    headers = _auth(device)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT last_seen_at FROM devices")).scalar_one() is None
    response = client.post("/api/v1/heartbeat", headers=headers, json={"agent_version": "0.2.0"})
    assert response.status_code == 204
    with engine.connect() as conn:
        last_heartbeat = conn.execute(text("SELECT last_seen_at FROM devices")).scalar_one()
    assert last_heartbeat is not None
    assert client.get("/api/v1/policy", headers=headers).status_code == 404
    assert client.post("/api/v1/events", headers=headers, json={"events": [_event()]}).json()["accepted"] == 1
    assert client.post("/api/v1/heartbeat", headers=headers, json={}).status_code == 422
    with engine.connect() as conn:
        assert conn.execute(text("SELECT last_seen_at FROM devices")).scalar_one() == last_heartbeat
