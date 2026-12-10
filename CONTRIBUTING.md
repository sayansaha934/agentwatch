# Contributing to AgentWatch

Thanks for helping. This guide covers setup, the rules every change follows, and how review works.

## Setup

1. Install [uv](https://docs.astral.sh/uv/).
2. Clone the repository and run:

   ```bash
   uv sync --all-extras
   uv run pre-commit install
   ```

3. Check that everything passes:

   ```bash
   uv run pytest
   uv run ruff check
   uv run ruff format --check
   uv run pyright
   ```

## Rules for every change

- **Tests come with the code.** Each change to `src/` needs a test that fails without the change and passes with it.
- **Keep the hook fast.** `agentwatch`, `agentwatch.core` and `agentwatch.hook` import only the standard library. `tests/test_hook_imports.py` enforces this. See [ADR 0003](docs/adr/0003-hook-stdlib-only.md).
- **Record decisions.** A change to architecture, policy format or the event schema needs an ADR in `docs/adr/` (copy `0000-template.md`).
- **One topic per pull request.** Keep refactors separate from features.
- **No secrets** in code, tests or fixtures.

## Adding support for a new agent

Follow [docs/adding-an-agent.md](docs/adding-an-agent.md). It covers the adapter interface, fixtures, tests, hook installation and CI. Open an issue first so we can agree on the approach.

## Pull requests

1. Fork, create a branch, and open a pull request against `main`.
2. Fill in the template, including the **Test plan** section.
3. CI runs lint, types and tests on macOS and Linux. Fork pull requests run without secrets.
4. A maintainer from [CODEOWNERS](.github/CODEOWNERS) reviews and merges.

## Reporting security issues

Don't open a public issue. See [SECURITY.md](SECURITY.md).

## Code of conduct

See [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
