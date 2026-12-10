# Starlette's TestClient is typed against httpx2, which isn't installed (we use httpx).
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from agentwatch.server import api, app
from agentwatch.server.db import rotate_enroll_secret

OLD = "0.0.1-88c5549"
NEW = "0.0.1-abcdef1"


def test_fleet_requires_admin_login(client: TestClient, engine: Engine) -> None:
    secret = rotate_enroll_secret(engine)
    device = _enroll(client, secret, "laptop")
    for response in (
        client.get("/fleet"),
        client.post("/fleet", data={"expected_version": NEW}, headers=device),
    ):
        assert response.status_code == 303
        assert response.headers["location"] == "/login"


def test_expected_version_can_be_saved_changed_and_cleared(logged_in: TestClient) -> None:
    assert "No devices enrolled" in logged_in.get("/fleet").text
    for value, expected in ((f" {NEW} ", NEW), (OLD, OLD), ("", "")):
        response = logged_in.post("/fleet", data={"expected_version": value})
        assert (response.status_code, response.headers["location"]) == (303, "/fleet")
        assert f'name="expected_version" value="{expected}"' in logged_in.get("/fleet").text


def test_invalid_and_cross_site_settings_leave_expected_version_intact(logged_in: TestClient) -> None:
    assert logged_in.post("/fleet", data={"expected_version": NEW}).status_code == 303
    oversized = logged_in.post("/fleet", data={"expected_version": "v" * 65})
    assert oversized.status_code == 422
    assert "64 characters" in oversized.text
    cross_site = logged_in.post(
        "/fleet", data={"expected_version": OLD}, headers={"Origin": "https://another.example"}
    )
    assert cross_site.status_code == 403
    assert f'name="expected_version" value="{NEW}"' in logged_in.get("/fleet").text


def _enroll(client: TestClient, secret: str, hostname: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/enroll",
        json={"secret": secret, "hostname": hostname, "os_user": "priya", "agent_version": OLD},
    )
    assert response.status_code == 201
    return {"Authorization": f"Bearer {response.json()['device_key']}"}


def _device_row(html: str, hostname: str) -> str:
    return next(row for row in re.findall(r"<tr>.*?</tr>", html, re.DOTALL) if f">{hostname}</td>" in row)


def test_fleet_tracks_a_rollout_and_the_heartbeat_cutoff(
    logged_in: TestClient, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    seen = now - timedelta(minutes=15)
    monkeypatch.setattr(api, "utcnow", lambda: seen)
    monkeypatch.setattr(app, "utcnow", lambda: now)
    secret = rotate_enroll_secret(engine)
    mac = _enroll(logged_in, secret, "mac")
    linux = _enroll(logged_in, secret, "linux")
    _enroll(logged_in, secret, "no-heartbeat")
    heartbeat = {"agent_version": OLD, "policy_revision": "7", "os": "Ubuntu 24.04"}
    assert logged_in.post("/api/v1/heartbeat", headers=linux, json=heartbeat).status_code == 204
    seen += timedelta(seconds=1)
    assert (
        logged_in.post("/api/v1/heartbeat", headers=mac, json={**heartbeat, "os": "macOS 15.2"}).status_code
        == 204
    )
    page = logged_in.get("/fleet").text
    assert ">ok</td>" in _device_row(page, "mac")
    assert ">silent</td>" in _device_row(page, "linux")
    assert (now - timedelta(minutes=15)).isoformat() in _device_row(page, "linux")
    assert ">silent</td>" in _device_row(page, "no-heartbeat")
    assert "Never" in _device_row(page, "no-heartbeat")

    assert logged_in.post("/fleet", data={"expected_version": NEW}).status_code == 303
    page = logged_in.get("/fleet").text
    assert ">outdated</td>" in _device_row(page, "mac")
    assert ">silent</td>" in _device_row(page, "linux")
    assert f"3 on {OLD}" in page
    assert "2 silent" in page

    seen = now
    assert (
        logged_in.post(
            "/api/v1/heartbeat", headers=mac, json={**heartbeat, "agent_version": NEW, "os": "macOS 15.2"}
        ).status_code
        == 204
    )
    page = logged_in.get("/fleet").text
    row = _device_row(page, "mac")
    for cell in ("priya", "macOS 15.2", NEW, "7", "ok"):
        assert f">{cell}</td>" in row
    assert now.isoformat() in row
    assert f"1 on {NEW}" in page
    assert f"2 on {OLD}" in page


def test_fleet_escapes_device_reported_fields(logged_in: TestClient, engine: Engine) -> None:
    secret = rotate_enroll_secret(engine)
    headers = _enroll(logged_in, secret, "<b>laptop</b>")
    assert (
        logged_in.post(
            "/api/v1/heartbeat",
            headers=headers,
            json={"agent_version": "<b>build</b>", "os": "<b>OS</b>"},
        ).status_code
        == 204
    )
    page = logged_in.get("/fleet").text
    for field in ("laptop", "build", "OS"):
        assert f"&lt;b&gt;{field}&lt;/b&gt;" in page
        assert f"<b>{field}</b>" not in page
