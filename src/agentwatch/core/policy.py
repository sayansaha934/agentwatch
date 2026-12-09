"""Compiled policy: load it and decide whether an agent may touch a path.

Standard library only: the hook imports this module. The hook loads the compiled
JSON written by `agentwatch.policyfile`, never the YAML.

Rules are checked top to bottom. The first rule whose actions include the action
and whose patterns match the resolved path decides. If none matches, the policy's
default decides.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

from agentwatch.core.event import Action, Decision, Mode
from agentwatch.core.match import DEFAULT_IGNORE_CASE, check_pattern, compile_pattern
from agentwatch.core.paths import PathError, find_project_root, resolve

FORMAT = 1
DEFAULT_DENY_MESSAGE = "No rule allows this; the policy's default decision is deny."


class PolicyError(ValueError):
    """The compiled policy is missing, unreadable or invalid."""


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    actions: frozenset[Action]
    paths: tuple[str, ...]
    decision: Decision
    message: str = ""


@dataclass(frozen=True, slots=True)
class Verdict:
    decision: Decision
    enforced: bool
    mode: Mode
    rule_id: str | None
    message: str
    path: str

    @property
    def blocked(self) -> bool:
        """True when the agent must be stopped."""
        return self.enforced and self.decision is Decision.DENY


def _require(data: dict[str, Any], key: str, where: str) -> Any:
    if key not in data:
        raise PolicyError(f"{where}: missing '{key}'")
    return data[key]


def _enum[E: (Action, Decision, Mode)](kind: type[E], value: Any, where: str) -> E:
    try:
        return kind(value)
    except ValueError:
        allowed = ", ".join(m.value for m in kind)
        raise PolicyError(f"{where}: {value!r} is not one of: {allowed}") from None


def _parse_rule(raw: Any, index: int) -> Rule:
    if not isinstance(raw, dict):
        raise PolicyError(f"rule {index}: must be a mapping")
    data: dict[str, Any] = raw  # pyright: ignore[reportUnknownVariableType]
    rule_id = _require(data, "id", f"rule {index}")
    where = f"rule {index} ({rule_id})"
    actions = _require(data, "actions", where)
    paths = _require(data, "paths", where)
    if not isinstance(actions, list) or not actions:
        raise PolicyError(f"{where}: 'actions' must be a non-empty list")
    if not isinstance(paths, list) or not paths:
        raise PolicyError(f"{where}: 'paths' must be a non-empty list")
    for pattern in paths:  # pyright: ignore[reportUnknownVariableType]
        try:
            check_pattern(str(pattern))  # pyright: ignore[reportUnknownArgumentType]
        except PathError as exc:
            raise PolicyError(f"{where}: {exc}") from None
    return Rule(
        id=str(rule_id),
        actions=frozenset(_enum(Action, a, f"{where}: actions") for a in actions),  # pyright: ignore[reportUnknownVariableType]
        paths=tuple(str(p) for p in paths),  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        decision=_enum(Decision, _require(data, "decision", where), f"{where}: decision"),
        message=str(data.get("message", "")),
    )


@dataclass(frozen=True, slots=True)
class Policy:
    revision: str
    mode: Mode
    default: Decision
    rules: tuple[Rule, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Policy:
        if data.get("format") != FORMAT:
            raise PolicyError(f"policy: unsupported format {data.get('format')!r}; expected {FORMAT}")
        raw_rules = _require(data, "rules", "policy")
        if not isinstance(raw_rules, list):
            raise PolicyError("policy: 'rules' must be a list")
        rules = tuple(_parse_rule(r, i + 1) for i, r in enumerate(raw_rules))  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        seen: set[str] = set()
        for rule in rules:
            if rule.id in seen:
                raise PolicyError(f"policy: duplicate rule id {rule.id!r}")
            seen.add(rule.id)
        return cls(
            revision=str(data.get("revision", "local")),
            mode=_enum(Mode, _require(data, "mode", "policy"), "policy: mode"),
            default=_enum(Decision, _require(data, "default", "policy"), "policy: default"),
            rules=rules,
        )

    @classmethod
    def load(cls, path: str) -> Policy:
        """Read a compiled policy JSON file."""
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise PolicyError(f"{path}: {exc}") from None
        if not isinstance(data, dict):
            raise PolicyError(f"{path}: top level must be a JSON object")
        return cls.from_dict(data)  # pyright: ignore[reportUnknownArgumentType]

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "revision": self.revision,
            "mode": self.mode.value,
            "default": self.default.value,
            "rules": [
                {
                    "id": r.id,
                    "actions": sorted(a.value for a in r.actions),
                    "paths": list(r.paths),
                    "decision": r.decision.value,
                    "message": r.message,
                }
                for r in self.rules
            ],
        }

    def evaluate(
        self,
        action: Action,
        path: str,
        *,
        cwd: str,
        home: str | None = None,
        ignore_case: bool | None = None,
    ) -> Verdict:
        """Decide whether `action` on `path` is allowed.

        `path` may be relative to `cwd` and may start with `~`. `home` defaults to
        the current user's home folder; `ignore_case` defaults to True on macOS.
        """
        home = os.path.realpath(home or os.path.expanduser("~"))
        if ignore_case is None:
            ignore_case = DEFAULT_IGNORE_CASE
        project = find_project_root(cwd)
        target = resolve(path, cwd=cwd, home=home)
        enforced = self.mode is Mode.ENFORCE

        for rule in self.rules:
            if action not in rule.actions:
                continue
            for pattern in rule.paths:
                try:
                    regex = compile_pattern(pattern, home=home, project=project, ignore_case=ignore_case)
                except PathError as exc:
                    raise PolicyError(f"rule {rule.id}: {exc}") from None
                if regex.fullmatch(target):
                    return Verdict(rule.decision, enforced, self.mode, rule.id, rule.message, target)

        message = DEFAULT_DENY_MESSAGE if self.default is Decision.DENY else ""
        return Verdict(self.default, enforced, self.mode, None, message, target)
