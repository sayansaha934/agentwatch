# Security policy

AgentWatch runs as root on developer laptops, so we treat security reports as the highest priority.

## Reporting a vulnerability

Report it privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Don't open a public issue or pull request.

Include:

- The version or commit you tested.
- Steps to reproduce.
- What an attacker gains (for example, reading a path the policy denies, or skipping the hook).

We will acknowledge the report within 3 working days and agree a disclosure date with you.

## Supported versions

Before 1.0, only the latest release gets security fixes.

## In scope

- Getting past a deny rule (path tricks, symlinks, races, shell commands once the sandbox ships).
- Stopping or removing AgentWatch without admin rights.
- Tampering with policy, events or updates between laptop and server.
- Server authentication, authorization and web vulnerabilities.

## Known limits (not vulnerabilities)

- Before milestone M6, hooks see only the agent's own tools. Shell commands that touch denied paths are not blocked.
- A user with root on their laptop can remove AgentWatch. The fleet page shows such laptops as `silent`.
