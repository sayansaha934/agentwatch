import os
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from agentwatch.core.paths import PathError, expand, find_project_root, resolve


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path.resolve() / "home" / "dev"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_rsa").write_text("secret")
    return home


@pytest.fixture
def project(home: Path) -> Path:
    project = home / "code" / "app"
    (project / ".git").mkdir(parents=True)
    (project / "src").mkdir()
    (project / "build").mkdir()
    return project


# expand: used for rule patterns


def test_expand_replaces_tilde_and_variables() -> None:
    kw = {"home": "/h/dev", "project": "/h/dev/app"}
    assert expand("~", **kw) == "/h/dev"
    assert expand("~/.ssh/**", **kw) == "/h/dev/.ssh/**"
    assert expand("${HOME}/.aws/**", **kw) == "/h/dev/.aws/**"
    assert expand("${PROJECT}/build/**", **kw) == "/h/dev/app/build/**"
    assert expand("/etc/hosts", **kw) == "/etc/hosts"


@pytest.mark.parametrize(
    ("pattern", "error"),
    [
        ("${SECRET_DIR}/**", "unknown variable"),
        ("$HOME/.ssh/**", "use \\$\\{HOME\\}"),
        ("~root/.ssh/**", "only ~ for the current user"),
    ],
)
def test_expand_rejects_patterns_that_would_silently_never_match(pattern: str, error: str) -> None:
    with pytest.raises(PathError, match=error):
        expand(pattern, home="/h/dev", project="/h/dev/app")


# find_project_root


def test_project_root_is_nearest_git_folder(project: Path) -> None:
    assert find_project_root(str(project / "src")) == str(project)


def test_project_root_accepts_git_file_used_by_worktrees(tmp_path: Path) -> None:
    worktree = tmp_path.resolve() / "wt"
    (worktree / "pkg").mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: /elsewhere/.git/worktrees/wt\n")
    assert find_project_root(str(worktree / "pkg")) == str(worktree)


def test_project_root_falls_back_to_cwd_without_git(home: Path) -> None:
    folder = home / "scratch"
    folder.mkdir()
    assert find_project_root(str(folder)) == str(folder)


# resolve: used for paths the agent touches


def test_resolve_makes_relative_paths_absolute(project: Path, home: Path) -> None:
    assert resolve("src/main.py", cwd=str(project), home=str(home)) == str(project / "src" / "main.py")


def test_resolve_expands_tilde(project: Path, home: Path) -> None:
    assert resolve("~/.ssh/id_rsa", cwd=str(project), home=str(home)) == str(home / ".ssh" / "id_rsa")


def test_resolve_collapses_dot_dot_escape_from_project(project: Path, home: Path) -> None:
    sneaky = "build/../../../.ssh/id_rsa"
    assert resolve(sneaky, cwd=str(project), home=str(home)) == str(home / ".ssh" / "id_rsa")


def test_resolve_follows_symlink_into_protected_folder(project: Path, home: Path) -> None:
    (project / "keys").symlink_to(home / ".ssh")
    assert resolve("keys/id_rsa", cwd=str(project), home=str(home)) == str(home / ".ssh" / "id_rsa")


def test_resolve_follows_symlinked_file(project: Path, home: Path) -> None:
    (project / "notes.txt").symlink_to(home / ".ssh" / "id_rsa")
    assert resolve("notes.txt", cwd=str(project), home=str(home)) == str(home / ".ssh" / "id_rsa")


def test_resolve_keeps_path_that_does_not_exist_yet(project: Path, home: Path) -> None:
    result = resolve("build/out/new.js", cwd=str(project), home=str(home))
    assert result == str(project / "build" / "out" / "new.js")


def test_resolve_new_file_under_symlinked_folder_lands_in_target(project: Path, home: Path) -> None:
    (project / "keys").symlink_to(home / ".ssh")
    assert resolve("keys/new_key", cwd=str(project), home=str(home)) == str(home / ".ssh" / "new_key")


segments = st.lists(st.sampled_from(["a", "b", "..", ".", "link", "build", "x.txt"]), max_size=8)


@settings(max_examples=300, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(parts=segments)
def test_resolve_output_is_absolute_canonical_and_stable(parts: list[str], project: Path, home: Path) -> None:
    link = project / "link"
    if not link.exists():
        link.symlink_to(home / ".ssh")
    raw = os.path.join(*parts) if parts else "."
    once = resolve(raw, cwd=str(project), home=str(home))
    assert os.path.isabs(once)
    assert "/../" not in once + "/"
    assert "/./" not in once + "/"
    assert resolve(once, cwd="/", home=str(home)) == once


def test_dotfiles_repo_at_home_is_not_treated_as_project(home: Path) -> None:
    (home / ".git").mkdir()
    folder = home / "scratch" / "notes"
    folder.mkdir(parents=True)
    assert find_project_root(str(folder), home=str(home)) == str(folder)


def test_home_is_project_when_agent_runs_in_home_itself(home: Path) -> None:
    (home / ".git").mkdir()
    assert find_project_root(str(home), home=str(home)) == str(home)


def test_repo_inside_home_still_found_when_home_has_git(home: Path, project: Path) -> None:
    (home / ".git").mkdir()
    assert find_project_root(str(project / "src"), home=str(home)) == str(project)
