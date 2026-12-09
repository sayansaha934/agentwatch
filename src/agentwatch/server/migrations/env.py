"""Alembic environment. Runs on the connection `agentwatch.server.db.migrate` passes in."""

from alembic import context

from agentwatch.server.models import Base

connection = context.config.attributes["connection"]
context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
with context.begin_transaction():
    context.run_migrations()
