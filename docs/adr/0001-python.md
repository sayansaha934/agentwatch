# 0001. Python 3.12+ with uv

- Status: Accepted
- Date: 2026-12-10

## Context

The maintainers know Python well. The project needs a laptop agent, a web server and a CLI, and contributors should be able to read all of it.

## Decision

Python 3.12 or later. `uv` for environments, locking and builds. `ruff` for lint and format, `pyright` (strict) for types, `pytest` for tests.

## Consequences

- One language for laptop and server.
- Python starts slower than a compiled binary, so the hook needs special care (ADR 0003).
- Laptops need a Python runtime, which the installer provides (ADR 0002).
