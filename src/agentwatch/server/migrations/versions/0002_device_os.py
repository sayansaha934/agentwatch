"""Add devices.os for the fleet page.

Agreed in the M5 review on 2026-12-10. The fleet page shows the OS reported
in a device's heartbeat. The nullable value stays with the device record.
Downgrade drops the column and keeps devices and their events.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("os", sa.String(64), nullable=True))


def downgrade() -> None:
    # Rebuilding devices would cascade-delete the events that reference it.
    op.drop_column("devices", "os")
