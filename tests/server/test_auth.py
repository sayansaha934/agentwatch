# Starlette's TestClient is typed against httpx2, which isn't installed (we use httpx),
# so pyright can't see its response types here.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from agentwatch.server.app import SESSION_COOKIE, create_app

ORIGIN = "http://testserver"
PASSWORD = "correct horse battery"


def test_pages_redirect_to_login_when_signed_out(client: TestClient) -> None:
    for path in ("/", "/policies", "/policies/new", "/policies/1"):
        response = client.get(path)
        assert response.status_code == 303, path
        assert response.headers["location"] == "/login"


def test_login_with_the_right_password_starts_a_session(client: TestClient, admin: str) -> None:
    response = client.post("/login", data={"username": admin, "password": PASSWORD})
    assert response.status_code == 303
    assert response.headers["location"] == "/policies"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie
    assert client.get("/policies").status_code == 200


def test_login_with_a_wrong_password_is_refused(client: TestClient, admin: str) -> None:
    response = client.post("/login", data={"username": admin, "password": "not the password"})
    assert response.status_code == 401
    assert "Wrong username or password" in response.text
    assert SESSION_COOKIE not in response.cookies


def test_session_token_is_stored_only_as_a_hash(logged_in: TestClient, engine: Engine) -> None:
    token = logged_in.cookies[SESSION_COOKIE]
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT token_hash FROM sessions")).scalar_one()
    assert token not in stored
    assert len(stored) == 64


def test_logout_ends_the_session(logged_in: TestClient, engine: Engine) -> None:
    token = logged_in.cookies[SESSION_COOKIE]
    assert logged_in.post("/logout").status_code == 303
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM sessions")).scalar_one() == 0
    logged_in.cookies.set(SESSION_COOKIE, token)
    assert logged_in.get("/policies").status_code == 303


def test_expired_session_is_refused(logged_in: TestClient, engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE sessions SET expires_at = '2000-01-01 00:00:00'"))
    assert logged_in.get("/policies").status_code == 303


def test_login_clears_expired_sessions(logged_in: TestClient, engine: Engine, admin: str) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE sessions SET expires_at = '2000-01-01 00:00:00'"))
    logged_in.post("/login", data={"username": admin, "password": PASSWORD})
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM sessions")).scalar_one() == 1


def test_unknown_username_gets_the_same_answer_as_a_wrong_password(client: TestClient) -> None:
    response = client.post("/login", data={"username": "nobody", "password": PASSWORD})
    assert response.status_code == 401
    assert "Wrong username or password" in response.text


def test_post_from_another_site_is_refused(logged_in: TestClient) -> None:
    response = logged_in.post(
        "/policies/new",
        data={"yaml_text": "x", "note": "n", "action": "save"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403


def test_post_without_origin_or_referer_is_refused(logged_in: TestClient) -> None:
    del logged_in.headers["Origin"]
    response = logged_in.post("/logout")
    assert response.status_code == 403


def test_post_with_matching_referer_is_accepted(logged_in: TestClient) -> None:
    del logged_in.headers["Origin"]
    response = logged_in.post("/logout", headers={"Referer": f"{ORIGIN}/policies"})
    assert response.status_code == 303


def test_cookie_is_secure_unless_plain_http_is_allowed(engine: Engine, admin: str) -> None:
    app = create_app(engine, allow_http=False)
    with TestClient(app, base_url="https://testserver", headers={"Origin": "https://testserver"}) as client:
        response = client.post(
            "/login", data={"username": admin, "password": PASSWORD}, follow_redirects=False
        )
    assert "Secure" in response.headers["set-cookie"]
