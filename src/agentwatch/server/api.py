"""Device API under /api/v1: enroll, policy pull, event upload, heartbeat.

Laptops authenticate with `Authorization: Bearer <device key>`. Only the SHA-256
of each key is stored. The browser origin check in `app.py` does not apply here:
these calls come from the daemon, not from a browser with cookies.
"""

import hmac
import json
import secrets
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from agentwatch.core.event import Event as CoreEvent
from agentwatch.server.db import ENROLL_SECRET_KEY, hash_token
from agentwatch.server.models import Device, Event, Policy, Setting, utcnow

MAX_EVENTS_PER_UPLOAD = 500
MAX_UPLOAD_BYTES = 2_000_000
MAX_TEXT = 4096  # longest path, cwd or command accepted

router = APIRouter(prefix="/api/v1")


def _db(request: Request) -> Iterator[DbSession]:
    with DbSession(request.app.state.engine) as db:
        yield db


Db = Annotated[DbSession, Depends(_db)]


def current_device(db: Db, authorization: Annotated[str | None, Header()] = None) -> Device:
    """The device whose key is in the Authorization header."""
    scheme, _, key = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not key:
        raise HTTPException(401, "Missing device key", headers={"WWW-Authenticate": "Bearer"})
    device = db.scalar(select(Device).where(Device.key_hash == hash_token(key.strip())))
    if device is None:
        raise HTTPException(401, "Unknown device key", headers={"WWW-Authenticate": "Bearer"})
    return device


CurrentDevice = Annotated[Device, Depends(current_device)]


class EnrollRequest(BaseModel):
    secret: str = Field(max_length=200)
    hostname: str = Field(max_length=255)
    os_user: str = Field(max_length=255)
    agent_version: str = Field(max_length=64)


class EnrollResponse(BaseModel):
    device_id: str
    device_key: str


class Heartbeat(BaseModel):
    agent_version: str = Field(max_length=64)
    policy_revision: str | None = Field(default=None, max_length=64)
    os: str | None = Field(default=None, max_length=64)  # older daemons don't send it


@router.post("/enroll", status_code=201)
def enroll(body: EnrollRequest, db: Db) -> EnrollResponse:
    stored = db.get(Setting, ENROLL_SECRET_KEY)
    if stored is None:
        raise HTTPException(
            403, "This server has no enrollment secret yet. Run: agentwatch server enroll-secret"
        )
    if not hmac.compare_digest(stored.value, hash_token(body.secret)):
        raise HTTPException(403, "Wrong enrollment secret")
    key = secrets.token_urlsafe(32)
    device = Device(
        id=str(uuid.uuid4()),
        key_hash=hash_token(key),
        hostname=body.hostname,
        os_user=body.os_user,
        agent_version=body.agent_version,
    )
    db.add(device)
    db.commit()
    return EnrollResponse(device_id=device.id, device_key=key)


@router.get("/policy")
def policy(device: CurrentDevice, db: Db, if_none_match: Annotated[str | None, Header()] = None) -> Response:
    latest = db.scalar(select(Policy).order_by(Policy.version.desc()).limit(1))
    if latest is None:
        raise HTTPException(404, "No policy saved yet")
    etag = f'"v{latest.version}"'
    if if_none_match == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(latest.compiled_json, media_type="application/json", headers={"ETag": etag})


def _to_row(raw: Any, device_id: str, received_at: datetime) -> Event | None:
    """A database row for one uploaded event, or None if it is invalid."""
    if not isinstance(raw, dict):
        return None
    try:
        event = CoreEvent.from_dict(raw)  # pyright: ignore[reportUnknownArgumentType]
        ts = datetime.fromisoformat(event.ts)
    except (ValueError, KeyError, TypeError):
        return None
    if ts.tzinfo is None or not event.id.startswith("evt_") or len(event.id) > 32:
        return None
    if max(len(event.path), len(event.cwd), len(event.command), len(event.message)) > MAX_TEXT:
        return None
    return Event(
        id=event.id,
        device_id=device_id,
        ts=ts.astimezone(UTC),
        received_at=received_at,
        user=event.user[:255],
        agent=event.agent[:64],
        agent_version=event.agent_version[:64],
        tool=event.tool[:64],
        action=event.action.value,
        path=event.path,
        cwd=event.cwd,
        decision=event.decision.value,
        enforced=bool(event.enforced),
        mode=event.mode.value,
        rule_id=event.rule_id[:64] if event.rule_id else None,
        policy_revision=str(event.policy_revision)[:64],
        message=event.message,
        command=event.command,
        session_id=event.session_id[:255],
    )


@router.post("/events")
async def upload_events(request: Request, device: CurrentDevice, db: Db) -> dict[str, int]:
    """Store new events. Known ids count as duplicates; invalid events are skipped and counted."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:  # refuse before reading the body
        raise HTTPException(413, f"Upload larger than {MAX_UPLOAD_BYTES} bytes")
    body = await request.body()
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"Upload larger than {MAX_UPLOAD_BYTES} bytes")
    try:
        payload = json.loads(body)
        raw_events = payload["events"]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, 'Body must be JSON: {"events": [...]}') from None
    if not isinstance(raw_events, list):
        raise HTTPException(400, '"events" must be a list')
    if len(raw_events) > MAX_EVENTS_PER_UPLOAD:  # pyright: ignore[reportUnknownArgumentType]
        raise HTTPException(413, f"At most {MAX_EVENTS_PER_UPLOAD} events per upload")

    now = utcnow()
    rows: list[Event] = []
    invalid = 0
    for raw in raw_events:  # pyright: ignore[reportUnknownVariableType]
        row = _to_row(raw, device.id, now)
        if row is None:
            invalid += 1
        else:
            rows.append(row)

    ids = {r.id for r in rows}
    known = set(db.scalars(select(Event.id).where(Event.id.in_(ids)))) if ids else set[str]()
    accepted = 0
    for row in rows:
        if row.id in known:
            continue
        known.add(row.id)  # a repeat inside the same batch is a duplicate too
        db.add(row)
        accepted += 1
    db.commit()
    return {"accepted": accepted, "duplicates": len(rows) - accepted, "invalid": invalid}


@router.post("/heartbeat", status_code=204)
def heartbeat(body: Heartbeat, device: CurrentDevice, db: Db) -> Response:
    device.last_seen_at = utcnow()
    device.agent_version = body.agent_version
    device.policy_revision = body.policy_revision
    if body.os is not None:
        device.os = body.os
    db.commit()
    return Response(status_code=204)
