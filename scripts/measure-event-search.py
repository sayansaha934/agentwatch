"""Time the event search and detail pages on a database of generated events.

Run from the repo root:  uv run python scripts/measure-event-search.py [--events 1000000]

Builds a throwaway SQLite database in a temporary folder: 50 users on 50 laptops,
events spread evenly over 30 days, 1 in 10 a deny. Then it requests the real pages
through the app (rendering included) and prints the median and slowest of 20 runs.
"""

import argparse
import statistics
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from agentwatch.server.app import create_app
from agentwatch.server.db import create_admin, make_engine, migrate
from agentwatch.server.models import Device, Event

USERS = 50
DAYS = 30
RUNS = 20
START = datetime(2026, 11, 1, tzinfo=UTC)


def fill(engine: object, count: int) -> None:
    step = timedelta(days=DAYS) / count
    with engine.begin() as conn:  # type: ignore[attr-defined]
        conn.execute(
            Device.__table__.insert(),
            [
                {
                    "id": f"dev-{u}",
                    "key_hash": f"k{u}",
                    "hostname": f"laptop-{u}",
                    "os_user": f"user{u}",
                    "agent_version": "0.1.0",
                    "enrolled_at": START,
                }
                for u in range(USERS)
            ],
        )
    batch: list[dict[str, object]] = []
    for n in range(count):
        u = n % USERS
        ts = START + step * n
        batch.append(
            {
                "id": f"evt_{n:024x}",
                "device_id": f"dev-{u}",
                "ts": ts,
                "received_at": ts,
                "user": f"user{u}",
                "agent": "claude-code",
                "agent_version": "2.0.1",
                "tool": "Read",
                "action": "read",
                "path": f"/Users/user{u}/code/app/src/file{n % 997}.py",
                "cwd": f"/Users/user{u}/code/app",
                "decision": "deny" if n % 10 == 0 else "allow",
                "enforced": True,
                "mode": "enforce",
                "rule_id": "protect-keys" if n % 10 == 0 else None,
                "policy_revision": "3",
                "message": "",
                "command": "",
                "session_id": "s",
            }
        )
        if len(batch) == 20_000:
            with engine.begin() as conn:  # type: ignore[attr-defined]
                conn.execute(Event.__table__.insert(), batch)
            batch.clear()
    if batch:
        with engine.begin() as conn:  # type: ignore[attr-defined]
            conn.execute(Event.__table__.insert(), batch)


def measure(client: TestClient, label: str, url: str, params: dict[str, str] | None = None) -> None:
    times: list[float] = []
    rows = 0
    for _ in range(RUNS):
        began = time.perf_counter()
        response = client.get(url, params=params)
        times.append((time.perf_counter() - began) * 1000)
        if response.status_code != 200:
            raise SystemExit(f"{url} returned {response.status_code}")
        rows = response.text.count('href="/events/evt_')
    print(
        f"{label:<44} {rows:>4} rows   median {statistics.median(times):7.1f} ms   max {max(times):7.1f} ms"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=int, default=1_000_000)
    count = parser.parse_args().events
    with tempfile.TemporaryDirectory() as folder:
        engine = make_engine(str(Path(folder) / "measure.db"))
        migrate(engine)
        began = time.perf_counter()
        fill(engine, count)
        print(f"Generated {count:,} events in {time.perf_counter() - began:.0f} s")
        create_admin(engine, "lead", "correct horse battery")
        app = create_app(engine, allow_http=True)
        with TestClient(app, headers={"Origin": "http://testserver"}) as client:
            client.post("/login", data={"username": "lead", "password": "correct horse battery"})
            mid = START + timedelta(days=15)
            hour = {
                "start": mid.strftime("%Y-%m-%dT%H:%M"),
                "end": (mid + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            }
            measure(client, "user + 1 hour window", "/events", {"user": "user7", **hour})
            measure(client, "user + whole 30 days (500 cap)", "/events", {"user": "user7"})
            measure(client, "all users + 1 hour window", "/events", hour)
            measure(client, "no filters (newest 500)", "/events")
            measure(client, "unknown user", "/events", {"user": "nobody"})
            measure(client, "event detail by id", f"/events/evt_{count // 2:024x}")
        engine.dispose()


if __name__ == "__main__":
    main()
