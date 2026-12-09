# Architecture

AgentWatch has three runtime parts. All of them ship in one Python package.

```
 Laptop (macOS / Linux)                          Control server (self-hosted)
 ┌──────────────────────────────────────┐        ┌────────────────────────────┐
 │ Coding agent (Claude Code, Cursor)   │        │ agentwatch server          │
 │   │ hook: JSON payload on stdin      │        │  FastAPI API + htmx UI     │
 │   ▼                                  │        │  SQLite (Alembic)          │
 │ agentwatch-hook  ── allow / deny     │        │                            │
 │   reads  policy.compiled.json        │ policy │  rules, versions, preview  │
 │   writes events.jsonl                │ ◄───── │  event search              │
 │                                      │ events │  fleet + target version    │
 │ agentwatch daemon (launchd/systemd)  │ ─────► │                            │
 │   sync policy, ship events, update   │ beat   │                            │
 └──────────────────────────────────────┘        └────────────────────────────┘
```

## Packages

| Package | Role | May import |
|---|---|---|
| `agentwatch.core` | Event schema, policy compiler output format, evaluator | Standard library only |
| `agentwatch.hook` | Hook entry point, one process per tool call | Standard library, `core` |
| `agentwatch.policyfile` | Validate the YAML policy people edit and compile it to JSON for the hook | pydantic, PyYAML, `core` |
| `agentwatch.adapters` | Map each agent's hook payload to events, and decisions back to the agent's format | `core` |
| `agentwatch.daemon` | Policy sync, event shipping, heartbeats | Anything in the base install |
| `agentwatch.update` | Download, verify, switch version, roll back | Anything in the base install |
| `agentwatch.sandbox` | Seatbelt and Landlock enforcement | Anything in the base install |
| `agentwatch.server` | API and web UI | `server` extra |
| `agentwatch.cli` | `agentwatch` admin command | Anything |

`tests/test_hook_imports.py` enforces the import rule for `agentwatch`, `core` and `hook`.

## Hot path

On every tool call the agent starts `agentwatch-hook`. It must:

1. Import only the standard library.
2. Read `policy.compiled.json` (written by the daemon) and nothing else from the network or YAML.
3. Decide, append one line to the local event log, and exit.

Budget: p99 under 50 ms on a cold process, measured with `hyperfine` and recorded in `docs/performance.md` (M2).

## Failure behavior

- Server down: laptops keep the last policy and queue events.
- Policy cache missing or corrupt: in `monitor` mode, allow and log the error. In `enforce` mode, deny only the built-in deny list.
- Laptop silent for 15 minutes: the fleet page marks it `silent`.

## Decisions

Recorded in [docs/adr](adr/).
