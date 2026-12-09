"""Glob patterns for policy rules.

Standard library only: the hook imports this module.

Syntax:
    *    any characters inside one folder name
    ?    one character, never `/`
    **   a whole path segment: zero or more folders. `/x/**` also matches `/x` itself.
    **/  at the start of a pattern: anywhere on disk

Everything else is literal.
"""

from __future__ import annotations

import functools
import os
import re
import sys

from agentwatch.core.paths import PathError, expand

DEFAULT_IGNORE_CASE = sys.platform == "darwin"  # macOS file systems are case-insensitive by default


def _has_wildcard(segment: str) -> bool:
    return "*" in segment or "?" in segment


def glob_to_regex(pattern: str, *, ignore_case: bool, display: str | None = None) -> re.Pattern[str]:
    """Compile an absolute glob pattern to a regex for `fullmatch`.

    `display` is the pattern as the user wrote it, quoted in error messages.
    """
    shown = display if display is not None else pattern
    out: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        if pattern.startswith("/**", i) and (i + 3 == n or pattern[i + 3] == "/"):
            out.append("(?:/.*)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            raise PathError(f"{shown!r}: '**' must be a whole path segment, as in /a/**/b or /a/**")
        char = pattern[i]
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(char))
        i += 1
    return re.compile("".join(out), re.IGNORECASE if ignore_case else 0)


def canonical_pattern(expanded: str) -> str:
    """Resolve symlinks in the fixed part of an expanded pattern.

    `/tmp/**` becomes `/private/tmp/**` on macOS, so it matches the resolved
    paths agents touch. The part from the first wildcard on is kept as written.
    """
    if expanded.startswith("**/"):
        return "/" + expanded
    if not os.path.isabs(expanded):
        raise PathError(f"{expanded!r}: a pattern must start with /, ~, ${{HOME}}, ${{PROJECT}} or **/")
    segments = expanded.split("/")
    first_wild = next((i for i, s in enumerate(segments) if _has_wildcard(s)), len(segments))
    fixed = "/".join(segments[:first_wild]) or "/"
    real = os.path.realpath(fixed)
    rest = segments[first_wild:]
    if not rest:
        return real
    return real.rstrip("/") + "/" + "/".join(rest)


@functools.lru_cache(maxsize=1024)
def compile_pattern(pattern: str, *, home: str, project: str, ignore_case: bool) -> re.Pattern[str]:
    """Expand, canonicalize and compile a rule pattern for one home and project."""
    return glob_to_regex(
        canonical_pattern(expand(pattern, home=home, project=project)),
        ignore_case=ignore_case,
        display=pattern,
    )


def check_pattern(pattern: str) -> None:
    """Raise PathError if `pattern` can never be compiled. Does not touch the disk."""
    expanded = expand(pattern, home="/home", project="/project")
    if not expanded.startswith("**/") and not os.path.isabs(expanded):
        raise PathError(f"{pattern!r}: a pattern must start with /, ~, ${{HOME}}, ${{PROJECT}} or **/")
    absolute = "/" + expanded if expanded.startswith("**/") else expanded
    glob_to_regex(absolute, ignore_case=False, display=pattern)
