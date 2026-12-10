"""Local append-only event log.

Standard library only: the hook appends one line per decision on every tool call.

Events go to `events.jsonl` in the state folder, one JSON object per line. When the
file passes `max_bytes` it is renamed to `events.jsonl.1` (older files shift up to
`.N`) and a new file starts. Concurrent hooks take an exclusive `fcntl` lock on a
separate `events.lock` file, so rotation and appends never interleave.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import sys
from collections.abc import Iterable, Iterator
from typing import BinaryIO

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


Position = tuple[int, int, str]
"""Where reading stopped: (inode of a log file, byte offset after the last whole line
read, SHA-256 of that file's first line or "" at offset 0).

An inode survives rotation (the file is renamed, not copied), so a position still
points at the right file after `events.jsonl` becomes `events.jsonl.1`. Linux can
give a deleted file's inode to a new file, so the first line, which holds a unique
event id, confirms it is the same file.
"""


def _first_line_digest(fh: BinaryIO) -> str:
    import hashlib  # only the daemon reads positions; keeps it off the hook's import path

    here = fh.tell()
    fh.seek(0)
    digest = hashlib.sha256(fh.readline()).hexdigest()
    fh.seek(here)
    return digest


def _same_file(path: str, offset: int, digest: str) -> bool:
    if offset == 0:
        return True  # nothing was read from it yet
    try:
        with open(path, "rb") as fh:
            return _first_line_digest(fh) == digest
    except FileNotFoundError:
        return False


def read_from(
    position: Position | None, directory: str | None = None, *, limit: int = 500
) -> tuple[list[Event], Position | None]:
    """Return up to `limit` events written after `position`, and the position after them.

    `None` means start from the oldest file. If the file `position` points at has
    been rotated away, reading restarts from the oldest file that remains; the
    server drops events it already has. A line without its newline yet (a hook
    still writing) is left for the next call. Damaged lines are skipped.
    """
    files: list[tuple[str, int]] = []
    for path in _files_oldest_first(log_path(directory)):
        try:
            files.append((path, os.stat(path).st_ino))
        except FileNotFoundError:
            continue

    start, offset = 0, 0
    if position is not None:
        for index, (_, inode) in enumerate(files):
            if inode == position[0] and _same_file(files[index][0], position[1], position[2]):
                start, offset = index, position[1]
                break

    events: list[Event] = []
    current = position
    for path, inode in files[start:]:
        try:
            fh = open(path, "rb")  # noqa: SIM115 - closed below; the loop needs fh.tell()
        except FileNotFoundError:
            offset = 0
            continue
        with fh:
            fh.seek(offset)
            consumed = offset
            while len(events) < limit:
                line = fh.readline()
                if not line.endswith(b"\n"):
                    break
                consumed = fh.tell()
                with contextlib.suppress(ValueError, KeyError, TypeError):
                    events.append(Event.from_dict(json.loads(line)))
            current = (inode, consumed, _first_line_digest(fh) if consumed else "")
        if len(events) >= limit:
            break
        offset = 0
    return events, current


def save_position(position: Position, path: str) -> None:
    """Write a read position through a temporary file, so a crash never leaves half a file."""
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"inode": position[0], "offset": position[1], "first_line": position[2]}, fh)
    os.replace(tmp, path)


def load_position(path: str) -> Position | None:
    """The saved position, or None if there is none or it can't be read."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return int(data["inode"]), int(data["offset"]), str(data["first_line"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read(directory: str | None = None) -> Iterator[Event]:
    """Yield every event in the log, oldest first. Lines that do not parse are skipped."""
    for file in _files_oldest_first(log_path(directory)):
        with open(file, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    yield Event.from_dict(json.loads(line))
                except (ValueError, KeyError, TypeError):
                    continue
