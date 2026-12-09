# M3: Control server (first version)

- Status: Proposed
- Date: 2026-12-10
- Milestone: M3 in [TODO.md](../../TODO.md)

## Goal

The smallest server that meets the two first-version scenarios M3 serves:

- **S2:** the security lead changes the rules without an engineer, and laptops apply them within a minute.
- **S3:** someone asks "why was I blocked around 3 p.m.?" and the lead finds the event by user and time, or by the event id in the block message.

Done when:

1. The lead saves a new policy version in the browser, with a note. Invalid YAML is refused with every error listed.
2. An enrolled laptop applies that version within 60 seconds.
3. A block on that laptop shows up when searching by the developer's user name and a time window, and `/events/<event id>` shows it in full.
4. The server records each laptop's last heartbeat, agent version and policy version (stored only; the fleet page is M5).

## What it includes, and why

Each item maps to the scenario or decision that needs it. Anything without a reason is cut.

| Item | Needed for |
| --- | --- |
| `GET /api/v1/policy` | S2: laptops get the new rules |
| `POST /api/v1/events` | S3: events reach the server |
| `POST /api/v1/heartbeat` | Your list; stores what S4 will need later |
| `POST /api/v1/enroll` and one enrollment secret | Each laptop needs its own key to call the API (agreed) |
| `agentwatch enroll`, `agentwatch daemon` | Something on the laptop must call the API (agreed) |
| Policy versions with author and note | S2, and the history a later investigation relies on |
| YAML editor with validation | S2: the lead edits rules without an engineer |
| Event search by user and time | S3 |
| Event detail by id | S3: the id in the block message leads straight to the event |
| Admin login | The author of each version; keeps the console private (agreed) |
| `--allow-http` with a warning | S1: a first server runs without a certificate (agreed) |

### Cut from the earlier draft

| Cut | Why it isn't needed now |
| --- | --- |
| Enrollment tokens table, expiry, use limits, list and revoke | One enrollment secret, as osquery does, is enough for 20 laptops. Rotating it is one command |
| `/setup` page and first-start setup token | `agentwatch server admin create` on the server does the same job |
| `server policy push` command | The editor is how S2 changes rules; tests write versions directly |
| User dropdown and result paging | Search shows the newest 500 matches; narrow the time window for more |
| Per-event error handling and retry backoff in the daemon | The server skips invalid events and counts them; the daemon retries on its next tick |
| Permission script running in CI | Kept as a manual check before release |
| Device fields nothing reads yet (`os`, `last_event_at`, enrollment link) | Added with the fleet page in M5 |

Still out of scope: form editor, rollback, preview, monitor/enforce confirmation, other search filters, retention, fleet page, launchd and systemd units.

## What exists today

- `src/agentwatch/server/` and `src/agentwatch/daemon/` are empty. The `server` extra already has FastAPI, Uvicorn, SQLAlchemy, Alembic, argon2-cffi and Jinja2 ([ADR 0004](../adr/0004-server-stack.md)).
- Reused as is:
  - `policyfile.parse_policy_text`: validates YAML and lists every error.
  - `Policy.to_dict`: the compiled JSON the hook loads.
  - `Event.from_dict`: validates uploaded events.
  - `eventlog.policy_path` and `eventlog.read`.
- `core/eventlog.py` has no "shipped up to here" position. One function is added (`read_from`); nothing existing changes.
- `hook/main.py` is unchanged. It already reads the policy file the daemon will replace.

## Decisions

Agreed on 2026-12-10:

1. Device keys come from enrollment, the osquery model: a shared secret is swapped for a per-device key.
2. Admins log in; the logged-in admin is the policy author.
3. The laptop daemon is part of this work.
4. HTTPS is recommended. Plain HTTP only with `--allow-http`, which prints a warning ([NOTES.md](../../NOTES.md)).
5. Laptops check for a new policy every 30 seconds.
6. Events may be sent twice; the server drops duplicates by event id.
7. Policy versions are never edited or deleted.
8. All events are sent, allowed ones included ([NOTES.md](../../NOTES.md) has the volume estimate).
9. The policy file on the laptop is owned by root and readable by the hook. The state folder gets the sticky bit (mode 1777) so a developer can't replace that file; `scripts/check-policy-permissions.sh` checks this.

## Design

### Server

- `agentwatch server run --db PATH [--host] [--port] [--allow-http]`: runs migrations, then serves the API and pages. SQLite in WAL mode.
- `agentwatch server admin create <username>`: asks for a password.
- `agentwatch server enroll-secret [--rotate]`: creates the enrollment secret and prints it once; only its hash is stored, so it can't be shown again. `--rotate` makes a new one, which stops new enrollments with the old one; enrolled laptops keep working.

### Database

Needs agreement (rule R5). One Alembic revision; rollback is `alembic downgrade base`, which drops the tables.

| Table | Stores | Kept |
| --- | --- | --- |
| `admins` | `username`, `password_hash` (argon2id) | Until deleted |
| `sessions` | `token_hash`, `admin_id`, `expires_at` | Until logout or 12 hours |
| `devices` | `id`, `key_hash`, `hostname`, `os_user`, `agent_version`, `policy_revision`, `enrolled_at`, `last_seen_at` | Until deleted |
| `policies` | `version`, `yaml_text`, `compiled_json`, `author`, `note`, `created_at` | Forever |
| `events` | Every `Event` field plus `device_id` and `received_at` | Until retention lands |
| `settings` | `key`, `value`; today only the enrollment secret's hash | Until rotated |

Indexes on `events`: `(user, ts)` and `(ts)`. Session cookies, device keys and the enrollment secret are random 32-byte values stored only as SHA-256.

### Device API

Under `/api/v1`. Device calls send `Authorization: Bearer <device key>`.

| Call | Does |
| --- | --- |
| `POST /enroll` | Takes the enrollment secret, hostname, user and agent version; returns a device id and key |
| `GET /policy` | Returns the latest compiled policy with `ETag: "v<version>"`, or 304 if the laptop already has it |
| `POST /events` | Takes up to 500 events; stores new ones, ignores known ids, skips invalid ones; returns the three counts |
| `POST /heartbeat` | Records agent version and applied policy version |

The server sets each event's device from the key, not from the event.

### Laptop

- `agentwatch enroll --server URL [--allow-http]` (root): asks for the secret, or reads `AGENTWATCH_ENROLL_SECRET`, so it stays out of the process list. Enrolls, writes `device.json` (mode 0600), and sets the state folder to mode 1777.
- `agentwatch daemon` (root, foreground):
  - Every 30 seconds it fetches the policy, writing `policy.compiled.json` (root, 0644) through a temporary file and rename.
  - Every 5 seconds it sends new log lines from its saved position.
  - Every 60 seconds it sends a heartbeat.
  - On a network error it keeps the last policy and tries again on the next tick.
- Saved position: the log file's inode and byte offset. After a rotation it finishes the old file, then starts the new one. If the old file is gone, it starts from the oldest file and the server drops the duplicates.

### Pages

Jinja2 with plain HTML forms, no JavaScript and no build step. htmx (ADR 0004) is added only when a page needs it; none in this slice does. Cookies are HttpOnly and SameSite=Strict, plus Secure unless `--allow-http`. POSTs must come from the server's own origin.

- `/login`, `/logout`
- `/policies`: every version with author, note and time. Each version opens to its YAML.
- `/policies/new`: the current YAML in a textarea, a required note, "Check" (reloads the page with every error listed) and "Save" (stores a new version only if valid).
- `/events`: user and from/to time filters, newest 500 matches, each row with decision, rule, path, tool, hostname and event id.
- `/events/<id>`: every field, with times in the browser's local time and in UTC.

## Test plan

- **Integration** (FastAPI `TestClient`, temporary SQLite):
  - Enroll with a good and a bad secret.
  - Policy 200, 304 and 404.
  - Upload with duplicates and invalid events.
  - Heartbeat.
  - Login and logout; a POST from another origin is refused.
  - The editor refuses invalid YAML and saves valid YAML with author and note.
  - Search by user and time.
  - Detail by id, and 404 for an unknown id.
- **Unit:** `read_from` across log rotation, including a rotated-out position; `--allow-http` refusal and warning.
- **Migration:** upgrade and downgrade on an empty database.
- **End to end:** a server and the daemon in subprocesses. Save a policy, the daemon applies it, the hook blocks a path, and the event is found by user and time and by id.
- **By hand:** the same flow in a browser and Claude Code, plus the permissions script with `sudo`.

## Rollout and rollback

- Laptops that never run `agentwatch enroll` behave exactly as in M2.
- Rollback: stop the daemon, and the laptop keeps its last policy. On the server, `alembic downgrade base` or delete the SQLite file.
- Known limits:
  - No retention yet.
  - Developers can delete log lines before they are sent.
  - No login rate limit.
  - Over `--allow-http`, keys and events can be read on the network.

## Tasks

One PR each, in order:

1. **This design doc.**
2. **Server, login, policy versions and editor.** Covers database and migration, `server run`, `admin create`, login, and the policy pages. Done when criterion 1 passes.
3. **Device API and laptop daemon.** Covers `enroll-secret`, the four endpoints, `eventlog.read_from`, `enroll`, `daemon` and the end-to-end test. Done when criteria 2 and 4 pass.
4. **Event search and detail.** Done when criterion 3 passes, with search time measured on 1 million generated events.
