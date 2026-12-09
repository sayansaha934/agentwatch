"""Turn rule patterns and agent paths into canonical absolute paths.

Standard library only: the hook imports this module.

Rules and paths are compared only after both sides are canonical, so
`build/../../.ssh/id_rsa` and a symlink into `~/.ssh` hit the `~/.ssh` rule.
"""

from __future__ import annotations

import os
import re

_VARIABLE = re.compile(r"\$\{([^}]*)\}")
KNOWN_VARIABLES = ("HOME", "PROJECT")


class PathError(ValueError):
    """A pattern or path cannot be interpreted safely."""


def _expand_tilde(text: str, home: str) -> str:
    if text == "~" or text.startswith("~/"):
        return home + text[1:]
    if text.startswith("~"):
        raise PathError(f"{text!r}: only ~ for the current user is supported")
    return text


def expand(pattern: str, *, home: str, project: str) -> str:
    """Replace `~`, `${HOME}` and `${PROJECT}` in a rule pattern.

    Raises PathError for anything that would leave a literal `$` or `~user` in the
    pattern, because such a rule would silently never match.
    """
    text = _expand_tilde(pattern, home)
    values = {"HOME": home, "PROJECT": project}

    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise PathError(
                f"{pattern!r}: unknown variable ${{{name}}}; known: "
                + ", ".join(f"${{{v}}}" for v in KNOWN_VARIABLES)
            )
        return values[name]

    text = _VARIABLE.sub(substitute, text)
    if "$" in text:
        bare = re.search(r"\$(\w+)", text)
        hint = f"; use ${{{bare.group(1)}}}" if bare else ""
        raise PathError(f"{pattern!r}: unsupported '$'{hint}")
    return text


def find_project_root(cwd: str, home: str | None = None) -> str:
    """Return the nearest folder at or above `cwd` that holds `.git`, else `cwd` itself.

    The home folder only counts as a project when the agent runs in it directly.
    Many developers keep dotfiles in a git repo at `~`; without this, every
    folder under home would make `${PROJECT}` the whole home folder, credentials included.
    """
    start = os.path.realpath(cwd)
    real_home = os.path.realpath(home) if home else None
    current = start
    while True:
        if current == real_home and current != start:
            return start
        if os.path.lexists(os.path.join(current, ".git")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return start
        current = parent


def resolve(path: str, *, cwd: str, home: str) -> str:
    """Return the canonical absolute form of a path an agent wants to touch.

    Expands `~`, joins relative paths to `cwd`, follows symlinks and removes `.`
    and `..`. Parts that do not exist yet (a file about to be written) are kept.
    """
    full = _expand_tilde(path, home)
    if not os.path.isabs(full):
        full = os.path.join(cwd, full)
    return os.path.realpath(full)
