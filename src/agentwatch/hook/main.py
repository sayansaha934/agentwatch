"""`agentwatch-hook <agent>`: decide one agent tool call.

Standard library only. The agent starts this as a new process on every tool call,
so it imports only what it needs, makes no network call and never loads YAML.

Steps: read the agent's JSON from standard input, turn it into the paths the call
touches, decide each against the compiled policy, append one event per path to
the local log, and print the agent's block response if any path is denied in
enforce mode. Printing nothing and exiting 0 lets the call through to the agent's
own permission checks.

Failure behavior (docs/ARCHITECTURE.md): if the compiled policy cannot be loaded
or evaluated, the built-in secrets list decides instead, in the mode the policy
file names, or in enforce mode if the mode cannot be read. If the log cannot be
written, the decision still stands and the error goes to standard error.
"""

from __future__ import annotations

import importlib
import json
import os
import pwd
import sys
from collections.abc import Sequence
from typing import IO, Any, cast

from agentwatch.adapters.base import Adapter, ToolCall
from agentwatch.core import eventlog
from agentwatch.core.builtin import BUILTIN_POLICY
from agentwatch.core.event import Decision, Event, Mode
from agentwatch.core.policy import Policy, PolicyError, Verdict

# agent name -> (module, class). Imported on demand so each agent pays only for its own adapter.
ADAPTERS: dict[str, tuple[str, str]] = {
    "claude-code": ("agentwatch.adapters.claude_code", "ClaudeCodeAdapter"),
}

USAGE = "usage: agentwatch-hook <agent>   (agents: " + ", ".join(ADAPTERS) + ")"

# Every path of a call is decided; one shell command can name thousands, so the log
# keeps all denies and only the first allowed paths up to this total.
MAX_LOGGED_PER_CALL = 50


def _events_to_log(events: list[Event]) -> list[Event]:
    allowed_budget = MAX_LOGGED_PER_CALL - sum(e.decision is Decision.DENY for e in events)
    kept: list[Event] = []
    for event in events:
        if event.decision is Decision.DENY:
            kept.append(event)
        elif allowed_budget > 0:
            kept.append(event)
            allowed_budget -= 1
    return kept


def load_adapter(agent: str) -> Adapter:
    module_name, class_name = ADAPTERS[agent]
    return getattr(importlib.import_module(module_name), class_name)()


def _fallback_policy(policy_file: str) -> Policy:
    """The built-in secrets policy, in the mode the broken policy file asks for if it says."""
    mode = Mode.ENFORCE
    try:
        with open(policy_file, encoding="utf-8") as fh:
            if json.load(fh).get("mode") == Mode.MONITOR.value:
                mode = Mode.MONITOR
    except Exception:  # noqa: S110 - unreadable file: keep the safe default
        pass
    if mode is BUILTIN_POLICY.mode:
        return BUILTIN_POLICY
    return Policy(BUILTIN_POLICY.revision, mode, BUILTIN_POLICY.default, BUILTIN_POLICY.rules)


def _decide(policy: Policy, call: ToolCall, home: str) -> list[Verdict]:
    verdicts: list[Verdict] = []
    for access in call.accesses:
        check = policy.evaluate_tree if access.recursive else policy.evaluate
        verdicts.append(check(access.action, access.path, cwd=call.cwd, home=home))
    return verdicts


def block_reason(event: Event) -> str:
    """What the agent reads when a call is blocked (S3: the event id leads to the log entry)."""
    rule = event.rule_id or "policy default"
    detail = f" {event.message}" if event.message else ""
    return (
        f"AgentWatch blocked {event.action.value} access to {event.path} (rule {rule}).{detail} "
        f"Event id: {event.id}. Do not retry this or try another way to reach this path. "
        "Tell the user what was blocked and the event id; they can ask their security team for an exception."
    )


def _user() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return os.environ.get("USER", "")


def run(agent: str, stdin: IO[str], stdout: IO[str], stderr: IO[str], state_dir: str | None = None) -> int:
    """Handle one tool call. Returns the exit code; never raises."""
    try:
        adapter = load_adapter(agent)
    except KeyError:
        stderr.write(USAGE + "\n")
        return 0  # an unknown agent name is a setup mistake; do not stop the developer's work

    home = os.path.realpath(os.path.expanduser("~"))
    try:
        payload: Any = json.load(stdin)
        call = adapter.parse(cast(dict[str, Any], payload), home=home) if isinstance(payload, dict) else None
    except Exception as exc:
        stderr.write(f"agentwatch-hook: could not read the {agent} hook input: {exc}\n")
        return 0
    if call is None:
        return 0

    policy_file = eventlog.policy_path(state_dir)
    try:
        policy = Policy.load(policy_file)
        verdicts = _decide(policy, call, home)
    except Exception as exc:
        stderr.write(f"agentwatch-hook: policy unusable, using built-in secrets list: {exc}\n")
        policy = _fallback_policy(policy_file)
        try:
            verdicts = _decide(policy, call, home)
        except PolicyError as inner:  # the built-in list itself failed: let the call through
            stderr.write(f"agentwatch-hook: built-in policy failed: {inner}\n")
            return 0

    user = _user()
    events = [
        Event(
            agent=call.agent,
            tool=call.tool,
            action=access.action,
            path=verdict.path,
            cwd=call.cwd,
            decision=verdict.decision,
            enforced=verdict.enforced,
            mode=verdict.mode,
            rule_id=verdict.rule_id,
            policy_revision=policy.revision,
            message=verdict.message,
            command=call.command,
            session_id=call.session_id,
            user=user,
        )
        for access, verdict in zip(call.accesses, verdicts, strict=True)
    ]
    try:
        eventlog.append(_events_to_log(events), state_dir)
    except OSError as exc:
        stderr.write(f"agentwatch-hook: could not write the event log: {exc}\n")

    blocked = next((e for e, v in zip(events, verdicts, strict=True) if v.blocked), None)
    if blocked is not None:
        stdout.write(adapter.deny_output(block_reason(blocked)) + "\n")
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1 or args[0] in {"-h", "--help"}:
        sys.stderr.write(USAGE + "\n")
        sys.exit(0 if args[:1] in (["-h"], ["--help"]) else 2)
    try:
        code = run(args[0], sys.stdin, sys.stdout, sys.stderr)
    except Exception as exc:  # last resort: never crash the agent's tool call
        sys.stderr.write(f"agentwatch-hook: unexpected error: {exc!r}\n")
        code = 0
    sys.exit(code)
