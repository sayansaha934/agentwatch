"""Best-effort extraction of file paths from a shell command.

Standard library only: the hook imports this module.

This catches the common cases (`cat ~/x`, `> file`, `rm -rf dir`). It cannot see
paths built at run time (`cat $(find ...)`, scripts that open files). The OS
sandbox in milestone M6 closes that gap.
"""

from __future__ import annotations

import shlex

from agentwatch.adapters.base import Access
from agentwatch.core.event import Action

_SEPARATORS = {";", "|", "||", "&&", "&", "(", ")", ";;", "|&"}
_WRITE_REDIRECTS = {">", ">>", ">|", "&>", "&>>"}
_READ_REDIRECTS = {"<"}
_DELETE_COMMANDS = {"rm", "rmdir", "unlink", "shred"}
_WRITE_COMMANDS = {"touch", "mkdir", "tee", "truncate"}
_ALWAYS_PATH_COMMANDS = {"cd", "pushd"}


def _tokens(command: str) -> list[str]:
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError:  # unbalanced quotes
        return command.split()


def _expand_home(token: str, home: str) -> str:
    for prefix in ("${HOME}", "$HOME"):
        if token == prefix or token.startswith(prefix + "/"):
            return home + token[len(prefix) :]
    return token


def _looks_like_path(token: str) -> bool:
    if not token or "://" in token:
        return False
    if token.startswith(("/", "~", "./", "../", "$HOME", "${HOME}")):
        return True
    if "/" in token:
        return True
    return token.startswith(".") and token not in (".", "..")  # dotfiles such as .env


def _is_assignment(token: str) -> bool:
    name, sep, _ = token.partition("=")
    return bool(sep) and name.isidentifier()


def _segment_accesses(words: list[str], home: str) -> list[Access]:
    # Skip leading VAR=value assignments.
    while words and _is_assignment(words[0]):
        words = words[1:]
    if not words:
        return []
    program = words[0].rsplit("/", 1)[-1]
    args: list[str] = []
    for word in words[1:]:
        if word.startswith("-"):
            _, eq, value = word.partition("=")
            if eq and _looks_like_path(value):
                args.append(value)
            continue
        if _looks_like_path(word) or program in _ALWAYS_PATH_COMMANDS:
            args.append(word)
    args = [_expand_home(a, home) for a in args]

    if program in _DELETE_COMMANDS:
        return [Access(Action.DELETE, a) for a in args]
    if program in _WRITE_COMMANDS:
        return [Access(Action.WRITE, a) for a in args]
    if program == "cp" and len(args) >= 2:
        return [*(Access(Action.READ, a) for a in args[:-1]), Access(Action.WRITE, args[-1])]
    if program == "mv" and len(args) >= 2:
        return [*(Access(Action.DELETE, a) for a in args[:-1]), Access(Action.WRITE, args[-1])]
    return [Access(Action.READ, a) for a in args]


def accesses_from_command(command: str, *, home: str) -> list[Access]:
    """Return the paths a shell command appears to touch, in order.

    Not capped: every path must be decided, or padding a command with harmless
    paths would push a protected one past the limit. The hook caps what it logs.
    """
    accesses: list[Access] = []
    words: list[str] = []
    redirects: list[Access] = []
    tokens = _tokens(command)
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token in _SEPARATORS:
            accesses.extend(_segment_accesses(words, home))
            accesses.extend(redirects)
            words, redirects = [], []
        elif token in _WRITE_REDIRECTS or token in _READ_REDIRECTS:
            if i + 1 < len(tokens):
                action = Action.WRITE if token in _WRITE_REDIRECTS else Action.READ
                target = tokens[i + 1]
                if not target.startswith("&"):  # 2>&1 style descriptor copies
                    redirects.append(Access(action, _expand_home(target, home)))
                i += 1
        else:
            words.append(token)
        i += 1
    accesses.extend(_segment_accesses(words, home))
    accesses.extend(redirects)
    return accesses
