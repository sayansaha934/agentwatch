## What changed

<!-- One or two sentences. -->

## Why

<!-- Link the issue, or explain the problem. -->

## Test plan

<!-- Which tests you added, and what you checked by hand on macOS and/or Linux. -->

## Checklist

- [ ] Tests added that fail without this change
- [ ] `uv run pytest`, `ruff check`, `ruff format --check` and `pyright` pass
- [ ] Hook path (`agentwatch`, `core`, `hook`) still imports only the standard library
- [ ] ADR added if this changes architecture, policy format or the event schema
