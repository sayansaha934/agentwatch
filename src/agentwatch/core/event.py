"""The record of one agent file access and the decision made about it.

Standard library only: the hook imports this module.
"""

from __future__ import annotations

import dataclasses
import json
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class Action(StrEnum):
    READ = "read"
    WRITE = "write"
    DELETE = "delete"
    EXEC = "exec"


class Decision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"


class Mode(StrEnum):
    MONITOR = "monitor"  # log decisions, never block
    ENFORCE = "enforce"  # block on deny


def new_event_id() -> str:
    """Return `evt_` + 12 hex digits of Unix milliseconds + 8 random hex digits.

    IDs sort by creation time, so a sorted log reads in order. Uses os.urandom rather
    than `secrets`, which costs ~4 ms to import on every hook call.
    """
    return f"evt_{time.time_ns() // 1_000_000:012x}{os.urandom(4).hex()}"


def _now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


@dataclass(frozen=True, slots=True, kw_only=True)
class Event:
    """One agent tool call touching one path.

    `decision` is what the policy said. `enforced` is True only when that decision
    was applied: a deny in monitor mode has decision=deny and enforced=False.
    """

    agent: str
    tool: str
    action: Action
    path: str
    cwd: str
    decision: Decision
    enforced: bool
    mode: Mode
    rule_id: str | None
    policy_revision: str
    message: str = ""
    command: str = ""  # shell command, cut to MAX_COMMAND_CHARS, for Bash calls
    session_id: str = ""
    user: str = ""
    device_id: str = ""
    agent_version: str = ""
    id: str = field(default_factory=new_event_id)
    ts: str = field(default_factory=_now_utc)

    def to_json_line(self) -> str:
        """Serialize as one compact JSON line, without the trailing newline."""
        return json.dumps(dataclasses.asdict(self), separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Event:
        """Build an event from parsed JSON. Unknown keys are ignored for forward compatibility."""
        known = {f.name for f in dataclasses.fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        values["action"] = Action(values["action"])
        values["decision"] = Decision(values["decision"])
        values["mode"] = Mode(values["mode"])
        return cls(**values)
