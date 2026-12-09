"""Database setup, migrations and admin accounts."""

from __future__ import annotations

import hashlib
from importlib import resources
from typing import Any

from alembic import command
from alembic.config import Config
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session as DbSession

from agentwatch.server.models import Admin

MIN_PASSWORD_LENGTH = 12
_hasher = PasswordHasher()  # argon2id with the library's recommended parameters


class AdminExistsError(ValueError):
    pass


def make_engine(path: str) -> Engine:
    """SQLite engine with WAL, foreign keys and a busy timeout on every connection."""
    engine = create_engine(f"sqlite:///{path}", connect_args={"timeout": 5})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn: Any, _record: Any) -> None:  # pyright: ignore[reportUnusedFunction]
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def migrate(engine: Engine, revision: str = "head") -> None:
    """Upgrade to `revision` (default: latest). Pass "base" to remove every table."""
    script_location = str(resources.files("agentwatch.server") / "migrations")
    config = Config()
    config.set_main_option("script_location", script_location)
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        if revision == "base":
            command.downgrade(config, "base")
        else:
            command.upgrade(config, revision)


def hash_token(token: str) -> str:
    """SHA-256 hex of a random token. Tokens are 32 random bytes, so a slow hash adds nothing."""
    return hashlib.sha256(token.encode()).hexdigest()


def create_admin(engine: Engine, username: str, password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    with DbSession(engine) as db:
        if db.scalar(select(Admin).where(Admin.username == username)) is not None:
            raise AdminExistsError(f"admin {username!r} already exists")
        db.add(Admin(username=username, password_hash=_hasher.hash(password)))
        db.commit()


def verify_password(engine: Engine, username: str, password: str) -> bool:
    with DbSession(engine) as db:
        admin = db.scalar(select(Admin).where(Admin.username == username))
    return check_admin_password(admin, password)


def check_admin_password(admin: Admin | None, password: str) -> bool:
    if admin is None:
        _hasher.hash(password)  # same work as a real check, so timing doesn't reveal usernames
        return False
    try:
        return _hasher.verify(admin.password_hash, password)
    except VerificationError:
        return False
