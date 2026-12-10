#!/bin/sh
# Real install test, run by CI on a fresh Ubuntu runner (needs passwordless sudo and systemd).
# Starts a control server, installs this checkout with install.sh, checks it works,
# upgrades, re-runs, and uninstalls. Run from the repository root.
set -eu

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
step() { printf '\n== %s\n' "$*"; }

REPO=$PWD
UV=$(command -v uv)
STATE=/var/lib/agentwatch
WORK=$(mktemp -d)
SERVER_PID=""
trap '[ -z "$SERVER_PID" ] || kill "$SERVER_PID" 2>/dev/null || true' EXIT

step "Start a control server with a policy that blocks ~/secrets"
uv sync --quiet --locked --extra server
SECRET=$(.venv/bin/python - "$WORK/server.db" <<'EOF'
import sys
from agentwatch.server.db import make_engine, migrate, rotate_enroll_secret, save_policy
engine = make_engine(sys.argv[1])
migrate(engine)
save_policy(engine, """\
format: 1
mode: enforce
default: allow
rules:
  - id: protect-secrets
    actions: [read, write, delete]
    paths: ["~/secrets/**"]
    decision: deny
""", author="ci", note="install test")
print(rotate_enroll_secret(engine))
EOF
)
.venv/bin/agentwatch server run --db "$WORK/server.db" --port 8080 --allow-http >"$WORK/server.log" 2>&1 &
SERVER_PID=$!
for _ in $(seq 50); do curl -fs -o /dev/null http://127.0.0.1:8080/login && break; sleep 0.2; done
curl -fs -o /dev/null http://127.0.0.1:8080/login || fail "server did not start: $(cat "$WORK/server.log")"

events_for() { # number of events on the server whose path is $1
  .venv/bin/python - "$WORK/server.db" "$1" <<'EOF'
import sqlite3, sys
print(sqlite3.connect(sys.argv[1]).execute("SELECT count(*) FROM events WHERE path = ?", (sys.argv[2],)).fetchone()[0])
EOF
}
device_id() { sudo cat "$STATE/device.json" | python3 -c 'import json, sys; print(json.load(sys.stdin)["device_id"])'; }

step "Install"
sudo AGENTWATCH_ENROLL_SECRET="$SECRET" sh install.sh --uv "$UV" --server http://127.0.0.1:8080 --allow-http

step "The daemon runs, the hook is installed, the policy arrived"
systemctl is-active --quiet agentwatch || fail "service not running: $(systemctl status agentwatch --no-pager)"
agentwatch hook status || fail "hook not installed"
agentwatch doctor || fail "doctor found a problem after a fresh install"
REVISION=$(python3 -c 'import json; print(json.load(open("/var/lib/agentwatch/policy.compiled.json"))["revision"])')
[ "$REVISION" = 1 ] || fail "policy revision is $REVISION, expected 1"
[ "$(stat -c %a "$STATE")" = 1777 ] || fail "state folder mode is $(stat -c %a "$STATE")"
[ "$(stat -c %U "$STATE/policy.compiled.json")" = root ] || fail "policy not owned by root"
FIRST_DEVICE=$(device_id)

step "The hook, as $(id -un), blocks ~/secrets and the event reaches the server"
mkdir -p "$HOME/secrets" "$HOME/code/app/.git"
SECRET_FILE=$HOME/secrets/key
OUT=$(printf '{"session_id":"ci","cwd":"%s","hook_event_name":"PreToolUse","tool_name":"Read","tool_input":{"file_path":"%s"}}' \
  "$HOME/code/app" "$SECRET_FILE" | /opt/agentwatch/current/bin/agentwatch-hook claude-code)
printf '%s\n' "$OUT"
case "$OUT" in *'"deny"'*) ;; *) fail "hook did not block $SECRET_FILE" ;; esac
for _ in $(seq 30); do [ "$(events_for "$SECRET_FILE")" -ge 1 ] && break; sleep 1; done
[ "$(events_for "$SECRET_FILE")" -ge 1 ] || fail "event not on the server: $(journalctl -u agentwatch --no-pager | tail -20)"

step "Running it again changes nothing"
sudo sh install.sh --uv "$UV" | tee "$WORK/again.log"
grep -q "already built" "$WORK/again.log" || fail "second run rebuilt the venv"
[ "$(device_id)" = "$FIRST_DEVICE" ] || fail "second run changed the device id"
systemctl is-active --quiet agentwatch || fail "service not running after second run"

step "Upgrade: a new commit, then re-run"
OLD=$(readlink /opt/agentwatch/current)
git -c user.name=ci -c user.email=ci@example.invalid commit --quiet --allow-empty -m "ci: upgrade test"
sudo sh install.sh --uv "$UV"
NEW=$(readlink /opt/agentwatch/current)
[ "$NEW" != "$OLD" ] || fail "current still points at $OLD"
[ -d "/opt/agentwatch/$OLD" ] || fail "previous version $OLD was deleted"
[ "$(device_id)" = "$FIRST_DEVICE" ] || fail "upgrade changed the device id"
systemctl is-active --quiet agentwatch || fail "service not running after upgrade"
agentwatch hook status | grep -q /opt/agentwatch/current/ || fail "hook doesn't point through current"
agentwatch doctor || fail "doctor found a problem after the upgrade"

step "doctor notices a stopped daemon"
sudo systemctl stop agentwatch
# Age the status file, as if the daemon had been stopped for a long time.
sudo python3 -c 'import json; p = "/var/lib/agentwatch/daemon.status"; s = json.load(open(p)); s["updated_at"] = "2020-01-01T00:00:00+00:00"; json.dump(s, open(p, "w"))'
if agentwatch doctor >"$WORK/doctor.log"; then fail "doctor passed with the daemon stopped"; fi
cat "$WORK/doctor.log"
grep -q "systemctl restart agentwatch" "$WORK/doctor.log" || fail "doctor didn't say how to restart the daemon"
sudo systemctl start agentwatch

step "Uninstall"
sudo sh install.sh --uninstall
! systemctl cat agentwatch >/dev/null 2>&1 || fail "service still exists"
[ ! -e /opt/agentwatch ] || fail "/opt/agentwatch still exists"
[ ! -e "$STATE" ] || fail "$STATE still exists"
[ ! -e /usr/local/bin/agentwatch ] || fail "/usr/local/bin/agentwatch still exists"
! .venv/bin/agentwatch hook status >/dev/null || fail "hook still in the managed settings"

step "Folder permissions on Linux"
sh scripts/check-policy-permissions.sh | tee "$WORK/perm.log"
sed -n '/^Sticky/,$p' "$WORK/perm.log" | grep -q "could replace the policy: no" || fail "sticky folder lets the developer replace the policy"
sed -n '/^Sticky/,$p' "$WORK/perm.log" | grep -q "read the policy: yes, blocked" || fail "hook can't read a root-owned policy"

cd "$REPO"
printf '\nAll install checks passed.\n'
