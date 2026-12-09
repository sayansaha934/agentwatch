"""`agentwatch log`: look up decisions in this laptop's event log."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Annotated

import typer

from agentwatch.core import eventlog
from agentwatch.core.event import Decision, Event

_SINCE = re.compile(r"(\d+)([smhd])")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def parse_since(text: str) -> timedelta:
    """Turn `30m`, `2h` or `7d` into a time span."""
    match = _SINCE.fullmatch(text.strip().lower())
    if not match:
        raise ValueError(f"{text!r}: give a number and a unit, like 30m, 2h or 7d")
    return timedelta(**{_UNITS[match.group(2)]: int(match.group(1))})


def _decision_label(event: Event) -> str:
    if event.decision is Decision.ALLOW:
        return "allow"
    return "deny (blocked)" if event.enforced else "deny (logged only)"


def _format(event: Event) -> str:
    local = datetime.fromisoformat(event.ts).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    target = f"{event.path}  $ {event.command}" if event.command else event.path
    rule = event.rule_id or "(default)"
    label = _decision_label(event)
    return f"{local}  {label:<18}  {rule:<20}  {event.action.value:<6}  {target}  [{event.tool} {event.id}]"


def log(
    since: Annotated[str, typer.Option(help="How far back to look: 30m, 2h, 7d.")] = "24h",
    decision: Annotated[Decision | None, typer.Option(help="Show only allow or deny.")] = None,
    rule: Annotated[str | None, typer.Option(help="Show only events decided by this rule id.")] = None,
    event_id: Annotated[
        str | None,
        typer.Option("--id", help="Show one event, by the id in a block message. Ignores --since."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print one JSON object per line.")] = False,
) -> None:
    """Show the agent file accesses this laptop recorded, oldest first, in local time."""
    try:
        cutoff = datetime.now(UTC) - parse_since(since)
    except ValueError as exc:
        typer.echo(f"--since {exc}", err=True)
        raise typer.Exit(2) from None
    found = 0
    for event in eventlog.read():
        if event_id is not None:
            if event.id != event_id:
                continue
        elif datetime.fromisoformat(event.ts) < cutoff:
            continue
        if decision is not None and event.decision is not decision:
            continue
        if rule is not None and event.rule_id != rule:
            continue
        found += 1
        typer.echo(event.to_json_line() if as_json else _format(event))
    if not found and not as_json:
        where = f"with id {event_id}" if event_id else "matching these filters"
        typer.echo(f"No events {where} in {eventlog.log_path()}.", err=True)
