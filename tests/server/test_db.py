from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine, insert, inspect, text

from agentwatch.server.db import AdminExistsError, create_admin, make_engine, migrate, verify_password
from agentwatch.server.models import Base, Event

TABLES = {"admins", "sessions", "devices", "policies", "events", "settings"}


def test_migration_creates_the_agreed_tables(engine: Engine) -> None:
    assert set(inspect(engine).get_table_names()) >= TABLES


def test_migration_matches_the_models(engine: Engine) -> None:
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_events_are_indexed_for_search_by_user_and_time(engine: Engine) -> None:
    indexes = {tuple(i["column_names"]) for i in inspect(engine).get_indexes("events")}
    assert ("user", "ts") in indexes
    assert ("ts",) in indexes


def test_downgrade_removes_everything_and_upgrade_restores_it(tmp_path: Path) -> None:
    engine = make_engine(str(tmp_path / "db.sqlite"))
    migrate(engine)
    migrate(engine, revision="base")
    assert not TABLES & set(inspect(engine).get_table_names())
    migrate(engine)
    assert set(inspect(engine).get_table_names()) >= TABLES


def test_migrate_twice_is_harmless(engine: Engine) -> None:
    migrate(engine)
    assert set(inspect(engine).get_table_names()) >= TABLES


def test_sqlite_runs_in_wal_mode_with_foreign_keys(engine: Engine) -> None:
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_admin_password_is_stored_hashed_and_verifies(engine: Engine) -> None:
    create_admin(engine, "priya", "correct horse battery")
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT password_hash FROM admins")).scalar_one()
    assert "correct horse" not in stored
    assert stored.startswith("$argon2id$")
    assert verify_password(engine, "priya", "correct horse battery")
    assert not verify_password(engine, "priya", "wrong password here")
    assert not verify_password(engine, "nobody", "correct horse battery")


def test_admin_names_are_unique(engine: Engine) -> None:
    create_admin(engine, "priya", "correct horse battery")
    with pytest.raises(AdminExistsError):
        create_admin(engine, "priya", "another long password")


def test_short_passwords_are_refused(engine: Engine) -> None:
    with pytest.raises(ValueError, match="at least 12"):
        create_admin(engine, "priya", "short")


def test_device_os_migration_preserves_devices_and_events(tmp_path: Path) -> None:
    engine = make_engine(str(tmp_path / "db.sqlite"))
    migrate(engine, revision="0001")
    now = datetime(2026, 12, 10, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO devices (id, key_hash, hostname, os_user, agent_version, enrolled_at) "
                "VALUES ('d1', 'k', 'priya-mbp', 'priya', '0.0.1', '2026-12-10 00:00:00')"
            )
        )
        conn.execute(
            insert(Event).values(
                id="evt_1",
                device_id="d1",
                ts=now,
                received_at=now,
                user="priya",
                agent="claude-code",
                agent_version="0.0.1",
                tool="Read",
                action="read",
                path="/tmp/key",
                cwd="/tmp",
                decision="deny",
                enforced=True,
                mode="enforce",
                policy_revision="1",
                message="Blocked",
                command="",
                session_id="s1",
            )
        )
    migrate(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT hostname, os FROM devices")).one() == ("priya-mbp", None)
        assert conn.execute(text("SELECT device_id FROM events WHERE id = 'evt_1'")).scalar_one() == "d1"

    config = Config()
    config.set_main_option("script_location", str(resources.files("agentwatch.server") / "migrations"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0001")
    assert "os" not in {c["name"] for c in inspect(engine).get_columns("devices")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT hostname FROM devices")).scalar_one() == "priya-mbp"
        assert conn.execute(text("SELECT device_id FROM events WHERE id = 'evt_1'")).scalar_one() == "d1"
