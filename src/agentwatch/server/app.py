"""The control server's web app: admin login and policy versions.

Pages are server-rendered Jinja2 with plain HTML forms. Forms are small and
URL-encoded, so they are parsed with the standard library rather than adding
`python-multipart`.
"""

import secrets
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from importlib import resources
from typing import Annotated, Any
from urllib.parse import parse_qs, urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import Engine, delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session as DbSession

from agentwatch.policyfile import PolicyFileError, default_policy_text, parse_policy_text
from agentwatch.server.api import router as api_router
from agentwatch.server.db import check_admin_password, hash_token, save_policy
from agentwatch.server.models import Admin, Device, Event, Policy, Session, Setting, utcnow

SESSION_COOKIE = "agentwatch_session"
SESSION_LIFETIME = timedelta(hours=12)
MAX_FORM_BYTES = 1_000_000
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
EXPECTED_VERSION_KEY = "expected_agent_version"
MAX_VERSION_LENGTH = 64
SILENT_AFTER = timedelta(minutes=15)


class LoginRequiredError(Exception):
    pass


def _utc(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S UTC")


SEARCH_LIMIT = 500


def _browser_offset(tz: str) -> timedelta:
    """The browser's UTC offset, sent as JavaScript's getTimezoneOffset() (minutes, UTC minus local)."""
    if not tz:
        return timedelta(0)
    try:
        minutes = int(tz)
    except ValueError:
        raise ValueError(f"Time zone offset {tz!r} is not a whole number of minutes") from None
    if abs(minutes) > 14 * 60:
        raise ValueError(f"Time zone offset {minutes} minutes is out of range")
    return timedelta(minutes=-minutes)


def _local_time(value: str, offset: timedelta) -> datetime | None:
    """A time typed in the search form (browser local time) as an aware UTC datetime."""
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{value!r} is not a date and time like 2026-12-10T15:00") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone(offset))
    return moment.astimezone(UTC)


def _templates() -> Jinja2Templates:
    templates = Jinja2Templates(directory=str(resources.files("agentwatch.server") / "templates"))
    templates.env.filters["utc"] = _utc
    return templates


def db_session(request: Request) -> Iterator[DbSession]:
    with DbSession(request.app.state.engine) as db:
        yield db


Db = Annotated[DbSession, Depends(db_session)]


def current_admin(request: Request, db: Db) -> Admin:
    """The logged-in admin, or a redirect to /login."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise LoginRequiredError
    session = db.get(Session, hash_token(token))
    if session is None or session.expires_at <= utcnow():
        raise LoginRequiredError
    admin = db.get(Admin, session.admin_id)
    if admin is None:
        raise LoginRequiredError
    return admin


CurrentAdmin = Annotated[Admin, Depends(current_admin)]


def _same_origin(request: Request) -> bool:
    """True when a state-changing request comes from a page on this server.

    Compares the host of `Origin` (or `Referer` when a browser omits Origin) with
    the `Host` header. Requests with neither are refused.
    """
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source or source == "null":
        return False
    return urlsplit(source).netloc == request.headers.get("host", "")


async def _form(request: Request) -> dict[str, str]:
    body = await request.body()
    if len(body) > MAX_FORM_BYTES:
        raise HTTPException(413, "Form too large")
    fields = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {name: values[0] for name, values in fields.items()}


def create_app(engine: Engine, *, allow_http: bool) -> FastAPI:
    """Build the app. `allow_http` drops the Secure flag from cookies, for plain-HTTP trials."""
    app = FastAPI(title="AgentWatch", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine = engine
    app.include_router(api_router)
    templates = _templates()

    @app.exception_handler(LoginRequiredError)
    async def _to_login(_request: Request, _exc: LoginRequiredError) -> Response:  # pyright: ignore[reportUnusedFunction]
        return RedirectResponse("/login", status_code=303)

    @app.middleware("http")
    async def _check_origin(request: Request, call_next: Any) -> Response:  # pyright: ignore[reportUnusedFunction]
        guarded = request.method not in SAFE_METHODS and not request.url.path.startswith("/api/")
        if guarded and not _same_origin(request):
            return Response("Cross-site request refused", status_code=403)
        response: Response = await call_next(request)
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    def page(request: Request, name: str, status: int = 200, **context: Any) -> HTMLResponse:
        return templates.TemplateResponse(request, name, context, status_code=status)

    @app.get("/", include_in_schema=False)
    def home(_admin: CurrentAdmin) -> RedirectResponse:  # pyright: ignore[reportUnusedFunction]
        return RedirectResponse("/policies", status_code=303)

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request) -> HTMLResponse:  # pyright: ignore[reportUnusedFunction]
        return page(request, "login.html")

    @app.post("/login")
    async def login(request: Request, db: Db) -> Response:  # pyright: ignore[reportUnusedFunction]
        form = await _form(request)
        username = form.get("username", "").strip()
        admin = db.scalar(select(Admin).where(Admin.username == username))
        password_ok = check_admin_password(admin, form.get("password", ""))  # same cost for unknown names
        if admin is None or not password_ok:
            return page(request, "login.html", 401, error="Wrong username or password.", username=username)
        token = secrets.token_urlsafe(32)
        now = utcnow()
        db.execute(delete(Session).where(Session.expires_at <= now))
        db.add(
            Session(
                token_hash=hash_token(token),
                admin_id=admin.id,
                created_at=now,
                expires_at=now + SESSION_LIFETIME,
            )
        )
        db.commit()
        response = RedirectResponse("/policies", status_code=303)
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=int(SESSION_LIFETIME.total_seconds()),
            httponly=True,
            samesite="strict",
            secure=not allow_http,
        )
        return response

    @app.post("/logout")
    def logout(request: Request, db: Db) -> Response:  # pyright: ignore[reportUnusedFunction]
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            db.execute(delete(Session).where(Session.token_hash == hash_token(token)))
            db.commit()
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE)
        return response

    @app.get("/policies", response_class=HTMLResponse)
    def policies(request: Request, db: Db, admin: CurrentAdmin) -> HTMLResponse:  # pyright: ignore[reportUnusedFunction]
        versions = db.scalars(select(Policy).order_by(Policy.version.desc())).all()
        return page(request, "policies.html", admin=admin, versions=versions)

    def editor(request: Request, admin: Admin, *, status: int = 200, **context: Any) -> HTMLResponse:
        return page(request, "policy_new.html", status, admin=admin, **context)

    @app.get("/policies/new", response_class=HTMLResponse)
    def new_policy_form(request: Request, db: Db, admin: CurrentAdmin) -> HTMLResponse:  # pyright: ignore[reportUnusedFunction]
        latest = db.scalar(select(Policy).order_by(Policy.version.desc()).limit(1))
        yaml_text = latest.yaml_text if latest else default_policy_text()
        return editor(
            request, admin, yaml_text=yaml_text, note="", based_on=latest.version if latest else None
        )

    @app.post("/policies/new")
    async def save_new_policy(request: Request, admin: CurrentAdmin) -> Response:  # pyright: ignore[reportUnusedFunction]
        form = await _form(request)
        yaml_text = form.get("yaml_text", "")
        note = form.get("note", "").strip()
        try:
            parse_policy_text(yaml_text, source="policy")
        except PolicyFileError as exc:
            return editor(request, admin, status=422, errors=exc.errors, yaml_text=yaml_text, note=note)
        if form.get("action") != "save":
            return editor(request, admin, checked=True, yaml_text=yaml_text, note=note)
        if not note:
            return editor(
                request,
                admin,
                status=422,
                errors=["Add a note saying why the policy changed."],
                yaml_text=yaml_text,
                note=note,
            )

        version = save_policy(request.app.state.engine, yaml_text, author=admin.username, note=note)
        return RedirectResponse(f"/policies/{version}", status_code=303)

    @app.get("/policies/{version}", response_class=HTMLResponse)
    def show_policy(request: Request, version: int, db: Db, admin: CurrentAdmin) -> HTMLResponse:  # pyright: ignore[reportUnusedFunction]
        row = db.get(Policy, version)
        if row is None:
            raise HTTPException(404, "No such policy version")
        latest = db.scalar(select(Policy.version).order_by(Policy.version.desc()).limit(1))
        return page(request, "policy.html", admin=admin, policy=row, is_latest=row.version == latest)

    @app.get("/events", response_class=HTMLResponse)
    def search_events(  # pyright: ignore[reportUnusedFunction]
        request: Request,
        db: Db,
        admin: CurrentAdmin,
        user: str = "",
        start: str = "",
        end: str = "",
        tz: str = "",
        rule: str = "",
        decision: str = "",
    ) -> HTMLResponse:
        form = {"user": user.strip(), "start": start, "end": end, "rule": rule.strip(), "decision": decision}
        try:
            if decision not in ("", "allow", "deny"):
                raise ValueError(f"Decision must be allow or deny, not {decision!r}")
            offset = _browser_offset(tz)
            since, until = _local_time(start, offset), _local_time(end, offset)
        except ValueError as exc:
            return page(request, "events.html", 422, admin=admin, form=form, errors=[str(exc)], rows=[])
        query = select(Event, Device.hostname).join(Device, Device.id == Event.device_id)
        if form["user"]:
            query = query.where(Event.user == form["user"])
        if form["rule"]:
            query = query.where(Event.rule_id == form["rule"])
        if decision:
            query = query.where(Event.decision == decision)
        if since is not None:
            query = query.where(Event.ts >= since)
        if until is not None:
            # The form has minute precision: "to 15:30" includes 15:30:59.
            query = query.where(
                Event.ts < until + timedelta(minutes=1) if len(end) == 16 else Event.ts <= until
            )
        rows = db.execute(query.order_by(Event.ts.desc()).limit(SEARCH_LIMIT)).all()
        return page(request, "events.html", admin=admin, form=form, rows=rows, limit=SEARCH_LIMIT)

    @app.get("/events/{event_id}", response_class=HTMLResponse)
    def show_event(request: Request, event_id: str, db: Db, admin: CurrentAdmin) -> HTMLResponse:  # pyright: ignore[reportUnusedFunction]
        row = db.execute(
            select(Event, Device.hostname)
            .join(Device, Device.id == Event.device_id)
            .where(Event.id == event_id)
        ).first()
        if row is None:
            raise HTTPException(404, "No such event")
        return page(request, "event.html", admin=admin, event=row[0], hostname=row[1])

    def fleet_page(
        request: Request, db: DbSession, admin: Admin, *, error: str | None = None
    ) -> HTMLResponse:
        setting = db.get(Setting, EXPECTED_VERSION_KEY)
        expected = setting.value if setting else ""
        devices = db.scalars(select(Device).order_by(Device.hostname, Device.os_user, Device.id)).all()
        cutoff = utcnow() - SILENT_AFTER
        versions: Counter[str] = Counter()
        rows: list[tuple[Device, str]] = []
        silent = 0
        for device in devices:
            versions[device.agent_version] += 1
            if device.last_seen_at is None or device.last_seen_at <= cutoff:
                status = "silent"
                silent += 1
            elif expected and device.agent_version != expected:
                status = "outdated"
            else:
                status = "ok"
            rows.append((device, status))
        return page(
            request,
            "fleet.html",
            422 if error else 200,
            admin=admin,
            rows=rows,
            expected=expected,
            versions=sorted(versions.items()),
            silent=silent,
            error=error,
        )

    @app.get("/fleet", response_class=HTMLResponse)
    def fleet(request: Request, db: Db, admin: CurrentAdmin) -> HTMLResponse:  # pyright: ignore[reportUnusedFunction]
        return fleet_page(request, db, admin)

    @app.post("/fleet")
    async def save_expected_version(request: Request, db: Db, admin: CurrentAdmin) -> Response:  # pyright: ignore[reportUnusedFunction]
        form = await _form(request)
        expected = form.get("expected_version", "").strip()
        if len(expected) > MAX_VERSION_LENGTH:
            error = f"Expected version must be {MAX_VERSION_LENGTH} characters or fewer."
            return fleet_page(request, db, admin, error=error)
        statement = insert(Setting).values(key=EXPECTED_VERSION_KEY, value=expected)
        db.execute(statement.on_conflict_do_update(index_elements=[Setting.key], set_={"value": expected}))
        db.commit()
        return RedirectResponse("/fleet", status_code=303)

    return app
