# AgentWatch

AgentWatch shows which files AI coding agents read and write on developer laptops, and blocks the ones your security team forbids. It runs on macOS and Linux, and you host it yourself.

> **Status: pre-alpha.** The hook, control server and laptop daemon run from a clone of this repository. There is no installer or service setup yet (milestone M4). See [TODO.md](TODO.md) for the plan.

## What it will do

- **See:** log every file an agent reads, writes or runs, with the agent, user, laptop, session and the rule that decided it.
- **Stop:** block paths such as `~/.ssh` or `.env` files, using rules the security team edits in a web UI.
- **Explain:** each block message carries an event ID, so "what happened at 3 p.m.?" takes one search.
- **Run the fleet:** install with one command, see each laptop's version, and push signed updates with automatic rollback.

## How it works

A hook runs before each agent tool call, checks the path against a locally cached policy, and allows or denies it. A daemon on each laptop syncs the policy and ships events to a server you host. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Supported agents: Claude Code first, then Cursor.

## Try the policy engine

The laptop hook arrives in milestone M2. You can already write rules and check what they decide:

```bash
uv run agentwatch policy default > rules.yaml       # start from the shipped policy
uv run agentwatch policy validate rules.yaml        # list every problem in the file
uv run agentwatch policy test rules.yaml --action write --path build/app.js
uv run agentwatch policy compile rules.yaml -o policy.compiled.json   # JSON form the hook reads
```

Rules are checked top to bottom and the first match decides. See the comments in
[the default policy](src/agentwatch/policies/default.yaml) for the pattern syntax.

## Run the control server

The server keeps policy versions and events in one SQLite file and serves the web console and the laptop API. From a clone, on the machine that will host it:

```bash
uv sync --extra server
uv run agentwatch server admin create priya     # asks for a password, 12 characters or more
uv run agentwatch server enroll-secret          # prints the secret laptops enroll with, once
uv run agentwatch server run --db agentwatch.db --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080`, log in, and save a policy under **Policies**. **Events** searches what laptops sent, by user and time, and `/events/<event id>` opens the event named in a block message.

The server speaks plain HTTP and expects a TLS proxy in front of it. With [Caddy](https://caddyserver.com), which gets a certificate on its own:

```
agentwatch.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

For a trial without a certificate, add `--allow-http` to `server run`, and to `enroll` below. The device key and events then travel unencrypted, and both commands print a warning. See [NOTES.md](NOTES.md).

## Connect a laptop

From a clone on the laptop, as an admin user. The daemon runs as root, so the developer can't change the policy it writes:

```bash
uv sync
sudo .venv/bin/agentwatch enroll --server https://agentwatch.example.com   # asks for the enrollment secret
sudo .venv/bin/agentwatch daemon        # keep running: policy every 30 s, events every 5 s
uv run agentwatch hook install          # as the developer: Claude Code now asks AgentWatch first
```

`agentwatch daemon --once` does one round of each and exits, which is handy for checking the setup.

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
