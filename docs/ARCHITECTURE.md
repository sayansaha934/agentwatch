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

`tests/test_hook_imports.py` enforces the import rule for `agentwatch`, `core`, `adapters` and `hook`.

## Hot path

On every tool call the agent starts `agentwatch-hook`. It must:

1. Import only the standard library.
2. Read `policy.compiled.json` (written by the daemon) and nothing else from the network or YAML.
3. Decide, append one line to the local event log, and exit.

Budget: p99 under 50 ms on a cold process. Measurements are in [performance.md](performance.md).

## Failure behavior

- Server down: laptops keep the last policy and queue events.
- Policy cache missing or corrupt: the built-in deny list decides instead. If the broken file still says `mode: monitor`, those denies are logged but not enforced. Otherwise (file missing, unreadable, or mode unknown) they are enforced, because the hook can't tell which mode was meant. The error goes to the hook's standard error.
- Event log not writable: the decision still stands, and the error goes to standard error.
- Hook input unreadable, or an unexpected error in the hook: the call goes through, because the hook can't tell which paths it touches.
- Laptop silent for 15 minutes: the fleet page marks it `silent`.

## Searches

Grep and Glob read every file under a folder. The hook checks the folder itself and every deny rule whose fixed folder sits inside it, so a Grep on `~` is denied when `~/.ssh/**` is denied. An earlier allow rule still wins, as with any first-match decision. Patterns that start with `**/` (anywhere on disk, such as `**/.env`) are not checked for searches, because they would deny every search. The M6 sandbox covers the files a search actually opens.

## Decisions

Recorded in [docs/adr](adr/).
