"""p9_003: index foreign-key columns that had no leading index.

A ForeignKey column without a leading index makes every parent-side
lookup (joins and ON DELETE / ON UPDATE checks) scan the child table.
The ORM now declares these indexes too (index=True on the columns).
Generated from tools/audit/relationship_inventory.py (2026-12-07).

Revision ID: p9_003_index_foreign_keys
Revises: p9_002_drop_snomed_tables
"""

from alembic import op

revision = 'p9_003_index_foreign_keys'
down_revision = 'p9_002_drop_snomed_tables'
branch_labels = None
depends_on = None

#: (index name, table, column)
FK_INDEXES = (
    ('ix_tenants_plan_id', 'tenants', 'plan_id'),
    ('ix_tenant_subscription_history_performed_by', 'tenant_subscription_history', 'performed_by'),
    ('ix_support_tickets_assigned_to', 'support_tickets', 'assigned_to'),
    ('ix_support_tickets_created_by', 'support_tickets', 'created_by'),
    ('ix_platform_audit_logs_user_id', 'platform_audit_logs', 'user_id'),
    ('ix_platform_tenant_assumptions_assumed_by', 'platform_tenant_assumptions', 'assumed_by'),
    ('ix_platform_tenant_assumptions_revoked_by', 'platform_tenant_assumptions', 'revoked_by'),
    ('ix_tenant_modules_activated_by', 'tenant_modules', 'activated_by'),
    ('ix_entitlement_grants_revoked_by_user_id', 'entitlement_grants', 'revoked_by_user_id'),
    ('ix_entitlement_grants_granted_by_user_id', 'entitlement_grants', 'granted_by_user_id'),
    ('ix_stock_movements_performed_by', 'stock_movements', 'performed_by'),
    (
        'ix_appointment_waitlist_converted_appointment_id',
        'appointment_waitlist',
        'converted_appointment_id',
    ),
    ('ix_expenses_approved_by', 'expenses', 'approved_by'),
    (
        'ix_specialty_forms_latest_published_version_id',
        'specialty_forms',
        'latest_published_version_id',
    ),
    ('ix_specialty_forms_created_by', 'specialty_forms', 'created_by'),
    ('ix_specialty_form_versions_published_by', 'specialty_form_versions', 'published_by'),
    ('ix_specialty_form_submissions_submitted_by', 'specialty_form_submissions', 'submitted_by'),
    ('ix_specialty_form_submissions_visit_id', 'specialty_form_submissions', 'visit_id'),
    ('ix_patient_consents_previous_version_id', 'patient_consents', 'previous_version_id'),
    ('ix_patient_consents_capture_document_id', 'patient_consents', 'capture_document_id'),
    ('ix_consultations_created_by_id', 'consultations', 'created_by_id'),
    ('ix_iot_devices_visit_id', 'iot_devices', 'visit_id'),
    ('ix_iot_devices_patient_id', 'iot_devices', 'patient_id'),
    ('ix_iot_devices_registered_by', 'iot_devices', 'registered_by'),
    ('ix_iot_readings_visit_id', 'iot_readings', 'visit_id'),
    ('ix_iot_readings_patient_id', 'iot_readings', 'patient_id'),
    ('ix_medical_devices_registered_by', 'medical_devices', 'registered_by'),
    ('ix_medical_devices_visit_id', 'medical_devices', 'visit_id'),
    ('ix_medical_devices_patient_id', 'medical_devices', 'patient_id'),
    ('ix_device_alarms_acknowledged_by', 'device_alarms', 'acknowledged_by'),
    ('ix_order_sets_created_by', 'order_sets', 'created_by'),
    ('ix_order_set_items_order_set_id', 'order_set_items', 'order_set_id'),
)


def upgrade():
    for name, table, column in FK_INDEXES:
        op.create_index(name, table, [column])


def downgrade():
    for name, _table, _column in FK_INDEXES:
        op.execute(f'DROP INDEX IF EXISTS "{name}"')
