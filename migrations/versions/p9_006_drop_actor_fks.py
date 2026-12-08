"""p9_006: drop the actor ForeignKeys from the append-only audit tables.

An audit row records what happened and is immutable. A ForeignKey with
``ON DELETE SET NULL`` rewrites those rows when the named user is deleted - an
UPDATE that the append-only contract forbids - and ``phi_audit_logs`` refused
the delete outright. The identifiers stay in the columns as historical facts,
as ``tests/test_audit_append_only.py`` documents.

Revision ID: p9_006_drop_actor_fks
Revises: p9_005_align_ondelete_semantics
"""

from alembic import op

revision = 'p9_006_drop_actor_fks'
down_revision = 'p9_005_align_ondelete_semantics'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint('fk_audit_trails_user_id', 'audit_trails', type_='foreignkey')
    op.drop_constraint('fk_phi_audit_logs_actor_id', 'phi_audit_logs', type_='foreignkey')


def downgrade():
    op.create_foreign_key(
        'fk_audit_trails_user_id', 'audit_trails', 'users', ['user_id'], ['id'], ondelete='SET NULL'
    )
    op.create_foreign_key(
        'fk_phi_audit_logs_actor_id', 'phi_audit_logs', 'users', ['actor_id'], ['id'], ondelete='SET NULL'
    )
