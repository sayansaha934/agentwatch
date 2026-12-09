# 0003. The hook imports only the standard library

- Status: Accepted
- Date: 2026-12-10

## Context

Agents start the hook as a new process on every tool call. Importing pydantic, YAML or HTTP libraries adds tens of milliseconds each time, and developers notice.

## Decision

`agentwatch`, `agentwatch.core` and `agentwatch.hook` import only the standard library and each other. The daemon compiles the YAML policy into `policy.compiled.json`, which the hook reads with `json`. Budget: p99 under 50 ms, measured.

## Consequences

- `tests/test_hook_imports.py` fails the build if the rule is broken.
- Policy validation (pydantic) lives in the daemon, server and CLI, not in the hook.
