# 0005. Policy is YAML, first match wins

- Status: Accepted
- Date: 2026-12-10

## Context

A security lead edits rules without an engineer (scenario S2). They need to predict what a rule does.

## Decision

Policy is YAML, validated with pydantic. Rules are checked top to bottom and the first match decides. The policy sets the default decision and a mode: `monitor` (log only) or `enforce` (block). Paths are resolved, including symlinks and `..`, before matching.

## Consequences

- Order matters, so the UI shows rules in order and offers a preview against recent events.
- Exceptions such as "allow the build folder" go above the broader rule they override.
