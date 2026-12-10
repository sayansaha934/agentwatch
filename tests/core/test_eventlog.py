import subprocess
import sys
from pathlib import Path

import pytest

from agentwatch.core import eventlog
from agentwatch.core.event import Action, Decision, Event, Mode


def _event(n: int = 0, **overrides: object) -> Event:
    fields: dict[str, object] = {
        "agent": "claude-code",
        "tool": "Read",
        "action": Action.READ,
        "path": f"/home/dev/project/file{n}.txt",
        "cwd": "/home/dev/project",
        "decision": Decision.ALLOW,
        "enforced": True,
        "mode": Mode.ENFORCE,
        "rule_id": None,
        "policy_revision": "7",
    }
    fields.update(overrides)
    return Event(**fields)  # type: ignore[arg-type]


def test_append_then_read_round_trips(tmp_path: Path) -> None:
    events = [_event(1), _event(2, decision=Decision.DENY, rule_id="no-secrets")]
    eventlog.append(events, str(tmp_path))
    assert list(eventlog.read(str(tmp_path))) == events


def test_read_of_missing_folder_is_empty(tmp_path: Path) -> None:
    assert list(eventlog.read(str(tmp_path / "missing"))) == []


def test_append_of_nothing_creates_no_file(tmp_path: Path) -> None:
    eventlog.append([], str(tmp_path))
    assert not (tmp_path / eventlog.LOG_NAME).exists()


def test_read_skips_damaged_lines(tmp_path: Path) -> None:
    eventlog.append([_event(1)], str(tmp_path))
    with (tmp_path / eventlog.LOG_NAME).open("a") as fh:
        fh.write('{"half a line\n')
        fh.write('{"id": "missing fields"}\n')
    eventlog.append([_event(2)], str(tmp_path))
    assert [e.path for e in eventlog.read(str(tmp_path))] == [_event(1).path, _event(2).path]


def test_rotation_keeps_order_and_drops_the_oldest_files(tmp_path: Path) -> None:
    line_size = len(_event(0).to_json_line()) + 1
    for n in range(10):
        # Room for two lines per file.
        eventlog.append([_event(n)], str(tmp_path), max_bytes=line_size * 2, keep=3)
    names = sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(eventlog.LOG_NAME))
    assert names == ["events.jsonl", "events.jsonl.1", "events.jsonl.2", "events.jsonl.3"]
    paths = [e.path for e in eventlog.read(str(tmp_path))]
    assert paths == [_event(n).path for n in range(2, 10)]


def test_state_dir_honours_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(eventlog.STATE_DIR_ENV, str(tmp_path))
    assert eventlog.log_path() == str(tmp_path / "events.jsonl")
    assert eventlog.policy_path() == str(tmp_path / "policy.compiled.json")


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("darwin", "/Library/Application Support/AgentWatch"), ("linux", "/var/lib/agentwatch")],
)
def test_state_dir_defaults_per_platform(
    monkeypatch: pytest.MonkeyPatch, platform: str, expected: str
) -> None:
    monkeypatch.delenv(eventlog.STATE_DIR_ENV, raising=False)
    monkeypatch.setattr(eventlog.sys, "platform", platform)
    assert eventlog.state_dir() == expected


# Each worker is a separate Python process, as each hook call is.
_WRITER = """
import sys
from agentwatch.core import eventlog
from agentwatch.core.event import Action, Decision, Event, Mode
directory, worker, count, max_bytes = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
for n in range(count):
    event = Event(agent="claude-code", tool="Read", action=Action.READ, path=f"/w{worker}/f{n}",
                  cwd="/", decision=Decision.ALLOW, enforced=True, mode=Mode.ENFORCE,
                  rule_id=None, policy_revision="7")
    eventlog.append([event], directory, max_bytes=max_bytes, keep=50)
"""


def test_concurrent_hooks_lose_and_split_no_lines(tmp_path: Path) -> None:
    workers, per_worker = 8, 50
    max_bytes = (len(_event(0).to_json_line()) + 1) * 40
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _WRITER, str(tmp_path), str(w), str(per_worker), str(max_bytes)]
        )
        for w in range(workers)
    ]
    assert [p.wait(timeout=60) for p in procs] == [0] * workers
    paths = [e.path for e in eventlog.read(str(tmp_path))]
    assert len(paths) == workers * per_worker
    assert len(set(paths)) == workers * per_worker
    # Lines from one worker stay in the order that worker wrote them.
    for w in range(workers):
        mine = [p for p in paths if p.startswith(f"/w{w}/")]
        assert mine == [f"/w{w}/f{n}" for n in range(per_worker)]


# read_from: what the daemon uses to send only lines it hasn't sent yet.


def _paths(events: list[Event]) -> list[str]:
    return [e.path for e in events]


def test_read_from_the_start_returns_everything_then_nothing(tmp_path: Path) -> None:
    eventlog.append([_event(1), _event(2)], str(tmp_path))
    events, position = eventlog.read_from(None, str(tmp_path))
    assert _paths(events) == [_event(1).path, _event(2).path]
    events, position = eventlog.read_from(position, str(tmp_path))
    assert events == []
    eventlog.append([_event(3)], str(tmp_path))
    events, _ = eventlog.read_from(position, str(tmp_path))
    assert _paths(events) == [_event(3).path]


def test_read_from_an_empty_folder(tmp_path: Path) -> None:
    assert eventlog.read_from(None, str(tmp_path / "missing")) == ([], None)


def test_read_from_respects_the_limit_and_resumes(tmp_path: Path) -> None:
    eventlog.append([_event(n) for n in range(5)], str(tmp_path))
    first, position = eventlog.read_from(None, str(tmp_path), limit=2)
    second, position = eventlog.read_from(position, str(tmp_path), limit=2)
    third, position = eventlog.read_from(position, str(tmp_path), limit=2)
    assert _paths(first + second + third) == [_event(n).path for n in range(5)]
    assert eventlog.read_from(position, str(tmp_path))[0] == []


def test_read_from_finishes_a_rotated_file_then_reads_the_new_one(tmp_path: Path) -> None:
    line = len(_event(0).to_json_line()) + 1
    eventlog.append([_event(0), _event(1)], str(tmp_path), max_bytes=line * 3)
    _, position = eventlog.read_from(None, str(tmp_path), limit=1)  # read only event 0
    eventlog.append([_event(2)], str(tmp_path), max_bytes=line * 3)  # fits: 3 lines
    eventlog.append([_event(3)], str(tmp_path), max_bytes=line * 3)  # rotates first
    events, _ = eventlog.read_from(position, str(tmp_path))
    assert _paths(events) == [_event(n).path for n in (1, 2, 3)]


def test_read_from_a_rotated_out_position_starts_at_the_oldest_file(tmp_path: Path) -> None:
    line = len(_event(0).to_json_line()) + 1
    eventlog.append([_event(0)], str(tmp_path), max_bytes=line, keep=1)
    _, position = eventlog.read_from(None, str(tmp_path))
    for n in (1, 2, 3):  # each append rotates; keep=1 drops the file the position pointed at
        eventlog.append([_event(n)], str(tmp_path), max_bytes=line, keep=1)
    events, _ = eventlog.read_from(position, str(tmp_path))
    assert _paths(events) == [_event(2).path, _event(3).path]


def test_read_from_does_not_trust_a_reused_inode(tmp_path: Path) -> None:
    # Linux reuses the inode of a deleted log file for a new one. A position into the
    # deleted file must not resume inside the new file that got its number.
    line = len(_event(0).to_json_line()) + 1
    for n in (1, 2):
        eventlog.append([_event(n)], str(tmp_path), max_bytes=line, keep=1)
    rotated = tmp_path / f"{eventlog.LOG_NAME}.1"
    stale = (rotated.stat().st_ino, line, "first line of a file that no longer exists")
    events, _ = eventlog.read_from(stale, str(tmp_path))
    assert _paths(events) == [_event(1).path, _event(2).path]


def test_read_from_leaves_a_half_written_line_for_next_time(tmp_path: Path) -> None:
    eventlog.append([_event(1)], str(tmp_path))
    full = _event(2).to_json_line() + "\n"
    with (tmp_path / eventlog.LOG_NAME).open("a") as fh:
        fh.write(full[:20])
    events, position = eventlog.read_from(None, str(tmp_path))
    assert _paths(events) == [_event(1).path]
    with (tmp_path / eventlog.LOG_NAME).open("a") as fh:
        fh.write(full[20:])
    events, _ = eventlog.read_from(position, str(tmp_path))
    assert _paths(events) == [_event(2).path]


def test_read_from_skips_damaged_lines_but_moves_past_them(tmp_path: Path) -> None:
    eventlog.append([_event(1)], str(tmp_path))
    with (tmp_path / eventlog.LOG_NAME).open("a") as fh:
        fh.write("not json\n")
    eventlog.append([_event(2)], str(tmp_path))
    events, position = eventlog.read_from(None, str(tmp_path))
    assert _paths(events) == [_event(1).path, _event(2).path]
    assert eventlog.read_from(position, str(tmp_path))[0] == []


def test_position_round_trips_through_its_file(tmp_path: Path) -> None:
    eventlog.append([_event(1)], str(tmp_path))
    _, position = eventlog.read_from(None, str(tmp_path))
    assert position is not None
    eventlog.save_position(position, str(tmp_path / "ship.position"))
    assert eventlog.load_position(str(tmp_path / "ship.position")) == position
    assert eventlog.load_position(str(tmp_path / "missing")) is None
    (tmp_path / "bad").write_text("garbage")
    assert eventlog.load_position(str(tmp_path / "bad")) is None
