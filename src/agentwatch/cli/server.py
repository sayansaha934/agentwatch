"""`agentwatch server`: run the control server and manage admins.

Needs the `server` extra (`pip install 'agentwatch[server]'`). Server modules are
imported inside each command so the laptop install's `agentwatch` keeps working
without them.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

if TYPE_CHECKING:
    from sqlalchemy import Engine

server_app = typer.Typer(help="Run the control server and manage its admins.", no_args_is_help=True)
admin_app = typer.Typer(help="Manage web console admins.", no_args_is_help=True)
server_app.add_typer(admin_app, name="admin")

DbOption = Annotated[Path, typer.Option("--db", help="SQLite database file. Created if missing.")]
DEFAULT_DB = Path("agentwatch.db")

HTTP_WARNING = (
    "WARNING: --allow-http is set. Logins, device keys and events travel unencrypted. "
    "Use this only for a trial; put the server behind a TLS proxy such as Caddy for real use."
)


def _engine(db: Path) -> Engine:
    try:
        from agentwatch.server.db import make_engine, migrate
    except ImportError:
        typer.echo("The server needs extra packages: pip install 'agentwatch[server]'", err=True)
        raise typer.Exit(1) from None
    engine = make_engine(str(db))
    migrate(engine)
    return engine


@server_app.command()
def run(
    db: DbOption = DEFAULT_DB,
    host: Annotated[str, typer.Option(help="Address to listen on.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on.")] = 8080,
    allow_http: Annotated[
        bool,
        typer.Option("--allow-http", help="Serve logins over plain HTTP (no TLS proxy). Prints a warning."),
    ] = False,
) -> None:
    """Start the web console and device API. Applies database migrations first."""
    import uvicorn

    from agentwatch.server.app import create_app

    engine = _engine(db)
    if allow_http:
        typer.echo(HTTP_WARNING, err=True)
    typer.echo(f"AgentWatch server on http://{host}:{port} (database {db})", err=True)
    uvicorn.run(create_app(engine, allow_http=allow_http), host=host, port=port, proxy_headers=True)


@server_app.command("enroll-secret")
def enroll_secret(
    db: DbOption = DEFAULT_DB,
    rotate: Annotated[
        bool, typer.Option("--rotate", help="Replace the secret. Enrolled laptops keep working.")
    ] = False,
) -> None:
    """Create the secret laptops use with `agentwatch enroll`. Shown only when created."""
    engine = _engine(db)
    from agentwatch.server.db import has_enroll_secret, rotate_enroll_secret

    if has_enroll_secret(engine) and not rotate:
        typer.echo(
            "An enrollment secret already exists. It is shown only when created; "
            "run again with --rotate to make a new one.",
            err=True,
        )
        raise typer.Exit(1)
    typer.echo(rotate_enroll_secret(engine))
    typer.echo(
        "Laptops enroll with this secret: install.sh asks for it, or reads AGENTWATCH_ENROLL_SECRET. "
        "It is shown only now; store it like a password.",
        err=True,
    )


@admin_app.command("create")
def admin_create(
    username: Annotated[str, typer.Argument(help="Login name for the new admin.")],
    db: DbOption = DEFAULT_DB,
) -> None:
    """Create a web console admin. Asks for the password twice."""
    engine = _engine(db)
    from agentwatch.server.db import AdminExistsError, create_admin

    password = typer.prompt("Password", hide_input=True, confirmation_prompt=True)
    try:
        create_admin(engine, username, password)
    except (AdminExistsError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    typer.echo(f"Created admin {username}.")
