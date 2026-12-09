"""Admin and operator command line (`agentwatch`). Not used by the hook."""

import typer

from agentwatch import __version__

app = typer.Typer(help="AgentWatch: see and control what AI coding agents touch.", no_args_is_help=True)


@app.command()
def version() -> None:
    """Print the installed AgentWatch version."""
    typer.echo(__version__)


@app.callback()
def _root() -> None:
    """Keeps `version` as a subcommand while it is the only one."""


def main() -> None:
    app()
