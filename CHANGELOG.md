# Changelog

Notable changes to AgentWatch. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-10

The first version. Laptops install from a clone of this repository; see [NOTES.md](NOTES.md) for what is left out and what not to trust yet.

### Added

- **Policy engine:** YAML rules matched top to bottom, first match wins, with `monitor` and `enforce` modes. Paths are resolved, including `~`, `..` and symlinks, before matching. The shipped policy protects SSH keys, cloud credentials and `.env` files, and starts in `monitor` mode.
- **Policy CLI:** `agentwatch policy default`, `validate`, `test` and `compile`.
- **Claude Code hook:** `agentwatch-hook claude-code` checks Read, Write, Edit, MultiEdit, NotebookEdit, LS, Glob, Grep and Bash calls. It imports only the standard library (p99 33 to 43 ms against a 50 ms budget, measured on macOS) and falls back to a built-in secrets list if the policy can't be read. `agentwatch hook install` writes it into Claude Code's managed settings.
- **Local event log:** one JSONL line per checked path, rotated, readable with `agentwatch log` (filters for time, decision, rule and event id).
- **Server:** admin login, a policy editor that checks a policy before saving and keeps every version with its author and note, event search by user, time, rule and decision, an event detail page, and a Fleet page with **ok**, **outdated** and **silent** statuses and counts by build. FastAPI, SQLite with Alembic migrations, and server-rendered pages.
- **Device API:** enrollment with a shared secret, device keys stored only as hashes, policy pull with ETags, event upload with deduplication by id, and heartbeats that report the build and OS.
- **Laptop daemon:** pulls the policy every 30 seconds, uploads events every 5 seconds, and sends a heartbeat every minute. It runs under launchd on macOS and systemd on Linux, and writes `daemon.status`.
- **`install.sh`:** installs from the clone with locked, hash-checked dependencies and its own Python under `/opt/agentwatch`. It enrolls the laptop, installs the hook and starts the daemon. Upgrade by running it again after `git pull`; `--uninstall` removes everything.
- **`agentwatch doctor`:** checks the install, enrollment, daemon, hook, server and policy without `sudo`, and prints a fix for each failure.
- **Docs:** README quickstart from the server through many laptops, architecture, ADRs 0001 to 0007, hook performance measurements, and a guide to adding an agent.
- **CI:** lint, types and tests on macOS and Ubuntu with Python 3.12 and 3.13, and a clean install, upgrade and uninstall test on Ubuntu.

### Security

- Plain HTTP between laptops and the server works only with `--allow-http`, and prints a warning. Use HTTPS for anything beyond a trial.
- The policy file on laptops is owned by root and can't be changed by developers. The managed settings that hold the hook are owned by root.

[0.1.0]: https://github.com/sayansaha934/agentwatch/commits/main
