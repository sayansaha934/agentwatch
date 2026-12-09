# 0007. Apache-2.0 license, Sigstore-signed releases

- Status: Accepted
- Date: 2026-12-10

## Context

Security teams will run this on every developer laptop, so they need to trust both the license and the release files.

## Decision

Apache-2.0. Releases are built by GitHub Actions from tags on `main` and signed with Sigstore. The installer and self-update verify signatures before installing.

## Consequences

- Fork pull requests never reach the release workflow.
- Laptops reject any wheel without a valid signature from this repository's release workflow.
