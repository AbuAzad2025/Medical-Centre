"""s5_002: richer unified booking intake.

Adds the fields required by the shared booking form (national id already
existed): WhatsApp number, age, reason for the visit and an explicit
registered/guest flag. ``ADD COLUMN IF NOT EXISTS`` keeps this safe on
installations where bootstrap already created the columns.

Revision: s5_002_booking_intake_fields
Revises: s5_001_whatsapp_phone_text
"""

from alembic import op

revision = 's5_002_booking_intake_fields'
down_revision = 's5_001_whatsapp_phone_text'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('ALTER TABLE online_bookings ADD COLUMN IF NOT EXISTS whatsapp TEXT')
    op.execute('ALTER TABLE online_bookings ADD COLUMN IF NOT EXISTS age INTEGER')
    op.execute('ALTER TABLE online_bookings ADD COLUMN IF NOT EXISTS reason TEXT')
    op.execute(
        'ALTER TABLE online_bookings ADD COLUMN IF NOT EXISTS is_registered BOOLEAN '
        'DEFAULT FALSE'
    )
    op.execute(
        'UPDATE online_bookings SET is_registered = TRUE WHERE patient_id IS NOT NULL'
    )
    op.execute(
        'CREATE INDEX IF NOT EXISTS ix_online_bookings_is_registered '
        'ON online_bookings (is_registered)'
    )


def downgrade() -> None:
    op.execute('DROP INDEX IF EXISTS ix_online_bookings_is_registered')
    op.execute('ALTER TABLE online_bookings DROP COLUMN IF EXISTS is_registered')
    op.execute('ALTER TABLE online_bookings DROP COLUMN IF EXISTS reason')
    op.execute('ALTER TABLE online_bookings DROP COLUMN IF EXISTS age')
    op.execute('ALTER TABLE online_bookings DROP COLUMN IF EXISTS whatsapp')
