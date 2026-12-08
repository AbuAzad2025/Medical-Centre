"""Command Center widget registry — §29.3.

Production registry with strict role-module gating, tenant-aware filtering,
and deduplicated layout resolution. Every widget declares its required
roles, modules, size, and priority explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WidgetMeta:
    id: str
    title_ar: str
    roles: tuple[str, ...]
    modules: tuple[str, ...]
    size: str  # sm | md | lg | full
    priority: int  # 1 = now panel
    template: str
    data_endpoint: str | None = None
    icon: str = 'fa-chart-line'
    action_url: str | None = None
    action_label: str | None = None


WIDGETS: dict[str, WidgetMeta] = {
    'queue_live': WidgetMeta(
        id='queue_live',
        title_ar='الطابور الآن',
        roles=('reception', 'manager'),
        modules=('reception',),
        size='md',
        priority=1,
        template='dashboards/widgets/_queue_live.html',
        data_endpoint='/api/dashboard/snapshot',
        icon='fa-list-ol',
        action_url='reception.queue_management',
        action_label='افتح الطابور',
    ),
    'visits_today': WidgetMeta(
        id='visits_today',
        title_ar='زيارات اليوم',
        roles=('reception',),
        modules=('reception',),
        size='lg',
        priority=2,
        template='dashboards/widgets/_visits_today.html',
        icon='fa-calendar-check',
    ),
    'appointments_pending': WidgetMeta(
        id='appointments_pending',
        title_ar='مواعيد اليوم',
        roles=('reception', 'doctor', 'manager', 'patient'),
        modules=('appointments',),
        size='md',
        priority=2,
        template='dashboards/widgets/_appointments_today.html',
        icon='fa-calendar',
        action_url='portal.appointments',
        action_label='مواعيدي',
    ),
    'cash_summary': WidgetMeta(
        id='cash_summary',
        title_ar='ملخص الصندوق',
        roles=('reception',),
        modules=('reception', 'billing'),
        size='sm',
        priority=1,
        template='dashboards/widgets/_cash_summary.html',
        icon='fa-cash-register',
        action_url='reception.cash_register',
        action_label='الصندوق',
    ),
    'my_queue': WidgetMeta(
        id='my_queue',
        title_ar='طابوري',
        roles=('doctor',),
        modules=('doctor',),
        size='md',
        priority=1,
        template='dashboards/widgets/_my_queue.html',
        data_endpoint='/api/dashboard/snapshot',
        icon='fa-stethoscope',
        action_url='doctor.patient_queue',
        action_label='ابدأ الكشف',
    ),
    'patients_waiting': WidgetMeta(
        id='patients_waiting',
        title_ar='مرضى بالانتظار',
        roles=('doctor',),
        modules=('doctor',),
        size='sm',
        priority=1,
        template='dashboards/widgets/_patients_waiting.html',
        icon='fa-user-clock',
    ),
    'lab_pending': WidgetMeta(
        id='lab_pending',
        title_ar='طلبات المختبر',
        roles=('doctor', 'lab'),
        modules=('lab',),
        size='md',
        priority=2,
        template='dashboards/widgets/_lab_pending.html',
        icon='fa-flask',
        action_url='lab.worklist',
        action_label='قائمة العمل',
    ),
    'radiology_pending': WidgetMeta(
        id='radiology_pending',
        title_ar='طلبات الأشعة',
        roles=('doctor', 'radiology'),
        modules=('radiology',),
        size='md',
        priority=2,
        template='dashboards/widgets/_radiology_pending.html',
        icon='fa-x-ray',
    ),
    'worklist_urgent': WidgetMeta(
        id='worklist_urgent',
        title_ar='عاجل — مختبر',
        roles=('lab',),
        modules=('lab',),
        size='md',
        priority=1,
        template='dashboards/widgets/_lab_worklist.html',
        icon='fa-vial',
        action_url='lab.worklist',
        action_label='قائمة العمل',
    ),
    'triage_board': WidgetMeta(
        id='triage_board',
        title_ar='الحالات النشطة',
        roles=('emergency',),
        modules=('emergency',),
        size='lg',
        priority=1,
        template='dashboards/widgets/_triage_board.html',
        icon='fa-ambulance',
        action_url='emergency.queue',
        action_label='حالات الطوارئ',
    ),
    'critical_count': WidgetMeta(
        id='critical_count',
        title_ar='حالات حرجة',
        roles=('emergency',),
        modules=('emergency',),
        size='sm',
        priority=1,
        template='dashboards/widgets/_critical_count.html',
        icon='fa-heart-pulse',
    ),
    'pending_payments': WidgetMeta(
        id='pending_payments',
        title_ar='مدفوعات معلقة',
        roles=('accountant',),
        modules=('billing',),
        size='md',
        priority=1,
        template='dashboards/widgets/_pending_payments.html',
        icon='fa-file-invoice-dollar',
        action_url='accountant.journals',
        action_label='الدفتر',
    ),
    'finance_overview': WidgetMeta(
        id='finance_overview',
        title_ar='نظرة مالية',
        roles=('accountant',),
        modules=('billing',),
        size='md',
        priority=1,
        template='dashboards/widgets/_finance_overview.html',
        icon='fa-chart-pie',
        action_url='accountant.trial_balance',
        action_label='الميزانية',
    ),
    'revenue_today': WidgetMeta(
        id='revenue_today',
        title_ar='إيراد اليوم',
        roles=('accountant',),
        modules=('billing',),
        size='sm',
        priority=1,
        template='dashboards/widgets/_revenue_today.html',
        icon='fa-coins',
        action_url='accountant.accounts',
        action_label='الدليل',
    ),
    'kpi_strip': WidgetMeta(
        id='kpi_strip',
        title_ar='مؤشرات اليوم',
        roles=('manager',),
        modules=(),
        size='full',
        priority=1,
        template='dashboards/widgets/_kpi_strip.html',
        icon='fa-chart-bar',
        action_url='manager.dashboard',
        action_label='المراقبة',
    ),
    'manager_finance': WidgetMeta(
        id='manager_finance',
        title_ar='المالية',
        roles=('manager',),
        modules=('billing',),
        size='md',
        priority=2,
        template='dashboards/widgets/_manager_finance.html',
        icon='fa-file-invoice-dollar',
        action_url='accountant.trial_balance',
        action_label='المالية',
    ),
    'manager_hr': WidgetMeta(
        id='manager_hr',
        title_ar='الموارد البشرية',
        roles=('manager',),
        modules=(),
        size='md',
        priority=2,
        template='dashboards/widgets/_manager_hr.html',
        icon='fa-users',
        action_url='manager.staff',
        action_label='الطاقم',
    ),
    'nurse_assigned': WidgetMeta(
        id='nurse_assigned',
        title_ar='مرضاي',
        roles=('nurse',),
        modules=(),
        size='lg',
        priority=1,
        template='dashboards/widgets/_nurse_assigned.html',
        icon='fa-user-nurse',
    ),
    'pharmacy_dispense': WidgetMeta(
        id='pharmacy_dispense',
        title_ar='صرف اليوم',
        roles=('pharmacist',),
        modules=('pharmacy',),
        size='md',
        priority=1,
        template='dashboards/widgets/_pharmacy_dispense.html',
        icon='fa-pills',
        action_url='medication.pos',
        action_label='نقطة البيع',
    ),
    'pharmacy_low_stock': WidgetMeta(
        id='pharmacy_low_stock',
        title_ar='أدوية منخفضة المخزون',
        roles=('pharmacist',),
        modules=('pharmacy',),
        size='md',
        priority=2,
        template='dashboards/widgets/_pharmacy_low_stock.html',
        icon='fa-exclamation-triangle',
        action_url='medication.stock_alerts',
        action_label='عرض الكل',
    ),
    'pharmacy_prescriptions': WidgetMeta(
        id='pharmacy_prescriptions',
        title_ar='روشتات في الانتظار',
        roles=('pharmacist',),
        modules=('pharmacy',),
        size='md',
        priority=2,
        template='dashboards/widgets/_pharmacy_prescriptions.html',
        icon='fa-prescription',
    ),
    'pharmacy_sales': WidgetMeta(
        id='pharmacy_sales',
        title_ar='مبيعات اليوم',
        roles=('pharmacist',),
        modules=('pharmacy',),
        size='md',
        priority=2,
        template='dashboards/widgets/_pharmacy_sales.html',
        icon='fa-shopping-cart',
        action_url='medication.pos',
        action_label='نقطة البيع',
    ),
    'lab_recent': WidgetMeta(
        id='lab_recent',
        title_ar='آخر طلبات المختبر',
        roles=('lab', 'technician'),
        modules=('lab',),
        size='lg',
        priority=2,
        template='dashboards/widgets/_lab_recent.html',
        icon='fa-vial',
        action_url='lab.worklist',
        action_label='قائمة العمل',
    ),
    'emergency_waitlist': WidgetMeta(
        id='emergency_waitlist',
        title_ar='قائمة الانتظار',
        roles=('emergency',),
        modules=('emergency',),
        size='lg',
        priority=2,
        template='dashboards/widgets/_emergency_waitlist.html',
        icon='fa-list',
        action_url='emergency.queue',
        action_label='حالات الطوارئ',
    ),
}

ROLE_DASHBOARD_TITLES: dict[str, str] = {
    'reception': 'لوحة تحكم الاستقبال',
    'doctor': 'لوحة تحكم الأطباء',
    'lab': 'قسم المختبر',
    'radiology': 'قسم الأشعة',
    'pharmacist': 'لوحة تحكم الصيدلية',
    'emergency': 'لوحة تحكم الطوارئ',
    'er_doctor': 'لوحة تحكم طوارئ الأطباء',
    'accountant': 'لوحة تحكم الفوترة',
    'manager': 'لوحة القيادة الإدارية',
    'nurse': 'لوحة القيادة التمريضية',
    'super_admin': 'لوحة تحكم المدير الأعلى',
    'admin': 'لوحة تحكم المدير النظام',
    'owner': 'لوحة تحكم المالك',
    'patient': 'لوحة تحكم المريض',
    'technician': 'لوحة تحكم الفني',
    'tenant_admin': 'لوحة تحكم مدير الإيجار',
}

ROLE_LAYOUTS: dict[str, list[str]] = {
    'reception': ['queue_live', 'visits_today', 'appointments_pending', 'cash_summary'],
    'doctor': [
        'my_queue',
        'patients_waiting',
        'appointments_pending',
        'lab_pending',
        'radiology_pending',
    ],
    'lab': ['lab_recent', 'lab_pending'],
    'radiology': ['radiology_pending'],
    'nurse': ['nurse_assigned'],
    'accountant': ['pending_payments', 'finance_overview', 'revenue_today'],
    'manager': ['kpi_strip', 'manager_finance', 'manager_hr', 'queue_live'],
    'emergency': ['critical_count', 'triage_board', 'emergency_waitlist'],
    'er_doctor': ['critical_count', 'triage_board', 'emergency_waitlist'],
    'pharmacist': [
        'pharmacy_dispense',
        'pharmacy_low_stock',
        'pharmacy_prescriptions',
        'pharmacy_sales',
    ],
    'technician': ['worklist_urgent', 'lab_pending'],
    'admin': ['kpi_strip', 'manager_finance', 'manager_hr', 'queue_live'],
    # Platform roles see only system/tenant counters — never tenant queues or
    # patient-linked financial widgets.
    'super_admin': ['kpi_strip', 'manager_hr'],
    'owner': ['kpi_strip', 'manager_hr'],
    'tenant_admin': ['kpi_strip', 'manager_finance', 'manager_hr', 'queue_live'],
    'patient': ['appointments_pending', 'visits_today'],
}

ROLE_QUICK_ACTIONS: dict[str, list[tuple[str, str, str]]] = {
    'reception': [
        ('reception.create_visit', 'fa-plus', 'زيارة جديدة'),
        ('reception.queue_management', 'fa-list-ol', 'الطابور'),
        ('reception.appointments', 'fa-calendar', 'المواعيد'),
        ('reception.cash_register', 'fa-cash-register', 'الصندوق'),
        ('reception.patients', 'fa-users', 'المرضى'),
        ('inbox.dashboard', 'fa-inbox', 'صندوق العمل'),
    ],
    'doctor': [
        ('doctor.patient_queue', 'fa-list-ol', 'طابور المرضى'),
        ('doctor.prescriptions', 'fa-prescription', 'الروشتات'),
        ('inbox.dashboard', 'fa-inbox', 'صندوق العمل'),
    ],
    'lab': [
        ('lab.worklist', 'fa-vial', 'قائمة العمل'),
        ('lab.requests', 'fa-flask', 'الطلبات'),
    ],
    'emergency': [
        ('emergency.queue', 'fa-ambulance', 'الحالات'),
        ('emergency.triage', 'fa-heart-pulse', 'الفرز'),
        # Restored emergency-package pages (module-gated via QUICK_ACTION_MODULES).
        ('emergency.emergency_visits', 'fa-stethoscope', 'زيارات الطوارئ'),
        ('emergency.list_emergency_cases', 'fa-file-medical', 'حالات الطوارئ'),
        ('emergency.patients', 'fa-users', 'مرضى الطوارئ'),
        ('emergency.triage_list', 'fa-heart-pulse', 'قائمة الفرز'),
    ],
    'er_doctor': [
        ('emergency.queue', 'fa-ambulance', 'الحالات'),
        ('emergency.triage', 'fa-heart-pulse', 'الفرز'),
        ('inbox.dashboard', 'fa-inbox', 'صندوق العمل'),
        ('emergency.emergency_visits', 'fa-stethoscope', 'زيارات الطوارئ'),
        ('emergency.list_emergency_cases', 'fa-file-medical', 'حالات الطوارئ'),
        ('emergency.patients', 'fa-users', 'مرضى الطوارئ'),
        ('emergency.triage_list', 'fa-heart-pulse', 'قائمة الفرز'),
    ],
    'pharmacist': [
        ('medication.pos', 'fa-cash-register', 'نقطة البيع'),
        ('medication.prescriptions', 'fa-prescription', 'الروشتات'),
        ('inbox.dashboard', 'fa-inbox', 'صندوق العمل'),
    ],
    'accountant': [
        ('accountant.trial_balance', 'fa-balance-scale', 'الميزانية'),
        ('accountant.accounts', 'fa-book', 'الدليل'),
        ('accountant.journals', 'fa-file-alt', 'الدفتر'),
        ('finance.invoices', 'fa-file-invoice-dollar', 'الفواتير'),
        ('inbox.dashboard', 'fa-inbox', 'صندوق العمل'),
        # Restored in-package lists/reports (module-gated via QUICK_ACTION_MODULES).
        ('accountant.daily_audit_report', 'fa-file-alt', 'تقرير التدقيق اليومي'),
        ('accountant.daily_summary', 'fa-calendar-day', 'الملخص اليومي'),
        ('accountant.debt_tracking_report', 'fa-hand-holding-usd', 'تتبع الديون'),
        ('accountant.financial_report', 'fa-file-invoice-dollar', 'التقرير المالي'),
        ('accountant.invoices', 'fa-file-invoice', 'الفواتير'),
        ('accountant.monthly_audit_report', 'fa-file-alt', 'تقرير التدقيق الشهري'),
        ('accountant.open_invoices', 'fa-file-invoice', 'الفواتير المفتوحة'),
        ('accountant.refund_requests', 'fa-undo', 'طلبات الاسترداد'),
        ('accountant.reports', 'fa-chart-bar', 'التقارير'),
        ('finance.audit', 'fa-search-dollar', 'التدقيق المالي'),
        ('finance.billing_summary', 'fa-receipt', 'ملخص الفوترة'),
        ('finance.finance_insurance_claims', 'fa-file-medical', 'مطالبات التأمين'),
        ('payment.dashboard', 'fa-credit-card', 'لوحة المدفوعات'),
        ('payment.payment_history', 'fa-history', 'سجل المدفوعات'),
        ('payment.payment_reports', 'fa-chart-pie', 'تقارير المدفوعات'),
    ],
    'manager': [
        ('manager.dashboard', 'fa-chart-line', 'لوحة الإدارة'),
        ('accountant.trial_balance', 'fa-balance-scale', 'المالية'),
        ('manager.staff', 'fa-users', 'الطاقم'),
        ('manager.reports_center', 'fa-chart-bar', 'التقارير'),
        ('inbox.dashboard', 'fa-inbox', 'صندوق العمل'),
        # Restored reporting-package pages (module-gated via QUICK_ACTION_MODULES).
        ('data_warehouse.dashboard', 'fa-database', 'مستودع البيانات'),
        ('pop_health.dashboard', 'fa-heartbeat', 'صحة المجتمع'),
        ('pop_health.disease_registry', 'fa-notes-medical', 'سجل الأمراض'),
        ('quality.audits', 'fa-clipboard-check', 'تدقيق الجودة'),
        ('quality.dashboard', 'fa-chart-line', 'لوحة الجودة'),
        ('report_builder.builder', 'fa-tools', 'مصمم التقارير'),
        ('report_builder.templates_list', 'fa-file-alt', 'قوالب التقارير'),
    ],
    # Package admins stay on billing-backed finance paths and the active
    # clinic modules; /manager is reporting-gated and 403s without it.
    'admin': [
        ('reception.dashboard', 'fa-user-plus', 'لوحة الاستقبال'),
        ('accountant.trial_balance', 'fa-balance-scale', 'المالية'),
        ('payment.dashboard', 'fa-credit-card', 'المدفوعات'),
        ('reception.cash_register', 'fa-cash-register', 'الصندوق'),
        ('inbox.dashboard', 'fa-inbox', 'صندوق العمل'),
    ],
    'super_admin': [
        ('manager.dashboard', 'fa-chart-line', 'لوحة الإدارة'),
        ('accountant.trial_balance', 'fa-balance-scale', 'المالية'),
        ('manager.staff', 'fa-users', 'الطاقم'),
        ('manager.reports_center', 'fa-chart-bar', 'التقارير'),
        ('inbox.dashboard', 'fa-inbox', 'صندوق العمل'),
    ],
    'nurse': [
        ('nurse.dashboard', 'fa-home', 'الرئيسية'),
        ('nurse.vitals', 'fa-heartbeat', 'العلامات الحيوية'),
        ('nurse.tasks', 'fa-tasks', 'المهام'),
        # Restored nursing-package pages (module-gated via QUICK_ACTION_MODULES).
        ('bed.dashboard', 'fa-bed', 'لوحة الأسرّة'),
        ('bed.wards', 'fa-building', 'الأقسام الداخلية'),
        ('emar.dashboard', 'fa-pills', 'الدواء الإلكتروني'),
        ('nurse.reports', 'fa-file-alt', 'تقارير التمريض'),
        ('nurse.wards', 'fa-notes-medical', 'أقسام التمريض'),
        ('nursing_assessment.dashboard', 'fa-clipboard-list', 'التقييم التمريضي'),
    ],
    'radiology': [
        ('radiology.dashboard', 'fa-home', 'الرئيسية'),
        ('radiology.worklist', 'fa-x-ray', 'قائمة العمل'),
        ('radiology.requests', 'fa-file-medical', 'الطلبات'),
    ],
    'technician': [
        ('lab.dashboard', 'fa-home', 'الرئيسية'),
        ('lab.worklist', 'fa-vial', 'قائمة العمل'),
        ('lab.reports', 'fa-file-medical', 'التقارير'),
    ],
    'owner': [
        ('owner.dashboard', 'fa-crown', 'لوحة المالك'),
        ('super_admin.dashboard', 'fa-cogs', 'إعدادات المركز'),
    ],
    'tenant_admin': [
        ('manager.dashboard', 'fa-chart-line', 'لوحة الإدارة'),
        ('accountant.trial_balance', 'fa-balance-scale', 'المالية'),
        ('manager.staff', 'fa-users', 'الطاقم'),
        ('manager.reports_center', 'fa-chart-bar', 'التقارير'),
        ('inbox.dashboard', 'fa-inbox', 'صندوق العمل'),
    ],
    'patient': [
        ('portal.dashboard', 'fa-home', 'الرئيسية'),
        ('portal.appointments', 'fa-calendar', 'مواعيد'),
        ('portal.visits', 'fa-list', 'الزيارات'),
        ('portal.lab_results', 'fa-flask', 'النتائج'),
        ('portal.prescriptions', 'fa-prescription', 'الروشتات'),
        ('portal.bills', 'fa-file-invoice-dollar', 'الفواتير'),
    ],
}

# Per-endpoint module gates for quick actions. The legacy path-prefix heuristic
# cannot classify pages such as /accountant/* or /data-warehouse/*, so restored
# links declare the module from package_matrix.json explicitly. The command
# center hides the action whenever that module is not enabled for the tenant.
QUICK_ACTION_MODULES: dict[str, str] = {
    'medication.pos': 'pharmacy',
    'medication.prescriptions': 'pharmacy',
    'lab.requests': 'lab',
    'accountant.daily_audit_report': 'billing',
    'accountant.daily_summary': 'billing',
    'accountant.debt_tracking_report': 'billing',
    'accountant.financial_report': 'billing',
    'accountant.invoices': 'billing',
    'accountant.monthly_audit_report': 'billing',
    'accountant.open_invoices': 'billing',
    'accountant.refund_requests': 'billing',
    'accountant.reports': 'billing',
    'finance.audit': 'billing',
    'finance.billing_summary': 'billing',
    'finance.finance_insurance_claims': 'billing',
    'payment.dashboard': 'billing',
    'payment.payment_history': 'billing',
    'payment.payment_reports': 'billing',
    'accountant.trial_balance': 'billing',
    'accountant.accounts': 'billing',
    'accountant.journals': 'billing',
    'data_warehouse.dashboard': 'reporting',
    'pop_health.dashboard': 'reporting',
    'pop_health.disease_registry': 'reporting',
    'quality.audits': 'reporting',
    'quality.dashboard': 'reporting',
    'report_builder.builder': 'reporting',
    'report_builder.templates_list': 'reporting',
    'emergency.emergency_visits': 'emergency',
    'emergency.list_emergency_cases': 'emergency',
    'emergency.patients': 'emergency',
    'emergency.triage_list': 'emergency',
    'bed.dashboard': 'nursing',
    'bed.wards': 'nursing',
    'emar.dashboard': 'nursing',
    'nurse.reports': 'nursing',
    'nurse.wards': 'nursing',
    'nursing_assessment.dashboard': 'nursing',
}


_DASHBOARD_ROLE_HIERARCHY: dict[str, set[str]] = {
    'super_admin': {'admin', 'manager'},
    'admin': {'manager'},
    'owner': {'super_admin', 'admin', 'manager'},
    'manager': {'reception', 'accountant'},
    'er_doctor': {'emergency'},
}


def _role_inherits_from(role: str, target_roles: tuple[str, ...]) -> bool:
    if role in target_roles:
        return True
    inherited = _DASHBOARD_ROLE_HIERARCHY.get(role, set())
    return bool(inherited & set(target_roles))


def resolve_dashboard_widgets(
    role: str, enabled_modules: set[str], hidden: set[str] | None = None
) -> list[WidgetMeta]:
    """Widgets for role filtered by tenant modules and user hidden list.
    Hierarchy-aware: admin/super_admin/owner inherit lower-role widgets.
    """
    from app.shared.user_role_policy import normalize_role

    role = normalize_role(role) or role
    hidden = hidden or set()
    layout = ROLE_LAYOUTS.get(role) or ROLE_LAYOUTS.get('manager', [])
    out: list[WidgetMeta] = []
    for wid in layout:
        if wid in hidden:
            continue
        meta = WIDGETS.get(wid)
        if not meta:
            continue
        if role not in meta.roles and not _role_inherits_from(role, meta.roles):
            continue
        if meta.modules and not all(m in enabled_modules for m in meta.modules):
            continue
        out.append(meta)
    return out
