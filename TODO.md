# AgentWatch: free version plan

Goal: an open-source tool that shows which files AI coding agents touch on developer laptops and blocks access the security team forbids. It covers macOS and Linux. One Python package provides both the laptop agent and the self-hosted server.

Each milestone ends in something a user can run. Scenario tags (S1 to S5) point to the cases this plan must pass:

- S1: Priya installs on 20 mixed laptops using only the GitHub repo.
- S2: The security lead changes rules without an engineer.
- S3: Explain "blocked around 3 p.m." from the logs.
- S4: Roll a fix out to 20 laptops and see which have it.
- S5: A new maintainer adds a second agent; an outside contributor opens a PR.

## Decisions to confirm before coding

- [x] Language: Python 3.12+. Tooling: `uv` (env, lock, build), `ruff` (lint and format), `pyright` (types), `pytest`.
- [x] Laptop runtime: the installer uses `uv` to put a pinned Python and AgentWatch into a root-owned venv at `/opt/agentwatch/versions/<ver>`. `/opt/agentwatch/current` is a symlink to the active version. Nothing depends on the laptop's own Python.
- [x] Hook speed: the hook runs as a new process on every tool call, so it imports only the standard library. It reads a compiled JSON policy that the daemon writes. It never loads YAML, pydantic or the HTTP client. Budget: p99 under 50 ms, measured.
- [x] Server: FastAPI and Uvicorn, SQLite through SQLAlchemy 2 and Alembic, Jinja2 templates with htmx. No separate frontend build.
- [x] Laptop daemon: `httpx` for server calls, run by launchd (macOS) or systemd (Linux).
- [x] Policy format: YAML, validated with pydantic, rules matched top to bottom, first match wins.
- [x] First agent: Claude Code (PreToolUse hook plus managed settings). Second agent: Cursor hooks.
- [x] License: Apache-2.0.
- [x] Release signing: Sigstore (`sigstore-python`) on the wheel and the install script.

## M0. Repo foundation (S5)

- [x] `uv init --package`. Layout: `src/agentwatch/{core,hook,adapters,daemon,server,update,sandbox,cli}`, `tests/`, `docs/`.
- [x] Dependency rule: `core/` and `hook/` use only the standard library. A test enforces it by checking imports.
- [x] Optional extras: `agentwatch[server]` (FastAPI and friends) and the base install (laptop: httpx, pydantic, pyyaml).
- [x] LICENSE, README stub, CONTRIBUTING.md, SECURITY.md, CODE_OF_CONDUCT.md, CODEOWNERS (placeholder owner to replace).
- [x] `docs/ARCHITECTURE.md` and `docs/adr/` (one ADR for each decision above).
- [x] pre-commit hooks: ruff, ruff-format, pyright.
- [x] CI on GitHub Actions: lint, types and `pytest` on macOS and Ubuntu, Python 3.12 and 3.13. Fork PRs run with no secrets.
- [ ] Branch protection on `main`: CI must pass and a maintainer must approve.
- [x] Issue and PR templates.

Done when: a fresh clone passes `uv run pytest` and `uv run ruff check` on macOS and Linux.

## M1. Core: event schema and policy engine

- [x] `core.event.Event` (a standard-library dataclass): id, timestamp (UTC), device id, OS user, agent, agent version, session id, tool, action (`read|write|exec|delete`), path (absolute, resolved), cwd, decision, rule id, policy version, mode.
- [x] Policy YAML schema (pydantic, laptop and server side): `version`, `mode: monitor|enforce`, `rules[]` (id, description, actions, path globs, decision `allow|deny`, message).
- [x] Compiler: YAML policy to `policy.compiled.json`, which the hook loads with `json` alone.
- [x] Path variables: `~`, `${PROJECT}` (agent cwd or git root), `${HOME}`.
- [x] Glob matching (own glob-to-regex: `*`, `?`, `**`; case-insensitive on macOS). Symlinks and `..` are resolved before matching, so `./build/../../.ssh` can't slip through.
- [x] Evaluator: first match wins. The default decision is set in the policy. Returns the decision and the matched rule.
- [x] CLI (`typer`): `agentwatch policy validate <file>` and `agentwatch policy test <file> --action read --path ~/.ssh/id_rsa`.
- [x] Default policy that ships in the box: deny `~/.ssh/**`, `~/.aws/**`, `**/.env*`, `~/.config/gcloud/**`; allow `${PROJECT}/**`.
- [x] Unit tests (126 total): `pytest.mark.parametrize` over globs, path traversal, symlinks, rule order and both modes. Add `hypothesis` for path normalization.

Also done: `policy compile` and `policy default` commands; duplicate YAML keys rejected; hook-path import measured at ~10.5 ms on an M-series Mac.

Done when: `policy test` gives the right answer for the S2 rules (deny `~/.ssh`, allow the build folder).

## M2. Laptop agent with Claude Code (local only)

- [x] Adapter protocol (`typing.Protocol`): `parse(payload: dict) -> list[Event]` and `respond(decision) -> (stdout, exit_code)`.
- [x] Claude Code adapter: maps Read, Write, Edit, MultiEdit, Glob, Grep and Bash to actions. Bash records the command, and its paths are parsed with `shlex` on a best-effort basis.
- [x] Hook entry point `agentwatch-hook claude-code`: a separate console script with lazy imports and no Typer. It loads the compiled policy, decides and appends the event. It makes no network call.
- [x] Block message the agent sees: rule id, the rule's message and the event id, plus "do not retry; tell the user" (S3).
- [x] Local event store: append-only JSONL with size rotation under `/var/lib/agentwatch` (Linux) or `/Library/Application Support/AgentWatch` (macOS). Use `fcntl` locking for concurrent hooks.
- [x] `agentwatch log --since 2h [--decision deny]` for local lookups.
- [x] Fail behavior: a broken policy or cache in monitor mode allows and logs the error. In enforce mode it denies only paths on the built-in deny list. An uncaught exception in the hook follows the same rule.
- [x] Hook setup: write the hook into Claude Code's managed settings so developers cannot remove it.
- [x] Golden tests: recorded Claude Code hook payloads in `tests/fixtures/claude_code/`.
- [ ] Benchmark with `hyperfine`: hook p50 and p99 for a cold process on macOS and Linux. Record the numbers in `docs/performance.md`.

Also done: Grep and Glob on a parent folder hit deny rules for folders inside it (`Policy.evaluate_tree`); `agentwatch hook install | uninstall | status`; Bash commands are stored on the event. The adapter protocol ended up as `parse(payload, home) -> ToolCall | None` and `deny_output(reason) -> str`. Benchmark: macOS measured with a Python timing script (hyperfine was not installed), p99 33 to 43 ms; Linux still to measure.

Done when: on one laptop, Claude Code is blocked from reading `~/.ssh/id_rsa` in enforce mode, `agentwatch log` shows the event with the rule id, and hook p99 is under 50 ms.

## M3. Control server (S2, S3)

- [ ] `agentwatch server` (FastAPI) serves the API and the Jinja2/htmx UI. Database: SQLite, with schema managed by Alembic migrations.
- [ ] Tables: devices, enroll_tokens, policies (versioned rows), events, admins. Indexes on events by (user, ts), (device, ts) and (decision, ts).
- [ ] Admin login: local username with an argon2 password hash and session cookies, plus an admin bootstrap token printed on first start.
- [ ] Enrollment tokens: create, list, revoke.
- [ ] Device API: enroll, heartbeat (agent version, policy version, OS, last event time), policy pull (ETag), batched event upload. Each device has its own API key.
- [ ] Laptop daemon (`agentwatch daemon`): pulls policy every 30 s and compiles it to JSON, ships queued events, sends heartbeats, keeps working offline with the last policy.
- [ ] Policy editor UI: edit rules as a form and as YAML, validate on save, version every save with author and time, roll back with one click.
- [ ] Preview: "what would this draft have blocked in the last 7 days", run over stored events.
- [ ] Monitor/enforce switch for each policy, with a confirmation step.
- [ ] Event search UI: filter by user, device, agent, decision, rule, path and time window. Show local time and UTC.
- [ ] Event detail page reached by event id (the id from the block message).
- [ ] Retention setting (default 90 days) with a nightly purge.
- [ ] Integration tests with FastAPI `TestClient`: enroll, pull policy, hook decision, upload event, find it in search.

Done when: the security lead adds "deny read ~/.ssh/**" and "allow write ${PROJECT}/build/**" in the UI, laptops apply it within a minute, and a block at 15:02 can be found by user and time.

## M4. Install, enroll, doctor (S1)

- [ ] Release workflow on a tag: `uv build` makes the wheel and sdist, Sigstore signs them, and both go to GitHub Releases. PyPI is optional.
- [ ] `install.sh` (macOS and Linux):
  - Installs a pinned `uv` if missing, then a pinned Python.
  - Verifies the wheel's signature and installs it into `/opt/agentwatch/versions/<ver>`.
  - Points `current` at that version.
  - Sets up a launchd plist or systemd unit.
  - Running it twice is safe.
- [ ] `agentwatch enroll --server URL --token T --mode monitor` runs non-interactively, so it works from MDM, Ansible or SSH.
- [ ] `agentwatch doctor`: checks version, service running, hook installed in each agent, server reachable, policy age, clock skew and hook latency. Prints the fix for each failure.
- [ ] `agentwatch uninstall`, which removes everything.
- [ ] Server: `Dockerfile` (python:3.12-slim with uv), `docker-compose.yml` with a SQLite volume, and a systemd unit for running without Docker.
- [ ] README quickstart: server up in 5 minutes, one laptop enrolled in 2 commands, 20 laptops via a loop or MDM.
- [ ] Docs: `docs/deploy-macos.md`, `docs/deploy-linux.md`, `docs/troubleshooting.md`.
- [ ] Test the quickstart on a clean macOS VM and a clean Ubuntu VM, following only the README.

Done when: someone who has never seen the project installs the server and 2 laptops (1 macOS, 1 Linux) from the README alone.

## M5. Fleet view and updates (S4)

- [ ] Fleet page: every device with hostname, user, OS, agent version, policy version, last heartbeat, and status (ok, outdated, silent).
- [ ] Mark a device silent when it has sent no heartbeat for 15 minutes (catches uninstalls and stopped daemons).
- [ ] Target version setting on the server, for all devices or a named canary group.
- [ ] Self-update in the daemon:
  - Download the wheel from GitHub Releases and verify the signature.
  - Build a new venv under `versions/<new>` and run its self-test.
  - Flip the `current` symlink in one step and restart the service.
  - Run a health check, and flip back to the old version if it fails.
  - Keep the last 2 versions.
- [ ] Report update results to the server, and show them on the fleet page.
- [ ] CHANGELOG.md with semver tags.
- [ ] Test: update from vN to vN+1, then to a deliberately broken build that must roll back.

Done when: Priya sets target version v0.2.1 and watches all 20 devices move to it on the fleet page.

## M6. OS sandbox: close the shell gap

- [ ] `agentwatch run -- <agent command>` starts the agent inside a sandbox generated from the policy.
- [ ] macOS: generate a Seatbelt profile from the deny rules and launch through `sandbox-exec`. Read violations from `log stream` and turn them into events.
- [ ] Linux: apply a Landlock ruleset through `ctypes` syscalls (no compiled extension), with a check for kernel support. Without Landlock it falls back to hooks only and `doctor` warns.
- [ ] Mark events by source: `hook` or `sandbox`.
- [ ] Tests: `bash -c "cat ~/.ssh/id_rsa"` run by the agent is blocked and logged.

Done when: the shell bypass is blocked on both macOS and Linux.

## M7. Second agent and contributor path (S5)

- [ ] Cursor adapter, implementing the same adapter protocol.
- [ ] Adapter conformance suite: a parametrized pytest suite every adapter must pass (read allowed, read denied, write denied, block message shown).
- [ ] Adapter registration through `entry_points` (`agentwatch.adapters`), so new agents don't touch core code.
- [ ] `docs/adding-an-agent.md`: steps, fixtures and tests a new adapter needs.
- [ ] `good first issue` labels and a short maintainer guide (triage, review, release).
- [ ] Release only from signed tags on `main`, so fork PRs cannot reach the release pipeline.

Done when: a new contributor can add an adapter by following the doc, and CI tells them whether it conforms.

## Release checklist for v0.1.0 (M0 to M5)

- [ ] All five scenarios pass in a written walkthrough on real macOS and Linux machines.
- [ ] Measured hook latency is in the README.
- [ ] The README states the known limits: hooks alone miss shell commands until M6, and only Claude Code is supported until M7.
