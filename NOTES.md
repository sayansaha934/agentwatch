# Notes

Operating notes and trade-offs that people running AgentWatch should know. Design reasons live in [docs/adr](docs/adr/) and [docs/design](docs/design/).

## Plain HTTP between laptops and the server

HTTPS is recommended but not required. A first server must run from the README alone, and requiring a certificate and a TLS proxy on day one means nothing works if that step goes wrong.

- Plain HTTP works only when asked for: `agentwatch server run --allow-http` and `agentwatch enroll --allow-http`. Each start with the flag prints a warning.
- Over plain HTTP, anyone on the network path can read device keys and events, which include file paths and shell commands. With a device key they can upload fake events for that laptop.
- For anything beyond a trial, put the server behind a TLS proxy such as Caddy and enroll laptops with an `https://` URL. The README shows how.

Decided 2026-12-10 in the M3 design review.

## Event volume

Laptops send every hook decision, allowed ones included, so the server keeps a full record and a later preview ("what would this draft policy have blocked") has data.

These are estimates, not measurements:

- A developer working with Claude Code all day makes roughly 2,000 to 5,000 checked tool calls. Each Bash call can log several paths.
- 20 laptops at 5,000 events a day is about 100,000 events a day, or about 9 million in 90 days.
- At roughly 500 bytes a row plus indexes, that is in the region of 5 to 10 GB of SQLite for 90 days.

Until retention lands, the events table only grows. Watch the database size. Search speed is to be measured on 1 million generated events in the M3 event search PR, and these estimates replaced with real numbers.

## Next

Deferred in the M4 and M5 reviews on 2026-12-10. Laptops install from a clone with `sudo sh install.sh` and upgrade with `git pull` and the same command. The Fleet page tracks the builds each laptop reports.

- **Release on a git tag:** build the wheel, export the locked requirements, and attach them with `SHA256SUMS` to a GitHub Release.
- **Checksums and signing:** an `install.sh` attached to each release with the SHA-256 of what it downloads, then Sigstore signatures for self-update.
- **Automatic updates:** verify signed wheels, self-test each build in its own venv, switch versions atomically, and roll back if the daemon fails its health check. Keep the last two builds. Test an upgrade followed by a rollback from a broken build.
- **Managed rollout:** add named canary groups and show update results on the Fleet page.
- **Release history:** add `CHANGELOG.md` and semver tags.
- **One-line install:** `curl ... install.sh | sudo sh` from a release, with no clone.
- **Server in Docker:** a `Dockerfile` and a `docker-compose.yml` with a volume for the SQLite file.
- **macOS in CI:** the install test runs on Ubuntu only. macOS is tested by hand.
