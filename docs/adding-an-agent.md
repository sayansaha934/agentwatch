# Adding an agent

How to make AgentWatch check a second coding agent alongside Claude Code. Read [ADR 0006](adr/0006-first-agents.md) and [ADR 0003](adr/0003-hook-stdlib-only.md) first.

An agent needs four things from AgentWatch, and you add each one:

1. **An adapter** that turns the agent's hook input into the paths a tool call touches, and turns a block back into the agent's response format.
2. **A registry entry**, so `agentwatch-hook <agent>` finds the adapter.
3. **Fixtures and tests** recorded from the real agent.
4. **Hook installation**, so `install.sh`, `uninstall` and `doctor` cover the new agent.

The policy engine, the event log, the daemon and the server don't change. They never know which agent made a call.

## Before you start

Open an issue with the answers to these questions. If any answer is no, AgentWatch can't enforce anything for that agent, so agree the approach first.

- Does the agent run a program **before** each tool call, and pass it the call as JSON on standard input?
- Can that program **block** the call, and how: an exit code, or JSON on standard output?
- Is there a config file an **admin** controls that the developer can't override, like Claude Code's managed settings? Where is it on macOS and on Linux?
- Which tools read, write or delete files, and which run shell commands? Which input field holds the path?

## 1. Write the adapter

Create `src/agentwatch/adapters/<agent>.py`, with `<agent>` in snake case, such as `cursor.py`. It implements the `Adapter` protocol in [`adapters/base.py`](../src/agentwatch/adapters/base.py):

```python
class Adapter(Protocol):
    name: str  # the name on the command line and in every event, e.g. "cursor"

    def parse(self, payload: dict[str, Any], *, home: str) -> ToolCall | None:
        """Return the paths this tool call touches, or None if AgentWatch does not check it."""

    def deny_output(self, reason: str) -> str:
        """Text to print on standard output to block the call, with `reason` shown to the agent."""
```

`parse` returns a `ToolCall` (agent, tool, session id, cwd, the accesses, and the command for shell calls). Each `Access` is an action (`read`, `write`, `delete` or `exec`) on one path, with `recursive=True` for searches that read everything under a folder.

Rules:

- **Standard library only.** The hook starts as a new process on every tool call. `tests/test_hook_imports.py` fails the build if an adapter imports anything else.
- **Return `None` for calls you don't check.** That includes other hook events and tools that touch no files. The hook then prints nothing and the agent goes on.
- **Never raise on odd input.** A missing field means no path. The hook catches exceptions and lets the call through, but an adapter that crashes checks nothing.
- **Reuse the shell parser.** For shell tools, call `accesses_from_command(command, home=home)` from `adapters/bash.py`, keep `command[:MAX_COMMAND_CHARS]`, and fall back to `[Access(Action.EXEC, cwd)]` when it finds no paths. Copy that part of `ClaudeCodeAdapter.parse`.
- **Leave paths as the agent gives them.** The policy engine expands `~`, resolves relative paths against `cwd`, and follows symlinks.
- **To allow a call, print nothing.** Only `deny_output` writes to standard output, so the agent's own permission prompts still apply to allowed calls.

[`adapters/claude_code.py`](../src/agentwatch/adapters/claude_code.py) is the model to follow. It maps tool names to the input field, action and recursion in one table.

## 2. Register it

Add one line to `ADAPTERS` in [`hook/main.py`](../src/agentwatch/hook/main.py):

```python
ADAPTERS: dict[str, tuple[str, str]] = {
    "claude-code": ("agentwatch.adapters.claude_code", "ClaudeCodeAdapter"),
    "cursor": ("agentwatch.adapters.cursor", "CursorAdapter"),
}
```

The hook imports only the adapter it is called with. ADR 0006 plans registration through `entry_points`, but v0.1.0 uses this table.

## 3. Record fixtures

Put one JSON file per case in `tests/fixtures/<agent>/`, captured from the real agent's hook input. To capture one, point the agent's hook at `cat > /tmp/payload.json` for a moment.

- Cover each tool that touches files, a shell call with paths and one without, a tool you don't check, and a hook event other than the before-tool one.
- Rewrite real paths to `/home/dev/...`, as the Claude Code fixtures do, and remove anything personal. No secrets in fixtures.
- Keep the agent's real field names and nesting. The point of a fixture is to catch the day the agent changes its format.

## 4. Write the tests

All of these run in CI on macOS and Ubuntu with no extra setup.

- **`tests/adapters/test_<agent>.py`:** follow `tests/adapters/test_claude_code.py`. Parse each fixture and assert the exact accesses. Assert that unchecked tools and other events return `None`, that the shell command is kept and truncated, and that `deny_output` is exactly what the agent expects in order to block.
- **`tests/test_hook_imports.py`:** add your module to the import line in `test_hot_path_runtime_loads_no_third_party_modules`, so the runtime check covers it too.
- **An end-to-end test:** copy `test_policy_reaches_the_laptop_and_the_block_reaches_the_server` in `tests/test_end_to_end.py` with your agent name and a fixture. It proves that a denied path is blocked, logged and uploaded.

Write each test before the code it checks, and watch it fail.

## 5. Install the hook

Today only Claude Code's hook can be installed: [`hooksetup.py`](../src/agentwatch/hooksetup.py) knows its managed settings file, and `agentwatch hook install` adds the hook there. For a new agent:

- Add the code that reads and writes the agent's admin config, next to `hooksetup.py`. Keep the same behavior: add or replace only the AgentWatch entry, leave the rest of the file alone, and write it atomically.
- Add `--agent <name>` to `agentwatch hook install`, `uninstall` and `status`, with `claude-code` as the default so existing commands keep working.
- In `install.sh`, install and uninstall the new hook next to the Claude Code one. Skip it when the agent isn't on the laptop.
- In `agentwatch doctor`, add a "Hook installed" check for the agent.
- In `tests/install/ubuntu.sh`, check the hook after install and its removal after uninstall, if the agent runs on Linux.

## 6. Open the pull request

- Write an ADR (copy `docs/adr/0000-template.md`) recording what the agent's hook can and can't see, and where its admin config lives.
- Add the agent to **Supported agent** in the README.
- One agent per pull request. Fill in the template's **Test plan**, and say which agent version you recorded the fixtures from.

CI runs lint, types and tests on macOS and Ubuntu, Python 3.12 and 3.13, plus the Ubuntu install test. Pull requests from forks run the same jobs, without secrets.
