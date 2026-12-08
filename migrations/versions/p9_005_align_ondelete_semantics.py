"""p9_005: align ON DELETE semantics between the ORM and the database.

The relationship audit compared the ``ondelete`` declared on every ORM
ForeignKey with the action of its database constraint. Five differed:

  - lab_requests.visit_id and radiology_requests.visit_id: the ORM says
    SET NULL (keep the clinical request when its visit is deleted) while the
    DB cascaded - deleting a visit would have destroyed lab/radiology history.
  - departments.head_doctor_id: the ORM says SET NULL, the DB refused the
    user delete.

The two platform_tenant_assumptions columns keep the DB's SET NULL; the ORM
now declares it explicitly instead of leaving it implicit.

Revision ID: p9_005_align_ondelete_semantics
Revises: p9_004_repair_relationship_constraints
"""

from alembic import op

revision = 'p9_005_align_ondelete_semantics'
down_revision = 'p9_004_repair_relationship_constraints'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint('lab_requests_visit_id_fkey', 'lab_requests', type_='foreignkey')
    op.create_foreign_key(
        'lab_requests_visit_id_fkey',
        'lab_requests',
        'visits',
        ['visit_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.drop_constraint(
        'radiology_requests_visit_id_fkey', 'radiology_requests', type_='foreignkey'
    )
    op.create_foreign_key(
        'radiology_requests_visit_id_fkey',
        'radiology_requests',
        'visits',
        ['visit_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.drop_constraint('fk_departments_head_doctor_id', 'departments', type_='foreignkey')
    op.create_foreign_key(
        'fk_departments_head_doctor_id',
        'departments',
        'users',
        ['head_doctor_id'],
        ['id'],
        ondelete='SET NULL',
    )


def downgrade():
    op.drop_constraint('fk_departments_head_doctor_id', 'departments', type_='foreignkey')
    op.create_foreign_key(
        'fk_departments_head_doctor_id',
        'departments',
        'users',
        ['head_doctor_id'],
        ['id'],
    )
    op.drop_constraint(
        'radiology_requests_visit_id_fkey', 'radiology_requests', type_='foreignkey'
    )
    op.create_foreign_key(
        'radiology_requests_visit_id_fkey',
        'radiology_requests',
        'visits',
        ['visit_id'],
        ['id'],
        ondelete='CASCADE',
    )
    op.drop_constraint('lab_requests_visit_id_fkey', 'lab_requests', type_='foreignkey')
    op.create_foreign_key(
        'lab_requests_visit_id_fkey',
        'lab_requests',
        'visits',
        ['visit_id'],
        ['id'],
        ondelete='CASCADE',
    )
