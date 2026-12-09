# 0006. Claude Code first, Cursor second, through adapters

- Status: Accepted
- Date: 2026-12-10

## Context

Each agent has its own hook payload and response format. More agents will follow (scenario S5).

## Decision

Each agent gets an adapter that turns its hook payload into AgentWatch events and turns a decision back into the agent's response format. The policy engine never knows which agent it is dealing with. Claude Code ships first, because its managed settings let an admin install hooks that developers cannot remove. Cursor follows. Adapters register through `entry_points`.

## Consequences

- Hooks see only the agent's own tools. Shell commands need the OS sandbox (M6).
- Every adapter must pass a shared conformance suite (M7).
