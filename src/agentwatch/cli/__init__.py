"""Admin and operator command line (`agentwatch`). Not used by the hook."""

import typer

from agentwatch import __version__
from agentwatch.cli.policy import policy_app

app = typer.Typer(help="AgentWatch: see and control what AI coding agents touch.", no_args_is_help=True)
app.add_typer(policy_app, name="policy")


@app.command()
def version() -> None:
    """Print the installed AgentWatch version."""
    typer.echo(__version__)


def main() -> None:
    app()
