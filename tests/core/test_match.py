from pathlib import Path

import pytest

from agentwatch.core.match import canonical_pattern, check_pattern, compile_pattern, glob_to_regex
from agentwatch.core.paths import PathError


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        # `**` at the end covers the folder itself and everything under it
        ("/h/.ssh/**", "/h/.ssh", True),
        ("/h/.ssh/**", "/h/.ssh/id_rsa", True),
        ("/h/.ssh/**", "/h/.ssh/keys/deep/id", True),
        ("/h/.ssh/**", "/h/.sshx/id_rsa", False),
        ("/h/.ssh/**", "/h/other/.ssh/id_rsa", False),
        # `*` stays inside one folder
        ("/p/*.py", "/p/main.py", True),
        ("/p/*.py", "/p/sub/main.py", False),
        # `?` is one character, never a slash
        ("/p/?.txt", "/p/a.txt", True),
        ("/p/?.txt", "/p/ab.txt", False),
        # `**/` in the middle matches zero or more folders
        ("/p/**/secrets.json", "/p/secrets.json", True),
        ("/p/**/secrets.json", "/p/a/b/secrets.json", True),
        ("/p/**/secrets.json", "/p/a/b/secrets.json.bak", False),
        # leading `/**/` matches anywhere
        ("/**/.env", "/h/code/app/.env", True),
        ("/**/.env", "/.env", True),
        ("/**/.env.*", "/h/app/.env.local", True),
        ("/**/.env", "/h/app/.envrc", False),
        # no wildcard means exact
        ("/h/.netrc", "/h/.netrc", True),
        ("/h/.netrc", "/h/.netrc/x", False),
        # regex characters in names are literal
        ("/p/a+b(1).txt", "/p/a+b(1).txt", True),
        ("/p/a.b", "/p/axb", False),
        # whole file system
        ("/**", "/", True),
        ("/**", "/etc/passwd", True),
    ],
)
def test_glob_matching(pattern: str, path: str, expected: bool) -> None:
    assert bool(glob_to_regex(pattern, ignore_case=False).fullmatch(path)) is expected


@pytest.mark.parametrize("pattern", ["/p/**.py", "/p/a**/x", "/p/***/x"])
def test_double_star_must_be_a_whole_segment(pattern: str) -> None:
    with pytest.raises(PathError, match="whole path segment"):
        glob_to_regex(pattern, ignore_case=False)


def test_ignore_case_matches_other_casing() -> None:
    assert glob_to_regex("/h/.ssh/**", ignore_case=True).fullmatch("/h/.SSH/ID_RSA")
    assert not glob_to_regex("/h/.ssh/**", ignore_case=False).fullmatch("/h/.SSH/ID_RSA")


def test_canonical_pattern_resolves_symlinked_prefix(tmp_path: Path) -> None:
    real = tmp_path.resolve() / "real"
    real.mkdir()
    alias = tmp_path.resolve() / "alias"
    alias.symlink_to(real)
    assert canonical_pattern(f"{alias}/cache/**") == f"{real}/cache/**"


def test_canonical_pattern_leaves_wildcard_part_alone(tmp_path: Path) -> None:
    base = tmp_path.resolve()
    assert canonical_pattern(f"{base}/*/x/**") == f"{base}/*/x/**"


def test_canonical_pattern_turns_leading_double_star_into_anywhere() -> None:
    assert canonical_pattern("**/.env") == "/**/.env"


def test_canonical_pattern_rejects_relative_patterns() -> None:
    with pytest.raises(PathError, match="must start with"):
        canonical_pattern("build/**")


def test_compile_pattern_expands_variables_and_symlinks(tmp_path: Path) -> None:
    home = tmp_path.resolve() / "home"
    (home / "real-ssh").mkdir(parents=True)
    (home / ".ssh").symlink_to(home / "real-ssh")
    regex = compile_pattern("~/.ssh/**", home=str(home), project="/unused", ignore_case=False)
    assert regex.fullmatch(f"{home}/real-ssh/id_rsa")


def test_check_pattern_errors_quote_the_pattern_as_written() -> None:
    with pytest.raises(PathError) as info:
        check_pattern("~/secrets**")
    assert "'~/secrets**'" in str(info.value)
    assert "/home/" not in str(info.value)
