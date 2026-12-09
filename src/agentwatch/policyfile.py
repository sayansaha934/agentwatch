"""Read, validate and compile the YAML policy that people edit.

Not on the hook path: this module uses pydantic and PyYAML. The daemon, server and
CLI call it, then write `Policy.to_dict()` as JSON for the hook to read.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from agentwatch.core.event import Action, Decision, Mode
from agentwatch.core.match import check_pattern
from agentwatch.core.paths import PathError
from agentwatch.core.policy import Policy, PolicyError

RuleId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]


class PolicyFileError(ValueError):
    """A policy file failed validation. `errors` holds one readable line per problem."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("\n".join(errors))
        self.errors = errors


class RuleSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: RuleId
    description: str = ""
    actions: Annotated[list[Action], Field(min_length=1)]
    paths: Annotated[list[str], Field(min_length=1)]
    decision: Decision
    message: str = ""

    @field_validator("paths")
    @classmethod
    def _patterns_compile(cls, paths: list[str]) -> list[str]:
        for pattern in paths:
            try:
                check_pattern(pattern)
            except PathError as exc:
                raise ValueError(str(exc)) from None
        return paths


class PolicySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal[1]
    revision: str = "local"
    mode: Mode
    default: Decision
    rules: list[RuleSpec] = []

    @model_validator(mode="after")
    def _unique_ids(self) -> PolicySpec:
        seen: set[str] = set()
        for rule in self.rules:
            if rule.id in seen:
                raise ValueError(f"duplicate rule id {rule.id!r}")
            seen.add(rule.id)
        return self

    def to_policy(self) -> Policy:
        data = self.model_dump(mode="json")
        data["revision"] = str(data["revision"])
        return Policy.from_dict(data)


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate keys instead of keeping the last one."""


def _construct_mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    seen: set[Any] = set()
    for key_node, _ in node.value:
        key: Any = loader.construct_object(key_node, deep=deep)  # pyright: ignore[reportUnknownMemberType]
        if key in seen:
            raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)  # pyright: ignore[reportUnknownMemberType]


def _yaml_error(source: str, exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or str(exc)
    where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
    return f"{source}: invalid YAML{where}: {problem}"


def _location(loc: tuple[int | str, ...], raw: dict[str, Any]) -> str:
    if len(loc) >= 2 and loc[0] == "rules" and isinstance(loc[1], int):
        index = loc[1]
        rules = raw.get("rules")
        rule_id = None
        if isinstance(rules, list) and index < len(rules):  # pyright: ignore[reportUnknownArgumentType]
            entry = rules[index]  # pyright: ignore[reportUnknownVariableType]
            if isinstance(entry, dict):
                rule_id = entry.get("id")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        label = f"rule {index + 1}" + (f" ({rule_id})" if rule_id else "")
        rest = ".".join(str(part) for part in loc[2:])
        return f"{label}: {rest}" if rest else label
    return ".".join(str(part) for part in loc)


def _format_validation(source: str, exc: ValidationError, raw: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for err in exc.errors():
        message = err["msg"].removeprefix("Value error, ")
        if err["type"] == "extra_forbidden":
            message = f"unknown field {err['loc'][-1]!r} (check the spelling)"
        where = _location(err["loc"], raw)
        errors.append(f"{source}: {where}: {message}" if where else f"{source}: {message}")
    return errors


def parse_policy_text(text: str, *, source: str = "<policy>") -> Policy:
    """Validate policy YAML and return the core Policy. Raises PolicyFileError."""
    try:
        raw = yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise PolicyFileError([_yaml_error(source, exc)]) from None
    if raw is None:
        raise PolicyFileError([f"{source}: file is empty"])
    if not isinstance(raw, dict):
        raise PolicyFileError([f"{source}: top level must be a mapping of policy settings"])
    data: dict[str, Any] = raw  # pyright: ignore[reportUnknownVariableType]
    try:
        spec = PolicySpec.model_validate(data)
    except ValidationError as exc:
        raise PolicyFileError(_format_validation(source, exc, data)) from None
    try:
        return spec.to_policy()
    except PolicyError as exc:  # defence in depth: core re-checks the same rules
        raise PolicyFileError([f"{source}: {exc}"]) from None


def load_policy_file(path: str) -> Policy:
    """Read and validate a policy YAML file."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise PolicyFileError([f"{path}: {exc.strerror or exc}"]) from None
    return parse_policy_text(text, source=path)


def default_policy_text() -> str:
    """The policy shipped with AgentWatch, as YAML text."""
    return resources.files("agentwatch").joinpath("policies/default.yaml").read_text(encoding="utf-8")
