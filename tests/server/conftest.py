# Starlette's TestClient is typed against httpx2, which isn't installed (we use httpx),
# so pyright can't see its response types here.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from agentwatch.server.app import create_app
from agentwatch.server.db import create_admin, make_engine, migrate

ORIGIN = "http://testserver"
PASSWORD = "correct horse battery"


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = make_engine(str(tmp_path / "agentwatch.db"))
    migrate(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    app = create_app(engine, allow_http=True)
    with TestClient(app, headers={"Origin": ORIGIN}, follow_redirects=False) as client:
        yield client


@pytest.fixture
def admin(engine: Engine) -> str:
    create_admin(engine, "priya", PASSWORD)
    return "priya"


@pytest.fixture
def logged_in(client: TestClient, admin: str) -> TestClient:
    response = client.post("/login", data={"username": admin, "password": PASSWORD})
    assert response.status_code == 303, response.text
    return client
