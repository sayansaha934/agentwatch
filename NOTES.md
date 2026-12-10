# Notes

What I built for v0.1.0, what I left out, and where it is weak. The reasons behind each decision are in [docs/adr](docs/adr/).

A first version was generated in one agent run; I discarded it and rebuilt milestone by milestone.

## What I chose and why

- **A hook in Claude Code's managed settings.** Claude Code asks AgentWatch before each file, search and shell tool call. The managed settings file is owned by root, so a developer can't remove the hook from their own settings.
- **A hook that imports only the standard library.** The agent starts the hook as a new process on every tool call. It reads a compiled JSON policy and never loads YAML or an HTTP client, so the developer waits about 30 ms. The p99 was 33 to 43 ms against a 50 ms budget, measured in [docs/performance.md](docs/performance.md).
- **The laptop decides on its own.** The hook never calls the server. If the server is down, the last policy still applies and events wait in a local log until the daemon can send them.
- **Rules in YAML, first match wins, starting in monitor mode.** A security lead can read and edit the rules in the web console. The console checks a policy before saving it and keeps every version, with who changed it and why. The shipped policy starts in `monitor` mode, so a new install logs but blocks nothing until someone switches it to `enforce`.
- **One self-hosted server: FastAPI, SQLite and server-rendered pages.** Nothing to build on the front end and no separate database to run. One process serves the console and the laptop API.
- **Install from a clone, not a release.** `install.sh` installs the locked dependencies with hashes into a root-owned folder, with its own Python. Upgrading means `git pull` and running the script again. The Fleet page shows each laptop's build, so a rollout is visible.
- **Every decision is logged, allowed ones too.** Investigating a block needs to show what happened around it. Each block message carries an event id that finds the full record in one search.

## What I left out

Several ADRs describe this fuller design: update self-tests and rollback (0002), adapters registered through `entry_points` (0006), and Sigstore-signed releases (0007). v0.1.0 doesn't have them yet.

### Next

The M4 and M5 reviews deferred these on 2026-12-10.

- **Releases built from git tags:** build the wheel, export the locked requirements, and attach both, with a `SHA256SUMS` file, to a GitHub Release.
- **Checksums and signing:** attach to each release an `install.sh` that contains the SHA-256 of everything it downloads, then sign builds with Sigstore so self-update can check them.
- **Automatic updates:** verify signed wheels, self-test each build in its own venv, switch versions atomically, and roll back if the daemon fails its health check. Keep the last two builds. Test an upgrade, then a rollback from a broken build.
- **Managed rollout:** named canary groups, and update results on the Fleet page.
- **Release history:** semver tags. `CHANGELOG.md` starts with v0.1.0.
- **One-line install:** `curl ... install.sh | sudo sh` from a release, with no clone.
- **Server in Docker:** a `Dockerfile` and a `docker-compose.yml` with a volume for the SQLite file.
- **macOS in CI:** the install test runs only on Ubuntu.
- **Event retention:** the events table only grows.

## What I would not trust yet

- **The shell gap.** For Bash calls, AgentWatch reads file paths out of the command text. It catches `cat ~/.ssh/id_rsa`, `> .env` and `rm -rf dir`, but misses paths built at run time (`cat $(find ~ -name id_rsa)`) and files that a script or program opens itself. Blocking these needs an OS sandbox (planned as M6).
- **Anyone with sudo can uninstall it.** A developer with admin rights can run `install.sh --uninstall`, edit the managed settings, or stop the daemon. `agentwatch doctor` and the Fleet page's **silent** status show it afterwards, but nothing prevents it. Fleets that need tamper resistance should push the managed settings through MDM.
- **The macOS install is tested only by hand.** CI runs the full install, upgrade and uninstall test on a clean Ubuntu machine. On macOS, I ran it by hand on one Mac.
- **Not load-tested.** These are estimates, not measurements: a developer working with Claude Code all day makes about 2,000 to 5,000 checked tool calls. At 5,000 a day, 20 laptops send about 100,000 events a day, roughly 9 million in 90 days and 5 to 10 GB of SQLite. Nobody has measured search speed or upload throughput at that size. Watch the database size.
- **Plain HTTP is a real risk.** `--allow-http` makes the first trial easy, and both the server and the laptops print a warning when it's on. Over plain HTTP, anyone on the network path can read device keys and events, which include file paths and shell commands. With a stolen device key, they can upload fake events for that laptop. For anything beyond a trial, use HTTPS through a proxy such as Caddy, as the README shows.

## Time spent

About 4 hours of active work, on 2026-12-10 (IST). This is measured from the build session's own log: the time between messages, counting only gaps under 15 minutes. It does not include work outside that session, such as finishing M5 (#10) and reviewing and merging PRs.

| Part | Hours | When (IST) |
| --- | --- | --- |
| Design and plan, repository setup (M0) | 0.4 | 03:03 to 03:28 |
| Policy engine and hook (M1, M2) | 0.9 | 03:28 to 04:23 |
| Server, daemon and event search (M3) | 0.8 | 04:25 to 05:12 |
| Install, doctor and fleet (M4, M5) | 0.5 | 05:14 to 05:43 |
| Docs, README and testing as an end user | 1.2 | 08:18 to 09:30 |
| **Total** | **3.9** | 6.5 hours from start to end, with breaks |
