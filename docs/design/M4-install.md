# M4: Install, enroll, doctor (first version)

- Status: Proposed
- Date: 2026-12-10
- Milestone: M4 in [TODO.md](../../TODO.md)

## Goal

**S1:** Priya installs AgentWatch on 20 mixed macOS and Linux laptops using only the GitHub repository.

Done when someone who has never seen the project installs the server and 2 laptops (1 macOS, 1 Linux) from the README alone.

Today a laptop needs a clone, `uv sync`, three `sudo` commands and a daemon someone keeps running by hand. After M4:

```bash
curl -fsSL https://github.com/sayansaha934/agentwatch/releases/download/v0.1.0/install.sh \
  | sudo AGENTWATCH_ENROLL_SECRET=... sh -s -- --server https://agentwatch.example.com
agentwatch doctor
```

## What it includes, and why

| Item | Needed for |
| --- | --- |
| Release on a git tag: wheel, locked requirements, `install.sh` and `SHA256SUMS` on GitHub Releases | `install.sh` needs a fixed thing to download |
| `install.sh` (macOS and Linux): install, enroll, start the daemon, install the hook | S1: one command per laptop |
| `install.sh --uninstall` | S1: a bad install must be removable without a guide |
| launchd job (macOS) and systemd service (Linux) for the daemon | The daemon must survive logout and reboot |
| `agentwatch doctor` | S1: with 20 laptops, find the broken one and say how to fix it |
| `Dockerfile` and `docker-compose.yml` for the server | S1: "server up in 5 minutes" |
| README quickstart and a short troubleshooting section | Done-when: the README alone |
| CI job running the real installer on clean macOS and Ubuntu runners | Proof that the README commands work on a machine that has never seen the project |

### Cut from TODO.md, agreed 2026-12-10

| Cut | Why |
| --- | --- |
| Sigstore signatures | Moved to M5, where self-update needs them. M4 checks SHA-256 checksums fixed in the release's `install.sh`, downloaded over HTTPS |
| `--mode monitor` on `enroll` | Mode already lives in the policy |
| Clock skew and hook latency checks in `doctor` | Not needed to find a broken install |
| `docs/deploy-macos.md`, `docs/deploy-linux.md`, `docs/troubleshooting.md` | One README section each is enough for v1 |
| systemd unit for the server | Docker and the `uv run` route in the README cover it |
| Clean VM tests | Fresh GitHub Actions runners are clean machines. The "never seen it" walkthrough stays a human check at the end |
| Publishing to PyPI or a container registry | GitHub Releases and `docker compose up --build` from a clone are enough |

## What exists today

- `agentwatch enroll --server URL [--allow-http]` reads the secret from `AGENTWATCH_ENROLL_SECRET` or a prompt, writes `device.json` (0600) and sets the state folder to 1777 (`src/agentwatch/daemon/agent.py`). It already runs without a terminal.
- `agentwatch daemon` loops forever; `--once` does one round (`src/agentwatch/cli/agent.py`).
- `agentwatch hook install --command PATH` writes the hook into Claude Code's managed settings file, which only root can change, and replaces an earlier AgentWatch hook, so running it twice is safe (`src/agentwatch/hooksetup.py`).
- The state folder is `/Library/Application Support/AgentWatch` on macOS and `/var/lib/agentwatch` on Linux (`src/agentwatch/core/eventlog.py`).
- CI runs lint, types and tests on macOS and Ubuntu with Python 3.12 and 3.13 (`.github/workflows/ci.yml`).
- The README tells the developer to run `agentwatch hook install` without `sudo`. That is wrong: it writes a root-owned file. The quickstart rewrite fixes it.

### Folder permissions, tested 2026-12-10 on macOS

`scripts/check-policy-permissions.sh`, run by the developer with `sudo`:

| State folder | Hook reads the root-owned policy | Hook writes its log | Developer can replace the policy |
| --- | --- | --- | --- |
| 0777 | yes | yes | **yes (hole)** |
| 1777 (sticky) | yes | yes | no |

So the installer keeps the 1777 folder that `enroll` sets, and only the root daemon writes the policy. The CI install job runs the same script on Ubuntu.

## Decisions

Agreed on 2026-12-10, all as recommended:

1. **Signing:** SHA-256 checksums now, Sigstore in M5.
2. **Download source:** GitHub Releases, not PyPI.
3. **`doctor`:** a small version in M4.
4. **Clean machines:** fresh GitHub Actions macOS and Ubuntu runners, plus one human walkthrough at the end.

## Design

### Layout on a laptop

```
/opt/agentwatch/
  bin/uv                         pinned uv, checked against a SHA-256 in install.sh
  python/                        Python installed by uv (UV_PYTHON_INSTALL_DIR)
  versions/0.1.0/                venv: AgentWatch and its locked dependencies
  current -> versions/0.1.0      everything below points through this link
/usr/local/bin/agentwatch -> /opt/agentwatch/current/bin/agentwatch
<state folder>                   1777; device.json, policy, event log (unchanged from M3)
```

Everything under `/opt/agentwatch` is owned by root and not writable by others. The hook command in the managed settings is `/opt/agentwatch/current/bin/agentwatch-hook claude-code`, so the M5 updater changes the link and never edits the settings file.

### Release (on a `v*` tag)

A workflow with `contents: write`:

1. Fails unless the tag matches `agentwatch.__version__`.
2. `uv build` makes the wheel and sdist.
3. `uv export --no-dev --no-emit-project --format requirements-txt` writes `requirements.txt` with hashes for the laptop dependencies (no `server` extra).
4. Fills the version and the SHA-256 of the wheel and `requirements.txt` into a copy of `install.sh`.
5. Attaches the wheel, sdist, `requirements.txt`, the filled `install.sh` and `SHA256SUMS` to a GitHub Release.

### install.sh

POSIX `sh`, run as root. Flags: `--server URL`, `--allow-http`, `--uninstall`, and `--wheel PATH --requirements PATH` to install local files (used by CI before any release exists). The secret comes from `AGENTWATCH_ENROLL_SECRET`, or a prompt when there is a terminal.

Steps, each safe to repeat:

1. Refuse unless root, and unless macOS or Linux with systemd.
2. Download the pinned `uv` for this OS and CPU from its GitHub release and check it against the SHA-256 in the script. Skip if the right version is already in `/opt/agentwatch/bin`.
3. `uv venv --python 3.12` into `versions/<ver>`, then `uv pip install --require-hashes -r requirements.txt` and the wheel with `--no-deps`, each file checked against its SHA-256 first. Skip if that version is already installed.
4. Point `current` at it and link `/usr/local/bin/agentwatch`.
5. Enroll if `device.json` is missing. An enrolled laptop keeps its device id.
6. Write the service file and (re)start it:
   - macOS: `/Library/LaunchDaemons/dev.agentwatch.daemon.plist` with `RunAtLoad` and `KeepAlive`, loaded with `launchctl bootout` then `bootstrap system`. Log: `/Library/Logs/AgentWatch/daemon.log`.
   - Linux: `/etc/systemd/system/agentwatch.service` with `Restart=always`, then `systemctl daemon-reload` and `enable --now`. Log: the journal.
7. `agentwatch hook install --command /opt/agentwatch/current/bin/agentwatch-hook`.
8. Run `agentwatch daemon --once`, so the policy is in place before the script ends, then `agentwatch doctor`.

`--uninstall` stops and removes the service, removes the hook from the managed settings, and deletes `/opt/agentwatch`, the `/usr/local/bin` link and the state folder. Events not yet shipped are lost; the server keeps what it has.

### doctor

`agentwatch doctor` runs as the developer, without `sudo`, prints one line per check, prints the fix under each failure, and exits 1 if any check fails.

| Check | Passes when | Fix printed |
| --- | --- | --- |
| Installed | `/opt/agentwatch/current` points at the running version | Run install.sh again |
| Enrolled | `device.json` exists | `sudo agentwatch enroll --server URL` |
| Daemon running | `launchctl print system/dev.agentwatch.daemon` or `systemctl is-active agentwatch` says so | The command to start it, and where its log is |
| Hook installed | The managed settings hold the AgentWatch hook, and its program exists | `sudo agentwatch hook install --command ...` |
| Server reachable | The daemon last talked to the server under 2 minutes ago | The last error, from the daemon |
| Policy | The policy file loads; shows its version | Wait for the daemon, or check the server has a saved policy |

`device.json` is root-only, so the daemon writes `daemon.status` (0644, through a rename) after each round: server URL, time of the last successful policy check and upload, and the last error. That file is the only daemon change in M4.

### Server in Docker

`Dockerfile`: `python:3.12-slim` plus pinned `uv`, `uv sync --locked --no-dev --extra server`, running as a non-root user, `agentwatch server run --host 0.0.0.0 --db /data/agentwatch.db`.

`docker-compose.yml`: that image, a named volume at `/data`, and port `127.0.0.1:8080`, so only a proxy on the same host reaches it. The README keeps the Caddy example for HTTPS. Admin and secret come from `docker compose exec agentwatch agentwatch server admin create ...` and `... enroll-secret`.

## Test plan

- **Unit:** `doctor` checks against fake folders, settings files and service commands; each failure prints its fix. The daemon writes `daemon.status` with the last error after a failed round and clears it after a good one.
- **Installer, real, in CI** (`install` job on `ubuntu-latest` and `macos-latest`):
  1. build the wheel and requirements, start a server with `uv run`, save a policy
  2. `sudo sh install.sh --wheel ... --requirements ... --server http://127.0.0.1:8080 --allow-http`
  3. `agentwatch doctor` passes as the runner user
  4. the hook, run as the runner user, blocks a test path, and the event reaches the server
  5. run `install.sh` again: nothing changes, same device id
  6. `--uninstall`: no service, no hook, no `/opt/agentwatch`
  7. on Ubuntu, `scripts/check-policy-permissions.sh` shows no hole
- **Shell:** `shellcheck install.sh` in CI.
- **Docker:** CI builds the image and checks `/login` answers.
- **By hand:** the release workflow on a `v0.1.0-rc1` tag. Then the README walkthrough on this Mac and one Linux machine, by someone who hasn't seen the project.

## Rollout and rollback

Nothing is installed anywhere yet, so there is nothing to migrate. `install.sh --uninstall` is the rollback for a laptop. A bad release is deleted from GitHub Releases, and the previous `install.sh` URL still points at the previous version.

## Risks

- **Admins can uninstall it.** A developer with `sudo` can remove AgentWatch. M4 does not prevent that; M5's "silent device" status on the fleet page shows it. MDM can push the install again.
- **`curl | sudo sh` trusts GitHub and HTTPS.** The checksums inside `install.sh` protect what it downloads, not the script itself. M5 adds Sigstore signatures.
- **GitHub macOS runners may restrict `launchctl bootstrap system`.** If they do, the macOS CI job checks the plist and runs the daemon directly, and the by-hand walkthrough covers launchd.

## Tasks

1. **This design doc.**
2. **Installer.** `install.sh` with `--wheel`/`--requirements`, service files, `--uninstall`, the CI install job and shellcheck. Done when the CI job passes on both runners.
3. **Release and Docker.** The tag workflow, `Dockerfile`, `docker-compose.yml`, and the Docker CI check. Done when an `rc` tag produces a release whose `install.sh` installs on this Mac.
4. **Doctor and README.** `daemon.status`, `agentwatch doctor`, the README quickstart and troubleshooting, and the `hook install` fix. Done when a person completes the README walkthrough on 1 macOS and 1 Linux laptop.
