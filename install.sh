#!/bin/sh
# Install AgentWatch on this laptop from this cloned repository.
#
#   sudo AGENTWATCH_ENROLL_SECRET=... sh install.sh --server https://agentwatch.example.com
#   sudo sh install.sh --uninstall
#
# To upgrade: git pull, then run it again. Running it twice is safe.
#
# What it does, as root:
#   1. Builds a venv in /opt/agentwatch/versions/<version> with a uv-managed
#      Python, the dependencies locked in uv.lock (hash-checked), and this checkout.
#   2. Points /opt/agentwatch/current at it and links /usr/local/bin/agentwatch.
#   3. Enrolls the laptop, unless it already is.
#   4. Installs the Claude Code hook in the managed settings file.
#   5. Fetches the policy once, then starts the daemon as a launchd job (macOS)
#      or systemd service (Linux), and runs `agentwatch doctor`.
#
# Options:
#   --server URL     control server to enroll with (needed only the first time)
#   --allow-http     allow a plain http:// server URL (prints a warning)
#   --uv PATH        uv to use, if sudo can't find it
#   --uninstall      stop the daemon, remove the hook, and delete everything installed
set -eu
umask 022

PREFIX=/opt/agentwatch
PYTHON_VERSION=3.12
LINK=/usr/local/bin/agentwatch
LABEL_ID=dev.agentwatch.daemon
PLIST=/Library/LaunchDaemons/$LABEL_ID.plist
UNIT=/etc/systemd/system/agentwatch.service
MAC_LOG_DIR=/Library/Logs/AgentWatch

say() { printf '%s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

SERVER=""
ALLOW_HTTP=""
UV=""
UNINSTALL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --server) [ $# -ge 2 ] || die "--server needs a URL"; SERVER=$2; shift 2 ;;
    --allow-http) ALLOW_HTTP=--allow-http; shift ;;
    --uv) [ $# -ge 2 ] || die "--uv needs a path"; UV=$2; shift 2 ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "run it with sudo: sudo sh install.sh $*"

case "$(uname -s)" in
  Darwin) OS=macos; STATE="/Library/Application Support/AgentWatch" ;;
  Linux)
    OS=linux; STATE=/var/lib/agentwatch
    command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ] \
      || die "this Linux system doesn't run systemd, which the daemon needs"
    ;;
  *) die "only macOS and Linux are supported" ;;
esac

stop_service() {
  if [ "$OS" = macos ]; then
    launchctl bootout "system/$LABEL_ID" >/dev/null 2>&1 || true
  elif [ -f "$UNIT" ]; then
    systemctl stop agentwatch >/dev/null 2>&1 || true
  fi
}

start_service() {
  if [ "$OS" = macos ]; then
    mkdir -p "$MAC_LOG_DIR"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL_ID</string>
  <key>ProgramArguments</key>
  <array><string>$PREFIX/current/bin/agentwatch</string><string>daemon</string></array>
  <key>EnvironmentVariables</key><dict><key>PYTHONUNBUFFERED</key><string>1</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$MAC_LOG_DIR/daemon.log</string>
  <key>StandardErrorPath</key><string>$MAC_LOG_DIR/daemon.log</string>
</dict>
</plist>
EOF
    chown root:wheel "$PLIST"
    chmod 0644 "$PLIST"
    launchctl enable "system/$LABEL_ID" >/dev/null 2>&1 || true
    # bootout finishes in the background; retry until the old job is gone.
    tries=0
    until launchctl bootstrap system "$PLIST" 2>/dev/null; do
      tries=$((tries + 1))
      [ "$tries" -lt 10 ] || die "launchctl could not load $PLIST"
      sleep 1
    done
    say "Daemon started (launchd job $LABEL_ID, log $MAC_LOG_DIR/daemon.log)."
  else
    cat > "$UNIT" <<EOF
[Unit]
Description=AgentWatch daemon: keeps the policy current and ships events
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=$PREFIX/current/bin/agentwatch daemon
Environment=PYTHONUNBUFFERED=1
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
    chmod 0644 "$UNIT"
    systemctl daemon-reload
    systemctl enable --quiet agentwatch
    systemctl restart agentwatch
    say "Daemon started (systemd service agentwatch, log: journalctl -u agentwatch)."
  fi
}

if [ -n "$UNINSTALL" ]; then
  stop_service
  if [ "$OS" = macos ]; then
    rm -f "$PLIST"
    rm -rf "$MAC_LOG_DIR"
  elif [ -f "$UNIT" ]; then
    systemctl disable --quiet agentwatch >/dev/null 2>&1 || true
    rm -f "$UNIT"
    systemctl daemon-reload
  fi
  if [ -x "$PREFIX/current/bin/agentwatch" ]; then
    "$PREFIX/current/bin/agentwatch" hook uninstall
  else
    say "No AgentWatch program in $PREFIX; if Claude Code's managed settings still hold the hook, remove it by hand."
  fi
  case "$(readlink "$LINK" 2>/dev/null || true)" in "$PREFIX"/*) rm -f "$LINK" ;; esac
  rm -rf "$PREFIX" "$STATE"
  say "AgentWatch removed. Events not yet sent to the server are gone; the server keeps the rest."
  exit 0
fi

# ---- Install ----

REPO=$(cd "$(dirname "$0")" && pwd)
[ -f "$REPO/pyproject.toml" ] && [ -f "$REPO/uv.lock" ] && [ -d "$REPO/src/agentwatch" ] \
  || die "run install.sh from the AgentWatch repository it came with"

# sudo resets PATH, so also look where uv's own installer and Homebrew put it.
if [ -z "$UV" ]; then
  USER_HOME=""
  case "${SUDO_USER:-}" in
    ""|*[!A-Za-z0-9._-]*) ;;
    *) USER_HOME=$(eval "printf '%s' ~$SUDO_USER") ;; # SUDO_USER checked above: name characters only
  esac
  for candidate in "$(command -v uv 2>/dev/null || true)" "$USER_HOME/.local/bin/uv" \
      "$USER_HOME/.cargo/bin/uv" /opt/homebrew/bin/uv /usr/local/bin/uv; do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then UV=$candidate; break; fi
  done
fi
[ -n "$UV" ] && [ -x "$UV" ] \
  || die "uv not found. Install it (https://docs.astral.sh/uv/), or pass --uv /path/to/uv"

# Version: the package version plus the commit, so each git pull gets its own folder.
VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$REPO/src/agentwatch/__init__.py")
[ -n "$VERSION" ] || die "can't read the version from src/agentwatch/__init__.py"
GIT="git -c safe.directory=$REPO -C $REPO"
if command -v git >/dev/null 2>&1 && $GIT rev-parse --git-dir >/dev/null 2>&1; then
  VERSION="$VERSION-$($GIT rev-parse --short HEAD)"
  if [ -n "$($GIT status --porcelain --untracked-files=no)" ]; then VERSION="$VERSION-dirty"; fi
fi
TARGET=$PREFIX/versions/$VERSION

mkdir -p "$PREFIX/versions"
chmod 0755 "$PREFIX" "$PREFIX/versions"
export UV_PYTHON_INSTALL_DIR="$PREFIX/python"

if [ -f "$TARGET/.complete" ] && [ "${VERSION%-dirty}" = "$VERSION" ]; then
  say "AgentWatch $VERSION is already built."
else
  say "Building AgentWatch $VERSION in $TARGET ..."
  rm -rf "$TARGET"
  WORK=$(mktemp -d)
  trap 'rm -rf "$WORK"' EXIT
  "$UV" export --quiet --directory "$REPO" --frozen --no-dev --no-emit-project \
    --format requirements-txt --output-file "$WORK/requirements.txt"
  "$UV" venv --quiet --python "$PYTHON_VERSION" --python-preference only-managed "$TARGET"
  "$UV" pip install --quiet --python "$TARGET/bin/python" --require-hashes -r "$WORK/requirements.txt"
  "$UV" pip install --quiet --python "$TARGET/bin/python" --no-deps "$REPO"
  "$TARGET/bin/agentwatch" --help >/dev/null || die "the new build doesn't start; $TARGET left for inspection"
  touch "$TARGET/.complete"
fi

stop_service

PREVIOUS=$(readlink "$PREFIX/current" 2>/dev/null || true)
ln -sfn "versions/$VERSION" "$PREFIX/current"
# Keep the version just replaced, for going back by hand; delete older ones.
for dir in "$PREFIX"/versions/*; do
  name=versions/$(basename "$dir")
  if [ "$name" != "versions/$VERSION" ] && [ "$name" != "$PREVIOUS" ]; then rm -rf "$dir"; fi
done

mkdir -p "$(dirname "$LINK")"
if [ -e "$LINK" ] && [ ! -L "$LINK" ]; then
  say "Leaving $LINK alone: it isn't a link made by this script. Use $PREFIX/current/bin/agentwatch."
else
  ln -sfn "$PREFIX/current/bin/agentwatch" "$LINK"
fi

BIN=$PREFIX/current/bin/agentwatch
if [ -f "$STATE/device.json" ]; then
  say "Already enrolled; keeping this laptop's device id."
else
  [ -n "$SERVER" ] || die "this laptop isn't enrolled yet; pass --server URL"
  # shellcheck disable=SC2086  # ALLOW_HTTP is empty or one flag
  "$BIN" enroll --server "$SERVER" $ALLOW_HTTP
fi

"$BIN" hook install --command "$PREFIX/current/bin/agentwatch-hook"
"$BIN" daemon --once
start_service
say "AgentWatch $VERSION installed. Checking it:"
"$BIN" doctor || say "Some checks failed; each one prints its fix above."
