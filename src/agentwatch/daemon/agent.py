"""Laptop daemon: enroll once, then keep the policy fresh, ship events and send heartbeats.

Runs as root (docs/design/M3-control-server.md, "Laptop"). Files it owns in the
state folder:

- `device.json` (0600): server URL, device id and key, whether plain HTTP is allowed.
- `policy.compiled.json` (0644): written through a temporary file and a rename,
  so the hook never reads half a policy.
- `ship.position` (0600): how far into the event log has been sent.
- `daemon.status` (0644): when each task last worked and its last error, for
  `agentwatch doctor`, which runs as the developer and can't read `device.json`.

The folder itself is set to mode 1777 at enrollment: the hook, running as the
developer, must create its log there, and the sticky bit stops it from replacing
files it doesn't own, such as the policy.
"""

import json
import os
import platform
import pwd
import socket
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from agentwatch import __version__
from agentwatch.core import eventlog
from agentwatch.core.policy import Policy

DEVICE_FILE = "device.json"
POSITION_FILE = "ship.position"
STATUS_FILE = "daemon.status"
POLICY_INTERVAL = 30.0
EVENTS_INTERVAL = 5.0
HEARTBEAT_INTERVAL = 60.0
BATCH_SIZE = 500
TIMEOUT = 10.0

HTTP_WARNING = (
    "WARNING: this laptop talks to the AgentWatch server over plain HTTP. "
    "The device key and events travel unencrypted."
)


class EnrollError(Exception):
    """Enrollment or its saved configuration is missing or wrong. The message says how to fix it."""


@dataclass(frozen=True)
class DeviceConfig:
    server: str
    device_id: str
    device_key: str
    allow_http: bool


def check_server_url(url: str, *, allow_http: bool) -> str:
    """Return the URL without a trailing slash, or raise EnrollError if it isn't allowed."""
    parts = urlsplit(url.strip())
    if parts.scheme == "https" and parts.netloc:
        return url.strip().rstrip("/")
    if parts.scheme == "http" and parts.netloc:
        if allow_http:
            return url.strip().rstrip("/")
        raise EnrollError(
            f"{url} uses plain HTTP, so the device key would travel unencrypted. "
            "Use an https:// URL, or pass --allow-http for a trial."
        )
    raise EnrollError(f"{url!r} is not a server URL; expected https://host[:port]")


def _write_private(path: str, text: str, mode: int) -> None:
    """Write through a temporary file in the same folder, then rename over `path`."""
    folder = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".agentwatch-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def installed_version(prefix: str = sys.prefix) -> str:
    """The install label, such as 0.0.1-abc1234, when running from install.sh's
    /opt/agentwatch/versions/<label>; otherwise the package version."""
    real = os.path.realpath(prefix)
    if os.path.basename(os.path.dirname(real)) == "versions":
        return os.path.basename(real)
    return __version__


def os_name(system: str = sys.platform, os_release: str = "/etc/os-release") -> str:
    """A readable OS name for the fleet page, such as "macOS 15.2" or "Ubuntu 24.04.1 LTS"."""
    if system == "darwin":
        return f"macOS {platform.mac_ver()[0]}".strip()
    try:
        with open(os_release, encoding="utf-8") as fh:
            for line in fh:
                key, _, value = line.strip().partition("=")
                if key == "PRETTY_NAME" and value:
                    return value.strip('"')[:64]
    except OSError:
        pass
    return f"{platform.system() or 'Linux'} {platform.release()}".strip()[:64]


def _os_user() -> str:
    """The person using this laptop: the sudo caller when run with sudo, else the current user."""
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        return sudo_user
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return os.environ.get("USER", "")


def enroll(
    server: str, secret: str, *, allow_http: bool, state_dir: str, client: httpx.Client | None = None
) -> DeviceConfig:
    """Swap the enrollment secret for a device key and save it in the state folder."""
    url = check_server_url(server, allow_http=allow_http)
    client = client or httpx.Client(base_url=url, timeout=TIMEOUT)
    body = {
        "secret": secret,
        "hostname": socket.gethostname(),
        "os_user": _os_user(),
        "agent_version": installed_version(),
    }
    try:
        response = client.post("/api/v1/enroll", json=body)
    except httpx.HTTPError as exc:
        raise EnrollError(f"Could not reach {url}: {exc}") from None
    if response.status_code == 403:
        raise EnrollError(response.json().get("detail", "Enrollment refused"))
    response.raise_for_status()
    data = response.json()
    config = DeviceConfig(url, data["device_id"], data["device_key"], allow_http)

    os.makedirs(state_dir, exist_ok=True)
    _write_private(os.path.join(state_dir, DEVICE_FILE), json.dumps(asdict(config), indent=2), 0o600)
    os.chmod(state_dir, 0o1777)  # noqa: S103 - sticky: the hook writes its log here, see module docstring
    return config


def load_config(state_dir: str) -> DeviceConfig:
    path = os.path.join(state_dir, DEVICE_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return DeviceConfig(
            server=str(data["server"]),
            device_id=str(data["device_id"]),
            device_key=str(data["device_key"]),
            allow_http=bool(data.get("allow_http", False)),
        )
    except FileNotFoundError:
        raise EnrollError(
            f"This laptop is not enrolled ({path} is missing). Run: agentwatch enroll"
        ) from None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EnrollError(f"{path} is unreadable ({exc}). Run agentwatch enroll again.") from None


def client_for(config: DeviceConfig) -> httpx.Client:
    url = check_server_url(config.server, allow_http=config.allow_http)
    return httpx.Client(
        base_url=url, timeout=TIMEOUT, headers={"Authorization": f"Bearer {config.device_key}"}
    )


class Agent:
    """One laptop's link to the server. Each method does one round trip and raises on failure."""

    def __init__(self, config: DeviceConfig, state_dir: str, client: httpx.Client) -> None:
        self.config = config
        self.state_dir = state_dir
        self.client = client
        self.position_path = os.path.join(state_dir, POSITION_FILE)
        self.last_ok: dict[str, str] = {}
        self.errors: dict[str, str] = {}
        # Read once: after an upgrade switches `current`, this process still runs the old build.
        self.version = installed_version()

    def write_status(self) -> None:
        status = {
            "server": self.config.server,
            "updated_at": datetime.now(UTC).isoformat(),
            "last_ok": self.last_ok,
            "errors": self.errors,
        }
        _write_private(os.path.join(self.state_dir, STATUS_FILE), json.dumps(status, indent=2), 0o644)

    def _policy_revision(self) -> str | None:
        try:
            with open(eventlog.policy_path(self.state_dir), encoding="utf-8") as fh:
                return str(json.load(fh)["revision"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def sync_policy(self) -> bool:
        """Fetch the policy if it changed. Returns True when a new one was written."""
        revision = self._policy_revision()
        headers = {"If-None-Match": f'"v{revision}"'} if revision else {}
        response = self.client.get("/api/v1/policy", headers=headers)
        if response.status_code in (304, 404):
            return False
        response.raise_for_status()
        data = response.json()
        Policy.from_dict(data)  # refuse a policy the hook couldn't load; keep the old one
        _write_private(eventlog.policy_path(self.state_dir), json.dumps(data, indent=2), 0o644)
        return True

    def ship_events(self) -> int:
        """Send every log line not sent yet, in batches. Returns how many events were sent."""
        position = eventlog.load_position(self.position_path)
        sent = 0
        while True:
            events, next_position = eventlog.read_from(position, self.state_dir, limit=BATCH_SIZE)
            if events:
                body = {"events": [json.loads(e.to_json_line()) for e in events]}
                self.client.post("/api/v1/events", json=body).raise_for_status()
                sent += len(events)
            if next_position is not None and next_position != position:
                eventlog.save_position(next_position, self.position_path)
                os.chmod(self.position_path, 0o600)
                position = next_position
            if len(events) < BATCH_SIZE:
                return sent

    def heartbeat(self) -> None:
        body = {"agent_version": self.version, "policy_revision": self._policy_revision(), "os": os_name()}
        self.client.post("/api/v1/heartbeat", json=body).raise_for_status()

    def run(
        self,
        *,
        once: bool = False,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Loop forever (or one pass with `once`). Failures are reported and retried next tick."""
        tasks: list[tuple[str, float, Callable[[], object]]] = [
            ("policy", POLICY_INTERVAL, self.sync_policy),
            ("events", EVENTS_INTERVAL, self.ship_events),
            ("heartbeat", HEARTBEAT_INTERVAL, self.heartbeat),
        ]
        due = dict.fromkeys((name for name, _, _ in tasks), 0.0)
        while True:
            now = clock()
            for name, interval, task in tasks:
                if now < due[name]:
                    continue
                due[name] = now + interval
                try:
                    task()
                except (httpx.HTTPError, OSError, ValueError) as exc:
                    sys.stderr.write(f"agentwatch daemon: {name} failed: {exc}\n")
                    self.errors[name] = str(exc) or type(exc).__name__
                else:
                    self.last_ok[name] = datetime.now(UTC).isoformat()
                    self.errors.pop(name, None)
            try:
                self.write_status()
            except OSError as exc:
                sys.stderr.write(f"agentwatch daemon: could not write {STATUS_FILE}: {exc}\n")
            if once:
                return
            sleep(max(0.5, min(due.values()) - clock()))
