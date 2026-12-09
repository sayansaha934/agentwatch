"""Built-in fallback policy.

Standard library only: the hook imports this module.

When the hook cannot load the compiled policy while enforcing, it falls back to
this list so the most sensitive files stay protected (see docs/ARCHITECTURE.md,
"Failure behavior").
"""

from __future__ import annotations

from agentwatch.core.event import Action, Decision, Mode
from agentwatch.core.policy import Policy, Rule

BUILTIN_SECRET_PATTERNS: tuple[str, ...] = (
    "~/.ssh/**",
    "~/.aws/**",
    "~/.azure/**",
    "~/.config/gcloud/**",
    "~/.kube/**",
    "~/.gnupg/**",
    "~/.docker/config.json",
    "~/.netrc",
    "~/.git-credentials",
    "**/.env",
    "**/.env.*",
)

BUILTIN_POLICY = Policy(
    revision="builtin",
    mode=Mode.ENFORCE,
    default=Decision.ALLOW,
    rules=(
        Rule(
            id="builtin-protect-secrets",
            actions=frozenset(Action),
            paths=BUILTIN_SECRET_PATTERNS,
            decision=Decision.DENY,
            message="AgentWatch could not load its policy, so it is protecting credential files by default.",
        ),
    ),
)
