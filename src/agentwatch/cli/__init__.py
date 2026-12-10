"""Admin and operator command line (`agentwatch`). Not used by the hook."""

import typer

from agentwatch import __version__
from agentwatch.cli.agent import daemon_command, doctor_command, enroll_command
from agentwatch.cli.hook import hook_app
from agentwatch.cli.log import log
from agentwatch.cli.policy import policy_app
from agentwatch.cli.server import server_app

app = typer.Typer(help="AgentWatch: see and control what AI coding agents touch.", no_args_is_help=True)
app.add_typer(policy_app, name="policy")
app.add_typer(hook_app, name="hook")
app.add_typer(server_app, name="server")
app.command()(log)
app.command("enroll")(enroll_command)
app.command("daemon")(daemon_command)
app.command("doctor")(doctor_command)


@app.command()
def version() -> None:
    """Print the installed AgentWatch version."""
    typer.echo(__version__)


def main() -> None:
    app()
