# 0004. Server: FastAPI, SQLite, Jinja2 and htmx

- Status: Accepted
- Date: 2026-12-10

## Context

A platform engineer must run the server with little effort (scenario S1). The UI is forms, tables and search, used by a security lead (S2, S3).

## Decision

FastAPI with Uvicorn. SQLite through SQLAlchemy 2, with schema changes in Alembic migrations. Server-rendered Jinja2 pages with htmx, served by the same process. Installed with the `server` extra.

## Consequences

- One process, one data file, no frontend build step.
- SQLite fits a single server. Postgres support can come later through SQLAlchemy.
