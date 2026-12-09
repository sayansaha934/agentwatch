# M3: Control server (first slice)

- Status: Proposed
- Date: 2026-12-10
- Milestone: M3 in [TODO.md](../../TODO.md), scenarios S2 and S3

## Goal and acceptance criteria

A security lead runs one `agentwatch server`, edits the policy in a browser, and laptops apply it within a minute. Every hook decision on an enrolled laptop reaches the server, and the lead can find it by user and time, or by the event id shown in a block message.

Done when:

1. An admin saves a new policy version in the YAML editor with a note. Invalid YAML is rejected with every error listed, and nothing is saved.
2. An enrolled laptop running `agentwatch daemon` writes that version's compiled policy within 60 seconds, and its next hook decision carries the new revision.
3. A block on that laptop appears in event search when filtered by the developer's user name and a time window around the block.
4. `/events/<event id>` from the block message shows the full event, with the device's hostname.
5. The server knows each device's last heartbeat, agent version and applied policy revision (stored and returned by the API; no fleet page yet).

### In scope

- Device API: enroll, policy pull, event upload, heartbeat.
- Enrollment tokens, created from the command line only.
- Laptop side: `agentwatch enroll` and `agentwatch daemon` (foreground process).
- Versioned policies with author and note. YAML editor with validation.
- Event search by user and time. Event detail page by id.
- Admin login with a one-time setup token.

### Out of scope (later in M3 or later milestones)

- Form-based rule editor, one-click rollback, preview against past events, monitor/enforce confirmation step.
- Event filters other than user and time (device, agent, decision, rule, path).
- Retention and nightly purge. Events are kept until this lands; see "Rollout and rollback".
- Enrollment token UI, fleet page, launchd and systemd units, `doctor` (M4, M5).

## What exists today

- `src/agentwatch/server/__init__.py` and `src/agentwatch/daemon/__init__.py` are empty stubs.
- `pyproject.toml` already has a `server` extra: FastAPI, Uvicorn, SQLAlchemy, Alembic, argon2-cffi, Jinja2. The base install has httpx for the daemon.
- [ADR 0004](../adr/0004-server-stack.md): one process, SQLite through SQLAlchemy 2 and Alembic, Jinja2 with htmx.
- `src/agentwatch/policyfile.py`: `parse_policy_text` validates YAML and returns every error as a readable line (`PolicyFileError.errors`). Reused as is by the editor.
- `src/agentwatch/core/policy.py`: `Policy.to_dict()` is the compiled JSON the hook loads. Its `revision` field is what events carry as `policy_revision`.
- `src/agentwatch/core/event.py`: `Event` and `Event.from_dict`, which ignores unknown keys. Reused for upload validation.
- `src/agentwatch/core/eventlog.py`: append, rotate and read the local log, with `policy_path()` for where the hook reads the policy. It has no "shipped up to here" position. This needs an additive change (below).
- `src/agentwatch/hook/main.py`: reads the compiled policy from the state folder on every call. The daemon only has to replace that file.

## How others build it

Sources: the projects' public docs, from memory. Not re-checked for this doc.

| System | How laptops talk to the server | Cost for us |
| --- | --- | --- |
| osquery remote API (used by Fleet) | Shared enroll secret swapped for a per-node key; node polls `/config`; posts log batches to `/log` | Small: four endpoints, polling, no open connections |
| Santa sync server | Preflight, event upload, rule download and postflight on each sync, with a rule cursor | More stages than a 20-laptop fleet needs |
| Elastic Fleet | Enrollment token swapped for an API key; agents long-poll a check-in endpoint | Faster changes, but long-lived connections and more server state |

Chosen: the osquery model. One token swap, polling with ETag, batched event upload. It meets "within a minute" with a 30-second poll and keeps the server stateless between requests.

## Decisions

Answered by the developer on 2026-12-10:

1. Scope: the slice listed above, nothing more.
2. Device keys come from a minimal enrollment: CLI-created tokens, `agentwatch enroll` swaps one for a per-device key.
3. Admin login: username and password, the logged-in admin is the policy author.
4. The laptop daemon is part of this work.
5. This design doc lives in the repo and merges before the code.

Reviewed by the developer on 2026-12-10:

6. HTTPS is recommended, not required, so a first server can run from the README alone without a certificate. Plain HTTP works only when asked for with `--allow-http`, on both `agentwatch server run` and `agentwatch enroll` (the daemon reads the choice from `device.json`). Each start with that flag prints a warning that device keys and events travel unencrypted. The README shows how to put the server behind a TLS proxy (Caddy). Recorded in [NOTES.md](../../NOTES.md).
7. Policy sync polls every 30 seconds with `If-None-Match`; the server answers 304 when nothing changed. Approved.
8. Events ship at least once: the daemon keeps a saved log position, sends batches of up to 500, and the server ignores ids it already has. Approved.
9. Policy versions are never edited or deleted. A later rollback feature saves an old version as a new one. Approved; this is what makes a later investigation possible.
10. All events ship, allowed ones included. Approved for a fleet of about 20 laptops; the volume estimate is in [NOTES.md](../../NOTES.md).
11. The daemon runs as root and writes `policy.compiled.json` root-owned with mode 0644. Approved on condition that the hook, running as the developer, can still read it. The state folder must also have the sticky bit (mode 1777, like `/tmp`): the hook needs to create its log there, and without the sticky bit anyone who can write the folder can replace a root-owned file in it. With the sticky bit only the file's owner or root can rename or delete it. `scripts/check-policy-permissions.sh` checks both on a real Mac; see "Laptop side".

## Design

### Server process

`agentwatch server run --db /var/lib/agentwatch-server/agentwatch.db --host 127.0.0.1 --port 8080` starts Uvicorn with one FastAPI app. On start it runs Alembic migrations to the latest version. SQLite runs in WAL mode with `foreign_keys=ON` and a 5-second busy timeout.

Command line (admin, on the server host):

- `agentwatch server run`
- `agentwatch server token create [--expires 7d] [--uses N] [--note TEXT]`: prints the token once.
- `agentwatch server token list` and `agentwatch server token revoke <id>`
- `agentwatch server policy push <file.yaml> --note TEXT`: saves a version without the UI, so there is a policy before the editor lands and for scripted setups. Author is recorded as `cli`.

### Database schema

Needs agreement before the code PRs (rule R5). One Alembic revision creates all six tables.

| Table | Purpose | Key columns | Kept |
| --- | --- | --- | --- |
| `admins` | People who use the web UI | `id`, `username` (unique), `password_hash` (argon2id), `created_at` | Until deleted |
| `sessions` | Logged-in browser sessions | `token_hash` (PK, SHA-256), `admin_id`, `csrf_token`, `created_at`, `expires_at` | Removed on logout or expiry (12 h idle) |
| `enroll_tokens` | Let a laptop enroll | `id`, `token_hash` (unique), `note`, `created_at`, `expires_at`, `max_uses`, `uses`, `revoked_at` | Until deleted |
| `devices` | Enrolled laptops | `id` (UUID), `key_hash` (unique), `hostname`, `os`, `os_user`, `agent_version`, `policy_revision`, `enrolled_at`, `last_seen_at`, `last_event_at`, `enroll_token_id` | Until deleted |
| `policies` | Every saved policy version | `version` (PK, integer), `yaml_text`, `compiled_json`, `author`, `note`, `created_at` | Forever |
| `events` | Hook decisions from laptops | `id` (PK, the `evt_` id), `device_id`, `ts`, `received_at`, every `Event` field | Until retention lands |

Indexes on `events`: `(user, ts)` for search by user and time, `(ts)` for a time window across users, `(device_id, ts)` for heartbeat's `last_event_at` and the future device filter.

Secrets are never stored: session cookies, enrollment tokens and device keys are random 32-byte values, and the database holds only their SHA-256. A slow hash is not needed for 256-bit random values. Admin passwords use argon2id.

The current policy is the row with the highest `version`. Its compiled JSON has `revision` set to the version number as a string, so events say which version decided them.

Rollback of the schema: `alembic downgrade base` drops the six tables. There is no earlier schema, so no data migration is involved.

### Device API

All under `/api/v1`, JSON, device calls authenticated with `Authorization: Bearer <device key>`.

| Method and path | Request | Response |
| --- | --- | --- |
| `POST /enroll` | `token`, `hostname`, `os`, `os_user`, `agent_version` | `201` with `device_id`, `device_key` (shown once). `403` for an unknown, expired, used-up or revoked token |
| `GET /policy` | `If-None-Match: "v<version>"` | `200` with the compiled JSON and `ETag: "v<version>"`, or `304`. `404` if no policy exists yet |
| `POST /events` | `events`: up to 500 event objects | `200` with `accepted` and `duplicates` counts. `413` over 500 or over 2 MB |
| `POST /heartbeat` | `agent_version`, `policy_revision`, `os` | `204` |

The server sets `device_id` on each event from the key and ignores any `device_id` the laptop sends. Each event is validated with `Event.from_dict` plus length limits (path and command 4,096 characters). A batch with a bad event is rejected whole with `422` listing the bad indexes. The daemon drops those events (writing each to its own error output with the reason) and resends the rest, so one broken line can't stop shipping and good events are never skipped.

`last_seen_at` updates on every authenticated call.

### Laptop side

`agentwatch enroll --server URL --token T [--allow-http]` (run as root) calls `/enroll` and writes `device.json` (server URL, device id, device key, whether HTTP is allowed) in the state folder, mode 0600, owned by root. Without `--allow-http` it refuses an `http://` URL and says how to fix it.

Permissions in the state folder:

| Path | Owner | Mode | Why |
| --- | --- | --- | --- |
| state folder | root | 1777 | The hook creates its log here; the sticky bit stops anyone but root and a file's owner from renaming or deleting files |
| `policy.compiled.json` | root | 0644 | The hook reads it; only the daemon replaces it |
| `device.json`, `ship.position` | root | 0600 | Device key and shipping position, daemon only |
| `events.jsonl`, rotated logs, `events.lock` | the developer | 0644 | Written by the hook |

`agentwatch enroll` sets the folder mode; the M4 installer will create the folder the same way.

`agentwatch daemon` (root, foreground; launchd and systemd units come in M4) loops:

- Every 30 seconds: `GET /policy` with the last ETag. On `200`, write `policy.compiled.json` through a temporary file and rename, mode 0644.
- Every 5 seconds: read new log lines from the saved position and post them in batches of 500.
- Every 60 seconds: `POST /heartbeat`.
- On network errors: keep the last policy, keep events in the log, retry with backoff up to 5 minutes.

Log position: a new `eventlog.read_from(position)` returns new events and the next position. The position is the log file's inode and byte offset, saved in `ship.position`. If `events.jsonl` has a new inode, the reader finishes the rotated file that has the saved inode, then starts the new file at 0. If the saved inode is gone (rotated out), it starts at the oldest file and the server drops duplicates. This only adds a function to `eventlog`; `append` and `read` do not change.

### Web UI

Server-rendered Jinja2 pages with htmx, no build step.

- `/setup`: shown only while no admin exists. Needs the setup token printed in the server log on first start. Creates the first admin.
- `/login`, `/logout`.
- `/policies`: every version, newest first, with author, note and time.
- `/policies/<version>`: the YAML of that version.
- `/policies/new`: a textarea filled with the current YAML, plus a note field. "Check" validates through htmx and lists every error with its rule. "Save" validates again and stores a new version only if it passes. The note is required.
- `/events`: filters for user (exact match, with a list of users seen) and a from/to time window. Newest first, 100 per page, paged by `(ts, id)`. Each row shows decision, rule, action, path, tool, hostname and the event id.
- `/events/<id>`: every field of one event plus the device's hostname. Times show in the browser's local time and in UTC.

Every form POST carries the session's CSRF token. Cookies are HttpOnly, SameSite=Strict, and Secure unless the server runs with `--allow-http`.

## Build decisions

| Area | Decision | Why | Risk |
| --- | --- | --- | --- |
| `policyfile.parse_policy_text` | Reuse as is | Already returns every validation error, rule by rule | None |
| `Policy.to_dict` | Reuse as is | The compiled format the hook reads | None |
| `Event` / `Event.from_dict` | Reuse as is | Upload validation without a second schema | Unknown future fields are dropped by older servers; acceptable |
| `core/eventlog.py` | Fix in place (additive `read_from`) | Shipping needs a position; a second log reader elsewhere would duplicate parsing | Rotation edge cases; covered by tests |
| `hook/main.py` | Leave unchanged | The daemon only replaces the file the hook already reads | None |
| `server/`, `daemon/` | New code | Empty stubs today | Normal new-code risk |

No core contract changes. `core/` stays standard-library only; the server and daemon are not on the hook path.

## Test plan

- Unit: token and key hashing, expiry and use counts, ETag handling, `read_from` across rotation (including a rotated-out position), batch validation errors.
- Integration (FastAPI `TestClient`, temporary SQLite): enroll with good and bad tokens; policy pull 200, 304 and 404; upload with duplicates, oversized batches and bad events; heartbeat updates the device; login, logout, CSRF rejection, setup only while no admin exists; editor rejects invalid YAML and saves valid YAML with author and note; search by user and time window with paging; detail by id and 404.
- Migration: upgrade to head, downgrade to base and back on an empty database.
- Plain HTTP: `enroll` refuses an `http://` URL without `--allow-http`; with it, enroll, daemon and server each print the warning; session cookies drop `Secure` only with the flag.
- Permissions: `scripts/check-policy-permissions.sh` runs in CI on the macOS and Ubuntu runners, which have passwordless `sudo`. It must show the hook reading the root-owned policy, writing its log, and failing to replace the policy in the sticky folder.
- End to end: a real server and `agentwatch daemon` in subprocesses on localhost. Push a policy, wait for the daemon to write it, run `agentwatch-hook` on a protected path, and find the event through `/events` by user and time and through `/events/<id>`.
- By hand: run the server, create an admin, enroll this laptop, edit the policy in a browser, trigger a block in Claude Code, and find it from the event id.

## Rollout and rollback

- New feature, no existing users of the server. The laptop only talks to a server after `agentwatch enroll`, so laptops without it keep working exactly as in M2.
- Rollback: stop the daemon and the laptop keeps its last policy. Server rollback is `alembic downgrade base` or deleting the SQLite file.
- Known limits for this slice:
  - No retention, so the events table grows until the purge lands.
  - Developers can delete local log lines before they ship, because the hook writes the log as the developer.
  - On a laptop shared by two developer accounts, the second account's hook can't rotate a log file the first one created (sticky folder). Rare for developer laptops; a per-user log file would fix it later.
  - No rate limit on login yet.
  - Over plain HTTP (`--allow-http`), device keys and events can be read on the network.

## Tasks

Each task is one PR, in order. Every PR ends with passing tests and something runnable.

1. **This design doc.** Done when merged.
2. **Server skeleton and login.** App factory, settings, SQLAlchemy models and the Alembic revision for all six tables, `agentwatch server run`, setup token and `/setup`, login and logout, sessions and CSRF. Done when an admin can log in and the migration tests pass.
3. **Device API and laptop side.** Enrollment token CLI, `server policy push`, `/enroll`, `/policy`, `/events`, `/heartbeat`, `eventlog.read_from`, `agentwatch enroll`, `agentwatch daemon`, end-to-end test. Done when acceptance criteria 2 and 5 pass from the command line.
4. **Policy versions and YAML editor.** `/policies`, `/policies/<version>`, `/policies/new` with check and save. Done when criterion 1 passes.
5. **Event search and detail.** `/events` and `/events/<id>`. Done when criteria 3 and 4 pass, with search speed measured on 1 million generated events.
