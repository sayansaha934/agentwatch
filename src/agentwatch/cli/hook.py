"""`agentwatch hook`: add, remove or show the agent hook."""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Annotated

import typer

from agentwatch.adapters.claude_code import ClaudeCodeAdapter
from agentwatch.hooksetup import (
    SettingsError,
    add_hook,
    default_hook_command,
    installed_command,
    managed_settings_path,
    read_settings,
    remove_hook,
    write_settings,
)

hook_app = typer.Typer(help="Add, remove or show the Claude Code hook.", no_args_is_help=True)

SettingsOption = Annotated[
    Path | None,
    typer.Option(
        "--settings",
        help="Settings file to change. Default: Claude Code's managed settings (needs root). "
        "Use ~/.claude/settings.json to try AgentWatch without root.",
    ),
]


def _target(settings: Path | None) -> Path:
    return settings.expanduser() if settings else managed_settings_path()


def _write_or_exit(path: Path, data: dict[str, object]) -> None:
    try:
        write_settings(path, data)
    except PermissionError:
        typer.echo(f"Permission denied writing {path}. Run with sudo, or pass --settings.", err=True)
        raise typer.Exit(1) from None


def _read_or_exit(path: Path) -> dict[str, object]:
    try:
        return read_settings(path)
    except SettingsError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


@hook_app.command()
def install(
    settings: SettingsOption = None,
    command: Annotated[
        str | None,
        typer.Option(help="Hook program to run. Default: agentwatch-hook next to this Python."),
    ] = None,
) -> None:
    """Make Claude Code ask AgentWatch before each file, search and shell tool call."""
    path = _target(settings)
    data = _read_or_exit(path)
    hook_command = f"{shlex.quote(command or default_hook_command())} {ClaudeCodeAdapter.name}"
    try:
        add_hook(data, command=hook_command, matcher=ClaudeCodeAdapter.matcher)
    except SettingsError as exc:
        typer.echo(f"{path}: {exc}", err=True)
        raise typer.Exit(1) from None
    _write_or_exit(path, data)
    typer.echo(f"Installed the Claude Code hook in {path}: {hook_command}")
    typer.echo("Claude Code sessions started from now on use it.")


@hook_app.command()
def uninstall(settings: SettingsOption = None) -> None:
    """Remove the AgentWatch hook and leave the rest of the settings file alone."""
    path = _target(settings)
    data = _read_or_exit(path)
    try:
        found = remove_hook(data)
    except SettingsError as exc:
        typer.echo(f"{path}: {exc}", err=True)
        raise typer.Exit(1) from None
    if not found:
        typer.echo(f"No AgentWatch hook in {path}.")
        return
    _write_or_exit(path, data)
    typer.echo(f"Removed the Claude Code hook from {path}.")


@hook_app.command()
def status(settings: SettingsOption = None) -> None:
    """Show whether the hook is installed. Exits 1 if it is not."""
    path = _target(settings)
    try:
        command = installed_command(_read_or_exit(path))
    except SettingsError as exc:
        typer.echo(f"{path}: {exc}", err=True)
        raise typer.Exit(1) from None
    if command is None:
        typer.echo(f"Not installed in {path}.")
        raise typer.Exit(1)
    typer.echo(f"Installed in {path}: {command}")
