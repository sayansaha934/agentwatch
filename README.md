# AgentWatch

AgentWatch shows which files AI coding agents read and write on developer laptops, and blocks the ones your security team forbids. It runs on macOS and Linux, and you host it yourself.

> **Status: pre-alpha.** The repository skeleton exists. Nothing is ready to install yet. See [TODO.md](TODO.md) for the plan.

## What it will do

- **See:** log every file an agent reads, writes or runs, with the agent, user, laptop, session and the rule that decided it.
- **Stop:** block paths such as `~/.ssh` or `.env` files, using rules the security team edits in a web UI.
- **Explain:** each block message carries an event ID, so "what happened at 3 p.m.?" takes one search.
- **Run the fleet:** install with one command, see each laptop's version, and push signed updates with automatic rollback.

## How it works

A hook runs before each agent tool call, checks the path against a locally cached policy, and allows or denies it. A daemon on each laptop syncs the policy and ships events to a server you host. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Supported agents: Claude Code first, then Cursor.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-extras
uv run pytest
uv run ruff check
uv run pyright
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
