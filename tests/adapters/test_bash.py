import pytest

from agentwatch.adapters.bash import accesses_from_command

HOME = "/home/dev"


def _accesses(command: str) -> list[tuple[str, str]]:
    return [(a.action.value, a.path) for a in accesses_from_command(command, home=HOME)]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("cat ~/secrets/token", [("read", "~/secrets/token")]),
        ("cat $HOME/secrets/token", [("read", "/home/dev/secrets/token")]),
        ("cat ${HOME}/secrets/token", [("read", "/home/dev/secrets/token")]),
        ("less ./notes.txt ../other.txt", [("read", "./notes.txt"), ("read", "../other.txt")]),
        ("grep -r token src/", [("read", "src/")]),
        ("head -n 5 .env", [("read", ".env")]),
        ("echo hi > out/log.txt", [("write", "out/log.txt")]),
        ("echo hi >> out/log.txt", [("write", "out/log.txt")]),
        ("sort < data/in.csv", [("read", "data/in.csv")]),
        ("rm -rf build/", [("delete", "build/")]),
        ("cp src/a.py /tmp/a.py", [("read", "src/a.py"), ("write", "/tmp/a.py")]),
        ("mv old/name.txt new/name.txt", [("delete", "old/name.txt"), ("write", "new/name.txt")]),
        ("touch new/file.txt", [("write", "new/file.txt")]),
        ("cat a/b.txt | tee c/d.txt", [("read", "a/b.txt"), ("write", "c/d.txt")]),
        ("cd src && cat ~/secrets/token", [("read", "src"), ("read", "~/secrets/token")]),
        ("tar czf /tmp/x.tgz --directory=~/secrets .", [("read", "/tmp/x.tgz"), ("read", "~/secrets")]),
        ("FOO=1 python scripts/run.py", [("read", "scripts/run.py")]),
    ],
)
def test_paths_and_actions_are_extracted(command: str, expected: list[tuple[str, str]]) -> None:
    assert _accesses(command) == expected


@pytest.mark.parametrize(
    "command",
    [
        "npm test",
        "git status",
        "echo hello world",
        "curl https://example.com/a/b",
        "ls -la",
        "python -m pytest -q",
    ],
)
def test_commands_without_paths_yield_nothing(command: str) -> None:
    assert _accesses(command) == []


def test_unbalanced_quotes_fall_back_to_whitespace_split() -> None:
    assert ("read", "~/secrets/token") in _accesses("cat ~/secrets/token 'unclosed")


def test_quoted_paths_with_spaces_stay_whole() -> None:
    assert _accesses('cat "my docs/plan.md"') == [("read", "my docs/plan.md")]


def test_every_path_is_returned_however_many() -> None:
    # A cap here would let a long list of harmless paths hide a protected one at the end.
    command = "cat " + " ".join(f"d/{i}.txt" for i in range(500)) + " ~/secrets/token"
    accesses = _accesses(command)
    assert len(accesses) == 501
    assert accesses[-1] == ("read", "~/secrets/token")
