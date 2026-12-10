from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import inspect
from typer.testing import CliRunner

from agentwatch.cli import app
from agentwatch.server.db import make_engine, verify_password

runner = CliRunner()


def test_admin_create_prompts_twice_and_stores_the_admin(tmp_path: Path) -> None:
    db = tmp_path / "aw.db"
    password = "correct horse battery"
    result = runner.invoke(
        app, ["server", "admin", "create", "priya", "--db", str(db)], input=f"{password}\n{password}\n"
    )
    assert result.exit_code == 0, result.output
    assert "Created admin priya" in result.output
    assert verify_password(make_engine(str(db)), "priya", password)


def test_admin_create_refuses_a_short_password(tmp_path: Path) -> None:
    result = runner.invoke(
        app, ["server", "admin", "create", "priya", "--db", str(tmp_path / "aw.db")], input="short\nshort\n"
    )
    assert result.exit_code == 1
    assert "at least 12" in result.output


def test_admin_create_refuses_a_duplicate(tmp_path: Path) -> None:
    args = ["server", "admin", "create", "priya", "--db", str(tmp_path / "aw.db")]
    password = "correct horse battery\ncorrect horse battery\n"
    runner.invoke(app, args, input=password)
    result = runner.invoke(app, args, input=password)
    assert result.exit_code == 1
    assert "already exists" in result.output


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {}

    def fake_run(app: object, **kwargs: Any) -> None:
        calls["app"] = app
        calls.update(kwargs)

    monkeypatch.setattr("uvicorn.run", fake_run)
    return calls


def test_run_migrates_the_database_and_serves(tmp_path: Path, served: dict[str, Any]) -> None:
    db = tmp_path / "aw.db"
    result = runner.invoke(app, ["server", "run", "--db", str(db), "--port", "9000"])
    assert result.exit_code == 0, result.output
    assert "admins" in inspect(make_engine(str(db))).get_table_names()
    assert (served["host"], served["port"]) == ("127.0.0.1", 9000)
    assert "WARNING" not in result.output


def test_run_with_plain_http_warns(tmp_path: Path, served: dict[str, Any]) -> None:
    result = runner.invoke(app, ["server", "run", "--db", str(tmp_path / "aw.db"), "--allow-http"])
    assert result.exit_code == 0, result.output
    assert "WARNING" in result.output
    assert "unencrypted" in result.output


def test_enroll_secret_is_shown_once_and_can_be_rotated(tmp_path: Path) -> None:
    args = ["server", "enroll-secret", "--db", str(tmp_path / "aw.db")]
    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    secret = first.stdout.strip()
    assert len(secret) >= 40

    again = runner.invoke(app, args)
    assert again.exit_code == 1
    assert secret not in again.output
    assert "--rotate" in again.output

    rotated = runner.invoke(app, [*args, "--rotate"])
    assert rotated.exit_code == 0
    assert rotated.stdout.strip() not in ("", secret)


def test_enroll_secret_says_how_laptops_use_it(tmp_path: Path) -> None:
    result = runner.invoke(app, ["server", "enroll-secret", "--db", str(tmp_path / "aw.db")])
    assert result.exit_code == 0
    assert "AGENTWATCH_ENROLL_SECRET" in result.stderr
    assert "install.sh" in result.stderr
    assert "--secret" not in result.stderr  # laptops don't pass it as a flag
