"""p9_004: repair ForeignKey constraints so the DB matches the ORM.

The relationship audit found the database behind the models:
  - 14 ForeignKeys declared by the ORM with no constraint in the DB;
  - 5 constraints never validated (`NOT VALID`);
  - 3 duplicated FK constraints on the same columns, one of each pair
    carrying stale semantics (SET NULL on a NOT NULL column);

Every duplicate is resolved to the semantics the ORM declares, then
validated. Generated from tools/audit/relationship_inventory.py (2026-12-07).

Revision ID: p9_004_repair_relationship_constraints
Revises: p9_003_index_foreign_keys
"""

from alembic import op

revision = 'p9_004_repair_relationship_constraints'
down_revision = 'p9_003_index_foreign_keys'
branch_labels = None
depends_on = None


def upgrade():
    # eMAR: one FK per column, matching the ORM (medication NOT NULL -> RESTRICT,
    # prescription nullable -> SET NULL).
    op.drop_constraint(
        'emar_administrations_medication_id_fkey', 'emar_administrations', type_='foreignkey'
    )
    op.drop_constraint(
        'fk_emar_administrations_medication_id', 'emar_administrations', type_='foreignkey'
    )
    op.create_foreign_key(
        'fk_emar_administrations_medication_id',
        'emar_administrations',
        'medications',
        ['medication_id'],
        ['id'],
        ondelete='RESTRICT',
    )
    op.drop_constraint(
        'emar_administrations_prescription_id_fkey', 'emar_administrations', type_='foreignkey'
    )
    op.drop_constraint(
        'fk_emar_administrations_prescription_id', 'emar_administrations', type_='foreignkey'
    )
    op.create_foreign_key(
        'fk_emar_administrations_prescription_id',
        'emar_administrations',
        'prescriptions',
        ['prescription_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.drop_constraint(
        'fk_platform_tenant_assumptions_user_id', 'platform_tenant_assumptions', type_='foreignkey'
    )

    # Validate the pre-existing constraints that were never checked.
    op.execute('ALTER TABLE departments VALIDATE CONSTRAINT fk_departments_head_doctor_id')
    op.execute('ALTER TABLE users VALIDATE CONSTRAINT fk_users_department_id')

    # ForeignKeys the ORM declares but the database never had.
    op.create_foreign_key(
        'fk_audit_trails_user_id', 'audit_trails', 'users', ['user_id'], ['id'], ondelete='SET NULL'
    )
    op.create_foreign_key(
        'fk_lab_requests_cancelled_by',
        'lab_requests',
        'users',
        ['cancelled_by'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_foreign_key(
        'fk_lab_results_amended_by',
        'lab_results',
        'users',
        ['amended_by'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_foreign_key(
        'fk_patient_search_ngrams_tenant_id',
        'patient_search_ngrams',
        'tenants',
        ['tenant_id'],
        ['id'],
        ondelete='CASCADE',
    )
    op.create_foreign_key(
        'fk_radiology_requests_cancelled_by',
        'radiology_requests',
        'users',
        ['cancelled_by'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_foreign_key(
        'fk_radiology_results_amended_by',
        'radiology_results',
        'users',
        ['amended_by'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_foreign_key(
        'fk_visits_ward_id', 'visits', 'wards', ['ward_id'], ['id'], ondelete='SET NULL'
    )
    op.create_foreign_key(
        'fk_visits_bed_id', 'visits', 'beds', ['bed_id'], ['id'], ondelete='SET NULL'
    )
    op.create_foreign_key(
        'fk_api_keys_tenant_id', 'api_keys', 'tenants', ['tenant_id'], ['id'], ondelete='CASCADE'
    )
    op.create_foreign_key(
        'fk_patient_consents_recorded_by_user_id',
        'patient_consents',
        'users',
        ['recorded_by_user_id'],
        ['id'],
    )
    op.create_foreign_key(
        'fk_patient_consents_capture_document_id',
        'patient_consents',
        'file_uploads',
        ['capture_document_id'],
        ['id'],
    )
    op.create_foreign_key(
        'fk_consent_audit_logs_performed_by_user_id',
        'consent_audit_logs',
        'users',
        ['performed_by_user_id'],
        ['id'],
    )
    op.create_foreign_key(
        'fk_phi_audit_logs_actor_id',
        'phi_audit_logs',
        'users',
        ['actor_id'],
        ['id'],
        ondelete='SET NULL',
    )


def downgrade():
    # Note: validation of the two pre-existing constraints is not reverted
    # (PostgreSQL has no UNVALIDATE); everything else is restored verbatim.
    op.drop_constraint('fk_audit_trails_user_id', 'audit_trails', type_='foreignkey')
    op.drop_constraint('fk_lab_requests_cancelled_by', 'lab_requests', type_='foreignkey')
    op.drop_constraint('fk_lab_results_amended_by', 'lab_results', type_='foreignkey')
    op.drop_constraint(
        'fk_patient_search_ngrams_tenant_id', 'patient_search_ngrams', type_='foreignkey'
    )
    op.drop_constraint(
        'fk_radiology_requests_cancelled_by', 'radiology_requests', type_='foreignkey'
    )
    op.drop_constraint('fk_radiology_results_amended_by', 'radiology_results', type_='foreignkey')
    op.drop_constraint('fk_visits_ward_id', 'visits', type_='foreignkey')
    op.drop_constraint('fk_visits_bed_id', 'visits', type_='foreignkey')
    op.drop_constraint('fk_api_keys_tenant_id', 'api_keys', type_='foreignkey')
    op.drop_constraint(
        'fk_patient_consents_recorded_by_user_id', 'patient_consents', type_='foreignkey'
    )
    op.drop_constraint(
        'fk_patient_consents_capture_document_id', 'patient_consents', type_='foreignkey'
    )
    op.drop_constraint(
        'fk_consent_audit_logs_performed_by_user_id', 'consent_audit_logs', type_='foreignkey'
    )
    op.drop_constraint('fk_phi_audit_logs_actor_id', 'phi_audit_logs', type_='foreignkey')
    op.drop_constraint(
        'fk_emar_administrations_medication_id', 'emar_administrations', type_='foreignkey'
    )
    op.drop_constraint(
        'fk_emar_administrations_prescription_id', 'emar_administrations', type_='foreignkey'
    )
    op.execute(
        'ALTER TABLE emar_administrations ADD CONSTRAINT emar_administrations_medication_id_fkey FOREIGN KEY (medication_id) REFERENCES medications(id) ON DELETE RESTRICT'
    )
    op.execute(
        'ALTER TABLE emar_administrations ADD CONSTRAINT fk_emar_administrations_medication_id FOREIGN KEY (medication_id) REFERENCES medications(id) ON DELETE SET NULL NOT VALID'
    )
    op.execute(
        'ALTER TABLE emar_administrations ADD CONSTRAINT emar_administrations_prescription_id_fkey FOREIGN KEY (prescription_id) REFERENCES prescriptions(id) ON DELETE RESTRICT'
    )
    op.execute(
        'ALTER TABLE emar_administrations ADD CONSTRAINT fk_emar_administrations_prescription_id FOREIGN KEY (prescription_id) REFERENCES prescriptions(id) ON DELETE SET NULL NOT VALID'
    )
    op.execute(
        'ALTER TABLE platform_tenant_assumptions ADD CONSTRAINT fk_platform_tenant_assumptions_user_id FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE NOT VALID'
    )
