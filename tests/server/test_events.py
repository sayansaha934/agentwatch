# Starlette's TestClient is typed against httpx2, which isn't installed (we use httpx),
# so pyright can't see its response types here.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from agentwatch.server.models import Device, Event

T0 = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)


def _add(engine: Engine, *events: Mapping[str, object]) -> None:
    with Session(engine) as db:
        if db.get(Device, "dev-1") is None:
            db.add(
                Device(id="dev-1", key_hash="h", hostname="priya-mbp", os_user="priya", agent_version="0.1.0")
            )
        for n, fields in enumerate(events):
            row: dict[str, object] = {
                "id": f"evt_{n:024x}",
                "device_id": "dev-1",
                "ts": T0,
                "received_at": T0,
                "user": "priya",
                "agent": "claude-code",
                "agent_version": "2.0.1",
                "tool": "Read",
                "action": "read",
                "path": f"/Users/priya/secrets/key{n}",
                "cwd": "/Users/priya/app",
                "decision": "deny",
                "enforced": True,
                "mode": "enforce",
                "rule_id": "protect-keys",
                "policy_revision": "3",
                "message": "Keys are off limits.",
                "command": "",
                "session_id": "s1",
            }
            row.update(fields)
            db.add(Event(**row))
        db.commit()


def _search(client: TestClient, **params: str) -> str:
    response = client.get("/events", params=params)
    assert response.status_code == 200, response.text
    return response.text


def test_event_pages_need_login(client: TestClient) -> None:
    assert client.get("/events").headers["location"] == "/login"
    assert client.get("/events/evt_x").headers["location"] == "/login"


def test_search_by_user_and_time_window(logged_in: TestClient, engine: Engine) -> None:
    _add(
        engine,
        {"path": "/in-window"},
        {"path": "/too-early", "ts": T0 - timedelta(hours=2)},
        {"path": "/too-late", "ts": T0 + timedelta(hours=2)},
        {"path": "/other-user", "user": "arjun"},
    )
    page = _search(logged_in, user="priya", start="2026-12-10T14:30", end="2026-12-10T15:30")
    assert "/in-window" in page
    for path in ("/too-early", "/too-late", "/other-user"):
        assert path not in page
    assert "priya-mbp" in page
    assert "protect-keys" in page
    assert 'href="/events/evt_' in page


def test_search_times_are_read_in_the_browser_time_zone(logged_in: TestClient, engine: Engine) -> None:
    _add(engine, {"path": "/at-15-utc"})
    # 20:30 in India (UTC+5:30) is 15:00 UTC; the browser sends its offset as -330 minutes.
    page = _search(logged_in, user="priya", start="2026-12-10T20:25", end="2026-12-10T20:35", tz="-330")
    assert "/at-15-utc" in page
    page = _search(logged_in, user="priya", start="2026-12-10T20:25", end="2026-12-10T20:35")
    assert "/at-15-utc" not in page  # without an offset the times are UTC


def test_search_with_no_filters_lists_newest_first(logged_in: TestClient, engine: Engine) -> None:
    _add(engine, {"path": "/older", "ts": T0}, {"path": "/newer", "ts": T0 + timedelta(minutes=1)})
    page = _search(logged_in)
    assert page.index("/newer") < page.index("/older")


def test_search_shows_at_most_500(logged_in: TestClient, engine: Engine) -> None:
    _add(engine, *({"ts": T0 + timedelta(seconds=n)} for n in range(502)))
    page = _search(logged_in)
    assert page.count('href="/events/evt_') == 500
    assert "newest 500" in page


@pytest.mark.parametrize("params", [{"start": "yesterday"}, {"tz": "abc"}, {"end": "2026-13-01T00:00"}])
def test_search_with_bad_input_says_so(logged_in: TestClient, params: dict[str, str]) -> None:
    response = logged_in.get("/events", params=params)
    assert response.status_code == 422
    assert 'class="errors"' in response.text


def test_search_escapes_what_it_shows(logged_in: TestClient, engine: Engine) -> None:
    _add(engine, {"path": "/<script>alert(1)</script>"})
    assert "<script>alert(1)" not in _search(logged_in)


def test_detail_shows_every_field(logged_in: TestClient, engine: Engine) -> None:
    _add(engine, {"command": "cat ~/secrets/key0"})
    response = logged_in.get(f"/events/evt_{0:024x}")
    assert response.status_code == 200
    page = response.text
    for value in (
        "2026-12-10 15:00:00 UTC",
        'datetime="2026-12-10T15:00:00+00:00"',
        "priya-mbp",
        "priya",
        "claude-code",
        "2.0.1",
        "Read",
        "/Users/priya/secrets/key0",
        "/Users/priya/app",
        "deny",
        "enforce",
        "protect-keys",
        "Keys are off limits.",
        "cat ~/secrets/key0",
        "s1",
    ):
        assert value in page, value


def test_detail_of_an_unknown_id_is_404(logged_in: TestClient) -> None:
    assert logged_in.get("/events/evt_missing").status_code == 404


def test_header_links_to_events(logged_in: TestClient) -> None:
    assert 'href="/events"' in logged_in.get("/policies").text


def test_search_end_time_includes_its_whole_minute(logged_in: TestClient, engine: Engine) -> None:
    _add(engine, {"path": "/at-15-30-40", "ts": T0 + timedelta(minutes=30, seconds=40)})
    assert "/at-15-30-40" in _search(logged_in, start="2026-12-10T15:00", end="2026-12-10T15:30")
    assert "/at-15-30-40" not in _search(logged_in, start="2026-12-10T15:00", end="2026-12-10T15:29")


# Rule and decision filters, and how rows look


def test_filter_by_decision(logged_in: TestClient, engine: Engine) -> None:
    _add(
        engine,
        {"path": "/denied", "decision": "deny"},
        {"path": "/allowed", "decision": "allow", "rule_id": None},
    )
    page = _search(logged_in, decision="deny")
    assert "/denied" in page
    assert "/allowed" not in page
    assert '<option value="deny" selected>' in page
    page = _search(logged_in, decision="allow")
    assert "/allowed" in page
    assert "/denied" not in page


def test_filter_by_rule(logged_in: TestClient, engine: Engine) -> None:
    _add(
        engine, {"path": "/keys", "rule_id": "protect-keys"}, {"path": "/env", "rule_id": "protect-env-files"}
    )
    page = _search(logged_in, rule="protect-keys")
    assert "/keys" in page
    assert "/env" not in page
    assert 'name="rule" value="protect-keys"' in page  # kept when the form is submitted again


def test_rule_cell_links_to_that_rule(logged_in: TestClient, engine: Engine) -> None:
    _add(engine, {"rule_id": "protect-keys"})
    assert '<a href="/events?rule=protect-keys">protect-keys</a>' in _search(logged_in)


def test_unknown_decision_is_refused(logged_in: TestClient) -> None:
    response = logged_in.get("/events", params={"decision": "maybe"})
    assert response.status_code == 422
    assert 'class="errors"' in response.text


def test_decision_is_a_badge_and_deny_rows_are_marked(logged_in: TestClient, engine: Engine) -> None:
    _add(
        engine,
        {"path": "/denied", "decision": "deny"},
        {"path": "/allowed", "decision": "allow", "rule_id": None},
    )
    page = _search(logged_in)
    assert '<span class="badge deny">deny</span>' in page
    assert '<span class="badge allow">allow</span>' in page
    assert page.count('<tr class="deny">') == 1
    assert '<td class="path">' in page
