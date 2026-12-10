# AgentWatch

AgentWatch shows which files AI coding agents read and write on developer laptops, and blocks the ones your security team forbids. It runs on macOS and Linux, and you host it yourself.

> **Status: pre-alpha.** Install the server and laptops from a clone of this repository with the quickstart below. There are no release packages yet. See [TODO.md](TODO.md) for the plan.

## What it will do

- **See:** log every file an agent reads, writes or runs, with the agent, user, laptop, session and the rule that decided it.
- **Stop:** block paths such as `~/.ssh` or `.env` files, using rules the security team edits in a web UI.
- **Explain:** each block message carries an event ID, so "what happened at 3 p.m.?" takes one search.
- **Run the fleet:** install from a clone, roll out fixes over SSH, and see each laptop's build and heartbeat.

## How it works

A hook runs before each agent tool call, checks the path against a locally cached policy, and allows or denies it. A daemon on each laptop syncs the policy and ships events to a server you host. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Supported agents: Claude Code first, then Cursor.

## Try the policy engine

Write rules and check what they decide before you save them on the server:

```bash
uv run agentwatch policy default > rules.yaml       # start from the shipped policy
uv run agentwatch policy validate rules.yaml        # list every problem in the file
uv run agentwatch policy test rules.yaml --action write --path build/app.js
uv run agentwatch policy compile rules.yaml -o policy.compiled.json   # JSON form the hook reads
```

Rules are checked top to bottom and the first match decides. See the comments in
[the default policy](src/agentwatch/policies/default.yaml) for the pattern syntax.

## Quickstart

You need [git](https://git-scm.com) and [uv](https://docs.astral.sh/uv/) on the server and on each laptop. Laptops run macOS or Linux with systemd.

### 1. Server (about 5 minutes)

The server keeps policy versions and events in one SQLite file and serves the web console and the laptop API. On the machine that will host it:

```bash
git clone https://github.com/sayansaha934/agentwatch && cd agentwatch
uv sync --extra server
uv run agentwatch server admin create priya     # asks for a password, 12 characters or more
uv run agentwatch server enroll-secret          # prints the secret laptops enroll with; shown only once
uv run agentwatch server run --db agentwatch.db --host 127.0.0.1 --port 8080
```

The server speaks plain HTTP and expects a TLS proxy in front of it. With [Caddy](https://caddyserver.com), which gets a certificate on its own:

```
agentwatch.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Open `https://agentwatch.example.com`, log in, and save a policy under **Policies**.

For a trial without a certificate, run the server with `--host 0.0.0.0 --allow-http` and give laptops `--allow-http` below. The device key and events then travel unencrypted, and both sides print a warning. See [NOTES.md](NOTES.md).

### 2. One laptop (2 commands)

As a user who can run `sudo`:

```bash
git clone https://github.com/sayansaha934/agentwatch ~/agentwatch
sudo AGENTWATCH_ENROLL_SECRET=<secret> sh ~/agentwatch/install.sh --server https://agentwatch.example.com
```

`install.sh` builds AgentWatch into `/opt/agentwatch` with its own Python and the locked dependencies, enrolls the laptop, installs the Claude Code hook for every user on it, and starts the daemon (launchd on macOS, systemd on Linux). The daemon runs as root, so developers can't change the policy it writes. Leave out `AGENTWATCH_ENROLL_SECRET` and the script asks for the secret.

It ends by running `agentwatch doctor`, which anyone can run later, without `sudo`:

```text
ok    Installed: 0.0.1-1c1cc28
ok    Enrolled: /Library/Application Support/AgentWatch
ok    Daemon running: last active 3 seconds ago
ok    Hook installed: /Library/Application Support/ClaudeCode/managed-settings.json
ok    Server reachable: https://agentwatch.example.com, last contact 3 seconds ago
ok    Policy: version 2, enforce
```

New Claude Code sessions now ask AgentWatch before each file, search and shell tool call. A blocked call shows the rule and an event id; **Events** on the server finds it by user and time, and `/events/<event id>` opens it.

### 3. Twenty laptops

The same two commands over SSH, one laptop at a time (`-t` lets `sudo` ask for a password):

```bash
for host in $(cat laptops.txt); do
  ssh -t "$host" "git clone -q https://github.com/sayansaha934/agentwatch ~/agentwatch 2>/dev/null || git -C ~/agentwatch pull -q;
    sudo AGENTWATCH_ENROLL_SECRET='$AGENTWATCH_ENROLL_SECRET' sh ~/agentwatch/install.sh --server https://agentwatch.example.com"
done
```

An MDM or Ansible job can run the same `install.sh` line as root. Running it again on an installed laptop is safe.

### Upgrade and uninstall

```bash
git -C ~/agentwatch pull && sudo sh ~/agentwatch/install.sh    # keeps the device id; the previous build stays in /opt/agentwatch/versions
sudo sh ~/agentwatch/install.sh --uninstall                      # removes the daemon, the hook and every installed file
```

### Track a fleet rollout

Open **Fleet** in the server console. After upgrading the first laptop, copy its **Agent version** (for example, `0.0.1-88c5549`) into **Expected version**. Upgrade the rest with the same pull-and-install command over SSH. Refresh Fleet to watch the counts by build.

- **ok** means the device sent a heartbeat within 15 minutes and matches the expected build, if you set one.
- **outdated** means the device sent a recent heartbeat and reports a different build.
- **silent** means the device has never sent a heartbeat or its last heartbeat was at least 15 minutes ago. It takes precedence over **outdated**.

Clear **Expected version** to turn off the build comparison.

### Troubleshooting

Start with `agentwatch doctor`: each failed check prints its fix. Then:

| Symptom | Fix |
| --- | --- |
| `uv not found` from `install.sh` | Install uv, or pass `--uv "$(command -v uv)"`: `sudo` resets `PATH` |
| `uses plain HTTP` | Use an `https://` server URL, or add `--allow-http` for a trial |
| `Wrong enrollment secret` | Copy it again, or make a new one on the server with `agentwatch server enroll-secret --rotate` |
| Daemon running fails | Read its log: `/Library/Logs/AgentWatch/daemon.log` on macOS, `journalctl -u agentwatch` on Linux |
| Server reachable fails | `curl -sI https://agentwatch.example.com/login` from the laptop; check DNS, firewall and the proxy |
| Claude Code doesn't block anything | Start a new Claude Code session: running sessions keep the settings they started with |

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
