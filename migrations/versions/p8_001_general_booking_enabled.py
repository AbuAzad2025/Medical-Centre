"""p8_001: add general_booking_enabled to tenants.

Revision: p8_001_booking_general_enabled
Revises: s5_002_booking_intake_fields
"""

from alembic import op

revision = 'p8_001_booking_general_enabled'
down_revision = 's5_002_booking_intake_fields'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # IF NOT EXISTS: some installs already carry the column from an earlier
    # one-off script while still stamped before this revision.
    op.execute(
        'ALTER TABLE tenants ADD COLUMN IF NOT EXISTS '
        'general_booking_enabled BOOLEAN NOT NULL DEFAULT FALSE'
    )


def downgrade() -> None:
    op.execute('ALTER TABLE tenants DROP COLUMN IF EXISTS general_booking_enabled')
