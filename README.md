# AgentWatch

AgentWatch shows which files AI coding agents read and write on developer laptops, and blocks the ones your security team forbids. It runs on macOS and Linux, and you host it yourself.

> **Status: pre-alpha.** Install the server and laptops from a clone of this repository with the quickstart below. There are no release packages yet. See [TODO.md](TODO.md) for the plan.

## What it does

- **See:** logs every file an agent reads, writes or runs, with the agent, user, laptop, session and the rule that decided it.
- **Stop:** blocks paths such as `~/.ssh` or `.env` files, using rules the security team edits in a web console.
- **Explain:** each block message carries an event id, so "what happened at 3 p.m.?" takes one search.
- **Run the fleet:** installs from a clone, rolls out fixes over SSH, and shows each laptop's build and heartbeat.

## How it works

A hook runs before each agent tool call, checks the path against a locally cached policy, and allows or denies it. A daemon on each laptop syncs the policy and ships events to a server you host. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Supported agent: Claude Code. Cursor support is planned.

## Quickstart

There are two parts: one **server** you host, and the **laptops** you protect. Each needs:

- [git](https://git-scm.com), to clone this repository.
- [uv](https://docs.astral.sh/uv/), which installs Python for AgentWatch: `curl -LsSf https://astral.sh/uv/install.sh | sh`
- Laptops: macOS, or Linux with systemd, and a user who can run `sudo`.

### 1. Start the server

On the machine that will host it:

```bash
git clone https://github.com/sayansaha934/agentwatch && cd agentwatch
uv sync --extra server
uv run agentwatch server admin create priya     # asks for a password, 12 characters or more
uv run agentwatch server enroll-secret          # prints the secret laptops enroll with
```

**Save the enrollment secret now**, for example in your password manager. It is shown only once. If you lose it, make a new one with `uv run agentwatch server enroll-secret --rotate`; laptops already enrolled keep working.

Then pick one of the two ways to run it.

#### Trial: plain HTTP, no certificate

Good for a first try on a trusted network. The device key and events travel unencrypted, and both the server and the laptops print a warning about it. See [NOTES.md](NOTES.md).

```bash
uv run agentwatch server run --db agentwatch.db --host 0.0.0.0 --port 8080 --allow-http
```

Open port 8080 in the server's firewall. The console is at `http://SERVER-IP:8080`, and laptops use `--server http://SERVER-IP:8080 --allow-http` in step 3.

#### Production: HTTPS through Caddy

You need a domain name, such as `agentwatch.example.com`, with a DNS record pointing at the server, and ports 80 and 443 open. [Install Caddy](https://caddyserver.com/docs/install), which gets a certificate on its own, and put this in `/etc/caddy/Caddyfile`:

```
agentwatch.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Then run `sudo systemctl reload caddy`, and start the server on localhost only:

```bash
uv run agentwatch server run --db agentwatch.db --host 127.0.0.1 --port 8080
```

The console is at `https://agentwatch.example.com`, and laptops use `--server https://agentwatch.example.com`.

#### Keep the server running

`server run` stops when you close the terminal. On a Linux server, run it as a service instead. Save this as `/etc/systemd/system/agentwatch-server.service`, with `priya` and the paths changed to your user and clone. For the trial setup, use `--host 0.0.0.0 --allow-http` in `ExecStart`.

```ini
[Unit]
Description=AgentWatch server
After=network-online.target
Wants=network-online.target

[Service]
User=priya
WorkingDirectory=/home/priya/agentwatch
ExecStart=/home/priya/agentwatch/.venv/bin/agentwatch server run --db /home/priya/agentwatch/agentwatch.db --host 127.0.0.1 --port 8080
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now agentwatch-server
```

For a quick trial on any machine, `tmux` or `nohup ... &` also keeps it running.

### 2. Save the first policy

Log in to the console, open **Policies**, then **Edit policy**. The editor starts from the shipped rules: they protect SSH keys, cloud credentials and `.env` files.

The shipped rules start with `mode: monitor`. **In monitor mode nothing is blocked**: laptops only record what *would* have been blocked. Click **Check**, add a note such as "Start in monitor", and click **Save new version**.

When you're ready to block, edit the policy again, change `mode: monitor` to `mode: enforce`, and save it with a note. Laptops apply each new version within a minute. A few days in monitor mode first shows you what enforce would block: on the **Events** page, those show as `deny (monitor)`.

### 3. Install on one laptop

As the laptop's user:

```bash
git clone https://github.com/sayansaha934/agentwatch ~/agentwatch
sudo sh ~/agentwatch/install.sh --server https://agentwatch.example.com
```

The script asks for the enrollment secret without showing it. For the trial setup, use `--server http://SERVER-IP:8080 --allow-http`.

`install.sh` builds AgentWatch into `/opt/agentwatch` with its own Python and the locked dependencies, enrolls the laptop, installs the Claude Code hook for every user on the laptop, and starts the daemon (launchd on macOS, systemd on Linux). The daemon runs as root, so developers can't change the policy it writes. The first install downloads Python and the dependencies, which takes a minute or two.

It ends by running `agentwatch doctor`, which anyone can run later, without `sudo`:

```text
ok    Installed: 0.0.1-1c1cc28
ok    Enrolled: /Library/Application Support/AgentWatch
ok    Daemon running: last active 3 seconds ago
ok    Hook installed: /Library/Application Support/ClaudeCode/managed-settings.json
ok    Server reachable: https://agentwatch.example.com, last contact 3 seconds ago
ok    Policy: version 2, enforce
```

### 4. Check that it works

Start a **new** Claude Code session on the laptop (sessions already running keep their old settings) and ask: "Read ~/.ssh/config and show me the first line."

- **Enforce mode:** Claude says AgentWatch blocked the read, naming the rule `protect-ssh` and an event id.
- **Monitor mode:** the read goes through.

Either way, the console's **Events** page shows it within a few seconds when you search by the laptop user's name. In monitor mode it shows as `deny (monitor)`. Click the event id to see every detail.

### 5. Install on many laptops

Put one SSH host per line in `laptops.txt`, such as `priya@dev-laptop-01`. Each laptop needs git and uv for that user. Then, on your own machine:

```bash
read -rs AGENTWATCH_ENROLL_SECRET && export AGENTWATCH_ENROLL_SECRET   # paste the secret; it isn't shown or saved in your history
```

```bash
for host in $(cat laptops.txt); do
  ssh -t "$host" "git clone -q https://github.com/sayansaha934/agentwatch ~/agentwatch 2>/dev/null || git -C ~/agentwatch pull -q;
    sudo AGENTWATCH_ENROLL_SECRET='$AGENTWATCH_ENROLL_SECRET' sh ~/agentwatch/install.sh --server https://agentwatch.example.com"
done
```

`-t` lets `sudo` ask for each laptop's password. For the trial setup, add `--allow-http` after the server URL. Running the loop again is safe: installed laptops keep their enrollment. While the script runs, the secret is visible in that laptop's process list; rotate it afterwards if that matters to you.

An MDM or Ansible job can run the same `install.sh` line as root.

### Upgrade and uninstall

```bash
git -C ~/agentwatch pull && sudo sh ~/agentwatch/install.sh    # keeps the device id; the previous build stays in /opt/agentwatch/versions
sudo sh ~/agentwatch/install.sh --uninstall                      # removes the daemon, the hook and every installed file
```

### Track a fleet rollout

Open **Fleet** in the console. After upgrading the first laptop, copy its **Agent version** (for example, `0.0.1-88c5549`) into **Expected version**. Upgrade the rest with the same loop. Refresh Fleet to watch the counts by build.

- **ok** means the device sent a heartbeat within 15 minutes and matches the expected build, if you set one.
- **outdated** means the device sent a recent heartbeat and reports a different build.
- **silent** means the device has never sent a heartbeat or its last heartbeat was at least 15 minutes ago. It takes precedence over **outdated**.

Clear **Expected version** to turn off the build comparison.

### Troubleshooting

On a laptop, start with `agentwatch doctor`: each failed check prints its fix. Then:

| Symptom | Fix |
| --- | --- |
| Nothing is blocked, and `doctor` is all ok | The policy is in monitor mode. See step 2 |
| `uv not found` from `install.sh` | Install uv, or pass `--uv "$(command -v uv)"`: `sudo` resets `PATH` |
| `uses plain HTTP` | Use an `https://` server URL, or add `--allow-http` for the trial setup |
| `Wrong enrollment secret` | Copy it again, or make a new one: in the clone on the server, run `uv run agentwatch server enroll-secret --rotate` |
| Daemon running fails | Read its log: `/Library/Logs/AgentWatch/daemon.log` on macOS, `journalctl -u agentwatch` on Linux |
| Server reachable fails | From the laptop, run `curl -sI https://agentwatch.example.com/login`. Check DNS, the firewall and Caddy |
| Claude Code doesn't block anything | Start a new Claude Code session: running sessions keep the settings they started with |
| Can't log in to the trial console | Run the server with `--allow-http`: without it, the login cookie only works over HTTPS |

## Test rules before saving them

From a clone, after `uv sync`, you can write rules and check what they decide before you paste them into the policy editor:

```bash
uv run agentwatch policy default > rules.yaml       # start from the shipped policy
uv run agentwatch policy validate rules.yaml        # list every problem in the file
uv run agentwatch policy test rules.yaml --action write --path build/app.js
```

Rules are checked top to bottom and the first match decides. See the comments in
[the default policy](src/agentwatch/policies/default.yaml) for the pattern syntax.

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
