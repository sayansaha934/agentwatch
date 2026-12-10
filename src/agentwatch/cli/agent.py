"""`agentwatch enroll` and `agentwatch daemon`: connect this laptop to a control server."""

from typing import Annotated

import typer

from agentwatch.core import eventlog
from agentwatch.daemon.agent import HTTP_WARNING, Agent, EnrollError, client_for, enroll, load_config


def enroll_command(
    server: Annotated[str, typer.Option(help="Server URL, such as https://agentwatch.example.com.")],
    secret: Annotated[
        str,
        typer.Option(
            envvar="AGENTWATCH_ENROLL_SECRET",
            prompt="Enrollment secret",
            hide_input=True,
            help="From `agentwatch server enroll-secret`. Also read from AGENTWATCH_ENROLL_SECRET.",
        ),
    ],
    allow_http: Annotated[
        bool, typer.Option("--allow-http", help="Allow a plain http:// server URL. Prints a warning.")
    ] = False,
) -> None:
    """Enroll this laptop (run as root). Saves the device key in the state folder."""
    state = eventlog.state_dir()
    try:
        config = enroll(server, secret, allow_http=allow_http, state_dir=state)
    except EnrollError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    except PermissionError as exc:
        typer.echo(f"Permission denied in {state} ({exc.strerror}). Run with sudo.", err=True)
        raise typer.Exit(1) from None
    if config.server.startswith("http://"):
        typer.echo(HTTP_WARNING, err=True)
    typer.echo(f"Enrolled as device {config.device_id} with {config.server}. Start: agentwatch daemon")


def daemon_command(
    once: Annotated[
        bool, typer.Option("--once", help="Sync policy, ship events and send a heartbeat once, then exit.")
    ] = False,
) -> None:
    """Keep the policy current and ship events to the server (run as root)."""
    state = eventlog.state_dir()
    try:
        config = load_config(state)
        client = client_for(config)
    except EnrollError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    if config.server.startswith("http://"):
        typer.echo(HTTP_WARNING, err=True)
    if not once:
        typer.echo(f"AgentWatch daemon: {config.server}, state folder {state}", err=True)
    Agent(config, state, client).run(once=once)


def doctor_command() -> None:
    """Check that this laptop is protected, and print how to fix anything that isn't."""
    from datetime import UTC, datetime

    from agentwatch.daemon import doctor

    checks = doctor.doctor_checks(datetime.now(UTC))
    for check in checks:
        typer.echo(f"{'ok  ' if check.ok else 'FAIL'}  {check.name}: {check.detail}")
        if not check.ok and check.fix:
            typer.echo(f"      Fix: {check.fix}")
    if not all(check.ok for check in checks):
        raise typer.Exit(1)
