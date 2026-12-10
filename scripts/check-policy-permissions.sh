#!/bin/sh
# Check that the hook, running as you, can read a root-owned policy, and
# whether you can replace that policy in two folder layouts.
# Run from the repo root:  sudo -v && sh scripts/check-policy-permissions.sh
# Uses throwaway folders under /tmp and removes them at the end.
set -u
HOOK="$PWD/.venv/bin/agentwatch-hook"
ME=$(id -un)
FAKE_HOME=$(mktemp -d /tmp/aw-home.XXXXXX)
mkdir -p "$FAKE_HOME/secrets" "$FAKE_HOME/code/app/.git"
POLICY='{"format":1,"revision":"perm-test","mode":"enforce","default":"allow","rules":[{"id":"protect-secrets","actions":["read"],"paths":["~/secrets/**"],"decision":"deny","message":""}]}'
PAYLOAD="{\"cwd\":\"$FAKE_HOME/code/app\",\"hook_event_name\":\"PreToolUse\",\"tool_name\":\"Read\",\"tool_input\":{\"file_path\":\"$FAKE_HOME/secrets/key\"}}"

check() { # $1 = layout name, $2 = folder mode
  DIR=$(mktemp -d /tmp/aw-state.XXXXXX)
  sudo chown root "$DIR"
  sudo chmod "$2" "$DIR"
  printf '%s' "$POLICY" | sudo tee "$DIR/policy.compiled.json" >/dev/null
  sudo chown root "$DIR/policy.compiled.json"
  sudo chmod 0644 "$DIR/policy.compiled.json"

  OUT=$(printf '%s' "$PAYLOAD" | HOME="$FAKE_HOME" AGENTWATCH_STATE_DIR="$DIR" "$HOOK" claude-code 2>&1)
  case "$OUT" in *'"deny"'*) READ="yes, blocked" ;; *) READ="NO: $OUT" ;; esac
  if [ -s "$DIR/events.jsonl" ]; then LOG="yes"; else LOG="no"; fi

  echo '{"format":1,"revision":"mine","mode":"monitor","default":"allow","rules":[]}' > "/tmp/aw-fake-policy.$$"
  if mv -f "/tmp/aw-fake-policy.$$" "$DIR/policy.compiled.json" 2>/dev/null; then SWAP="YES (hole)"; else SWAP="no"; fi
  rm -f "/tmp/aw-fake-policy.$$"

  echo "$1 (folder mode $2, policy owned by $(stat -c %U "$DIR/policy.compiled.json" 2>/dev/null || stat -f %Su "$DIR/policy.compiled.json"))"
  echo "  hook as $ME read the policy: $READ"
  echo "  hook as $ME wrote the log:   $LOG"
  echo "  $ME could replace the policy: $SWAP"
  sudo rm -rf "$DIR"
}

check "Plain shared folder" 0777
check "Sticky shared folder" 1777
rm -rf "$FAKE_HOME"
