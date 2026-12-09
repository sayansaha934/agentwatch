import json
import re
import time
from datetime import UTC, datetime

import pytest

from agentwatch.core.event import Action, Decision, Event, Mode, new_event_id


def _event(**overrides: object) -> Event:
    fields: dict[str, object] = {
        "agent": "claude-code",
        "tool": "Read",
        "action": Action.READ,
        "path": "/home/dev/.ssh/id_rsa",
        "cwd": "/home/dev/project",
        "decision": Decision.DENY,
        "enforced": True,
        "mode": Mode.ENFORCE,
        "rule_id": "protect-ssh",
        "policy_revision": "7",
    }
    fields.update(overrides)
    return Event(**fields)  # type: ignore[arg-type]


def test_event_id_has_prefix_and_fixed_length() -> None:
    assert re.fullmatch(r"evt_[0-9a-f]{20}", new_event_id())


def test_event_ids_sort_by_creation_time() -> None:
    earlier = new_event_id()
    time.sleep(0.002)
    later = new_event_id()
    assert earlier < later


def test_event_ids_are_unique() -> None:
    ids = {new_event_id() for _ in range(10_000)}
    assert len(ids) == 10_000


def test_new_event_gets_id_and_utc_timestamp() -> None:
    event = _event()
    assert event.id.startswith("evt_")
    ts = datetime.fromisoformat(event.ts)
    assert ts.tzinfo == UTC
    assert abs((datetime.now(UTC) - ts).total_seconds()) < 5


def test_json_line_round_trip() -> None:
    event = _event(session_id="s-1", user="dev", device_id="laptop-1", message="SSH keys are off limits.")
    line = event.to_json_line()
    assert "\n" not in line
    assert Event.from_dict(json.loads(line)) == event


def test_json_uses_plain_strings_for_enums() -> None:
    data = json.loads(_event().to_json_line())
    assert data["action"] == "read"
    assert data["decision"] == "deny"
    assert data["mode"] == "enforce"


def test_from_dict_ignores_unknown_fields_from_newer_versions() -> None:
    data = json.loads(_event().to_json_line())
    data["field_added_in_v2"] = "x"
    assert Event.from_dict(data).rule_id == "protect-ssh"


def test_from_dict_rejects_unknown_action() -> None:
    data = json.loads(_event().to_json_line())
    data["action"] = "teleport"
    with pytest.raises(ValueError, match="teleport"):
        Event.from_dict(data)
