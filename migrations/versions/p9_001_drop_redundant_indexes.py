"""p9_001: drop redundant duplicate indexes.

Each index below duplicated another index on the same table and columns.
The surviving copy is either constraint-backed or the ORM column index;
only the extra copy is removed. Generated from the schema audit of
2026-12-07 (docs/reports/SCHEMA_AUDIT_2026-12-07.md).

Revision ID: p9_001_drop_redundant_indexes
Revises: p8_001_booking_general_enabled
"""

from alembic import op

revision = 'p9_001_drop_redundant_indexes'
down_revision = 'p8_001_booking_general_enabled'
branch_labels = None
depends_on = None

#: (index name, table, columns)
REDUNDANT_INDEXES = (
    ('idx_api_key_expires', 'api_keys', ('expires_at',)),
    ('idx_audit_user', 'audit_trails', ('user_id',)),
    ('idx_backup_log_backup', 'backup_logs', ('backup_id',)),
    ('idx_department_permission_role', 'department_permissions', ('role_id',)),
    ('idx_department_permission_department', 'department_permissions', ('department_id',)),
    ('idx_doctor_pricing_doctor', 'doctor_pricing', ('doctor_id',)),
    ('idx_doctor_pricing_department', 'doctor_pricing', ('department_id',)),
    ('idx_category_name', 'file_categories', ('name',)),
    ('idx_file_permission_file', 'file_permissions', ('file_id',)),
    ('idx_file_permission_user', 'file_permissions', ('user_id',)),
    ('idx_file_uploader', 'file_uploads', ('uploaded_by',)),
    (
        'idx_periods_tenant_dates',
        'financial_periods',
        (
            'tenant_id',
            'start_date',
            'end_date',
        ),
    ),
    ('idx_insurance_claim_status', 'insurance_claims', ('status',)),
    ('idx_insurance_claim_created', 'insurance_claims', ('created_at',)),
    ('idx_invoice_status', 'invoices', ('status',)),
    ('ix_loinc_codes_code', 'loinc_codes', ('code',)),
    ('idx_module_permission_role', 'module_permissions', ('role_id',)),
    ('idx_notif_recipient', 'notifications', ('recipient_id',)),
    ('idx_notif_sender', 'notifications', ('sender_id',)),
    ('idx_notif_created', 'notifications', ('sent_at',)),
    ('ix_packages_slug', 'packages', ('slug',)),
    ('idx_payment_method', 'payments', ('method',)),
    ('idx_payment_status', 'payments', ('status',)),
    ('idx_prescription_item_prescription', 'prescription_items', ('prescription_id',)),
    ('idx_prescription_item_medication', 'prescription_items', ('medication_id',)),
    ('idx_prescription_patient', 'prescriptions', ('patient_id',)),
    ('idx_prescription_doctor', 'prescriptions', ('doctor_id',)),
    ('idx_prescription_visit', 'prescriptions', ('visit_id',)),
    ('idx_prescription_number', 'prescriptions', ('prescription_number',)),
    ('idx_project_member_project', 'project_members', ('project_id',)),
    ('idx_project_member_user', 'project_members', ('user_id',)),
    ('idx_project_task_project', 'project_tasks', ('project_id',)),
    ('idx_project_task_task', 'project_tasks', ('task_id',)),
    ('idx_project_task_user', 'project_tasks', ('added_by',)),
    ('idx_project_manager', 'projects', ('project_manager',)),
    ('idx_receipt_number', 'receipts', ('receipt_number',)),
    ('idx_receipt_visit', 'receipts', ('visit_id',)),
    ('idx_receipt_patient', 'receipts', ('patient_id',)),
    ('idx_receipt_payment', 'receipts', ('payment_id',)),
    ('idx_receipt_status', 'receipts', ('status',)),
    ('idx_security_user', 'security_events', ('user_id',)),
    ('idx_slow_query_entry_report', 'slow_query_entries', ('report_id',)),
    ('idx_slow_query_report_created', 'slow_query_reports', ('created_at',)),
    ('ix_snomed_concepts_concept_id', 'snomed_concepts', ('concept_id',)),
    (
        'idx_audit_fk_specialty_form_submissions_version_id',
        'specialty_form_submissions',
        ('version_id',),
    ),
    (
        'idx_audit_fk_specialty_form_submissions_patient_id',
        'specialty_form_submissions',
        ('patient_id',),
    ),
    ('idx_config_key', 'system_configs', ('config_key',)),
    ('idx_log_user', 'system_logs', ('user_id',)),
    ('idx_task_attachment_task', 'task_attachments', ('task_id',)),
    ('idx_task_attachment_file', 'task_attachments', ('file_id',)),
    ('idx_task_attachment_user', 'task_attachments', ('attached_by',)),
    ('idx_task_comment_task', 'task_comments', ('task_id',)),
    ('idx_task_comment_user', 'task_comments', ('user_id',)),
    ('idx_task_assigned', 'tasks', ('assigned_to',)),
    ('idx_treatment_visit', 'treatments', ('visit_id',)),
    ('idx_treatment_doctor', 'treatments', ('doctor_id',)),
)


def upgrade():
    for name, _table, _columns in REDUNDANT_INDEXES:
        op.execute(f'DROP INDEX IF EXISTS "{name}"')


def downgrade():
    for name, table, columns in REDUNDANT_INDEXES:
        op.create_index(name, table, list(columns), unique=False)
