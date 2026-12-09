# 0002. Laptops run a pinned Python in versioned venvs

- Status: Accepted
- Date: 2026-12-10

## Context

Developer laptops have different Python versions, or none. Developers must not be able to change the agent's code. Updates must be atomic and reversible (scenario S4).

## Decision

`install.sh` uses `uv` to install a pinned Python and the AgentWatch wheel into a root-owned venv at `/opt/agentwatch/versions/<version>`. A symlink `/opt/agentwatch/current` points at the active version. An update builds a new venv, runs its self-test, then switches the symlink. Rollback switches it back.

## Consequences

- Nothing depends on the laptop's own Python.
- About 60 MB on disk per installed version. Keep the last 2.
