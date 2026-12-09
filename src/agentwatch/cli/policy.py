"""`agentwatch policy`: check, try out and compile policy files."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from agentwatch.core.event import Action, Decision
from agentwatch.core.policy import Policy, Verdict
from agentwatch.policyfile import PolicyFileError, default_policy_text, load_policy_file

policy_app = typer.Typer(help="Check, try out and compile policy files.", no_args_is_help=True)

FileArg = Annotated[Path, typer.Argument(help="Policy YAML file.", dir_okay=False)]


def _load_or_exit(file: Path) -> Policy:
    try:
        return load_policy_file(str(file))
    except PolicyFileError as exc:
        for line in exc.errors:
            typer.echo(line, err=True)
        raise typer.Exit(1) from None


def _describe_decision(verdict: Verdict) -> str:
    if verdict.decision is Decision.ALLOW:
        return "allow"
    if verdict.blocked:
        return "deny (blocked)"
    return "deny (logged only, policy is in monitor mode)"


@policy_app.command()
def validate(file: FileArg) -> None:
    """Check a policy file and list every problem found."""
    policy = _load_or_exit(file)
    typer.echo(
        f"OK: {file} has {len(policy.rules)} rules, mode {policy.mode.value}, default {policy.default.value}"
    )


@policy_app.command("test")
def test_path(
    file: FileArg,
    action: Annotated[Action, typer.Option("--action", "-a", help="What the agent wants to do.")],
    path: Annotated[str, typer.Option("--path", "-p", help="Path the agent wants to touch.")],
    cwd: Annotated[
        Path | None, typer.Option(help="Folder the agent runs in. Sets ${PROJECT}. Default: current folder.")
    ] = None,
    home: Annotated[
        Path | None, typer.Option(hidden=True, help="Override the home folder (for tests).")
    ] = None,
) -> None:
    """Show what the policy decides for one action on one path."""
    policy = _load_or_exit(file)
    verdict = policy.evaluate(
        action,
        path,
        cwd=str(cwd or Path.cwd()),
        home=str(home) if home else None,
    )
    rule = verdict.rule_id or "(no rule matched; policy default)"
    typer.echo(f"decision  {_describe_decision(verdict)}")
    typer.echo(f"rule      {rule}")
    if verdict.message:
        typer.echo(f"message   {verdict.message}")
    typer.echo(f"path      {verdict.path}")


@policy_app.command("compile")
def compile_policy(
    file: FileArg,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Write JSON here instead of standard output.")
    ] = None,
) -> None:
    """Validate a policy file and write the JSON form the hook reads."""
    policy = _load_or_exit(file)
    text = json.dumps(policy.to_dict(), indent=2) + "\n"
    if output is None:
        typer.echo(text, nl=False)
        return
    output.write_text(text, encoding="utf-8")
    typer.echo(f"Wrote {output}", err=True)


@policy_app.command()
def default() -> None:
    """Print the policy shipped with AgentWatch, as a starting point."""
    typer.echo(default_policy_text(), nl=False)
