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
from agentwatch.core.match import DEFAULT_IGNORE_CASE, canonical_pattern, check_pattern, compile_pattern
from agentwatch.core.paths import PathError, expand, find_project_root, resolve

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
        home, project, ignore_case = _context(cwd, home, ignore_case)
        target = resolve(path, cwd=cwd, home=home)
        return self._decide(action, target, home=home, project=project, ignore_case=ignore_case)

    def evaluate_tree(
        self,
        action: Action,
        path: str,
        *,
        cwd: str,
        home: str | None = None,
        ignore_case: bool | None = None,
    ) -> Verdict:
        """Decide whether `action` on every file under the folder `path` is allowed.

        For searches such as Grep and Glob, which read everything below a folder.
        The search is denied when the folder itself is denied, or when a deny rule
        would decide some path inside it. Each deny pattern is turned into one
        sample path (wildcards filled in) and that path goes through the normal
        first-match-wins evaluation, so an earlier allow rule still wins.

        Patterns starting with `**/` (anywhere on disk) are not checked here:
        they could match inside any folder, and treating them as a hit would deny
        every search. The OS sandbox (M6) covers the files a search actually opens.
        """
        home, project, ignore_case = _context(cwd, home, ignore_case)
        target = resolve(path, cwd=cwd, home=home)
        verdict = self._decide(action, target, home=home, project=project, ignore_case=ignore_case)
        if verdict.decision is Decision.DENY:
            return verdict

        prefix = target.rstrip("/") + "/"
        if ignore_case:
            prefix = prefix.lower()
        for rule in self.rules:
            if action not in rule.actions or rule.decision is not Decision.DENY:
                continue
            for pattern in rule.paths:
                sample = _sample_path(pattern, home=home, project=project)
                if sample is None:
                    continue
                folded = sample.lower() if ignore_case else sample
                if not (folded + "/").startswith(prefix):
                    continue
                inner = self._decide(action, sample, home=home, project=project, ignore_case=ignore_case)
                if inner.decision is Decision.DENY:
                    return Verdict(
                        inner.decision, inner.enforced, self.mode, inner.rule_id, inner.message, target
                    )
        return verdict

    def _decide(self, action: Action, target: str, *, home: str, project: str, ignore_case: bool) -> Verdict:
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


def _context(cwd: str, home: str | None, ignore_case: bool | None) -> tuple[str, str, bool]:
    """Fill in the defaults shared by `evaluate` and `evaluate_tree`."""
    real_home = os.path.realpath(home or os.path.expanduser("~"))
    if ignore_case is None:
        ignore_case = DEFAULT_IGNORE_CASE
    return real_home, find_project_root(cwd, real_home), ignore_case


def _sample_path(pattern: str, *, home: str, project: str) -> str | None:
    """One concrete path the pattern matches, or None for `**/` (anywhere) patterns.

    `**` segments are dropped (they match zero folders) and `*` or `?` become `x`:
    `${PROJECT}/certs/**/*.pem` gives `<project>/certs/x.pem`.
    """
    try:
        expanded = expand(pattern, home=home, project=project)
        if expanded.startswith("**/"):
            return None
        canonical = canonical_pattern(expanded)
    except PathError as exc:
        raise PolicyError(f"{pattern!r}: {exc}") from None
    segments = [s.replace("*", "x").replace("?", "x") for s in canonical.split("/") if s != "**"]
    return "/".join(segments) or "/"
