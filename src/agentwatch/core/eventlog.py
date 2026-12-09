"""Local append-only event log.

Standard library only: the hook appends one line per decision on every tool call.

Events go to `events.jsonl` in the state folder, one JSON object per line. When the
file passes `max_bytes` it is renamed to `events.jsonl.1` (older files shift up to
`.N`) and a new file starts. Concurrent hooks take an exclusive `fcntl` lock on a
separate `events.lock` file, so rotation and appends never interleave.
"""

from __future__ import annotations

import fcntl
import json
import os
import sys
from collections.abc import Iterable, Iterator

from agentwatch.core.event import Event

STATE_DIR_ENV = "AGENTWATCH_STATE_DIR"
LOG_NAME = "events.jsonl"
LOCK_NAME = "events.lock"
POLICY_NAME = "policy.compiled.json"
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_KEEP = 5


def state_dir() -> str:
    """Folder holding the compiled policy and the event log.

    `AGENTWATCH_STATE_DIR` overrides the system location, for tests and development.
    """
    override = os.environ.get(STATE_DIR_ENV)
    if override:
        return override
    if sys.platform == "darwin":
        return "/Library/Application Support/AgentWatch"
    return "/var/lib/agentwatch"


def log_path(directory: str | None = None) -> str:
    return os.path.join(directory or state_dir(), LOG_NAME)


def policy_path(directory: str | None = None) -> str:
    return os.path.join(directory or state_dir(), POLICY_NAME)


def _rotate(path: str, keep: int) -> None:
    for index in range(keep - 1, 0, -1):
        older = f"{path}.{index}"
        if os.path.exists(older):
            os.replace(older, f"{path}.{index + 1}")
    os.replace(path, f"{path}.1")


def append(
    events: Iterable[Event],
    directory: str | None = None,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    keep: int = DEFAULT_KEEP,
) -> None:
    """Append events to the log, rotating first if the file is full."""
    data = "".join(event.to_json_line() + "\n" for event in events).encode("utf-8")
    if not data:
        return
    directory = directory or state_dir()
    path = os.path.join(directory, LOG_NAME)
    lock_fd = os.open(os.path.join(directory, LOCK_NAME), os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            if os.path.getsize(path) + len(data) > max_bytes:
                _rotate(path, keep)
        except FileNotFoundError:
            pass
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
    finally:
        os.close(lock_fd)  # closing the descriptor releases the lock


def _files_oldest_first(path: str) -> list[str]:
    rotated: list[tuple[int, str]] = []
    folder, name = os.path.split(path)
    try:
        entries = os.listdir(folder or ".")
    except FileNotFoundError:
        return []
    for entry in entries:
        suffix = entry[len(name) + 1 :]
        if entry.startswith(name + ".") and suffix.isdigit():
            rotated.append((int(suffix), os.path.join(folder, entry)))
    files = [p for _, p in sorted(rotated, reverse=True)]
    if os.path.exists(path):
        files.append(path)
    return files


def read(directory: str | None = None) -> Iterator[Event]:
    """Yield every event in the log, oldest first. Lines that do not parse are skipped."""
    for file in _files_oldest_first(log_path(directory)):
        with open(file, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    yield Event.from_dict(json.loads(line))
                except (ValueError, KeyError, TypeError):
                    continue
