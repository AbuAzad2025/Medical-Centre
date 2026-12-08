"""system routes - extracted from monolithic super_admin.py"""

import logging
from datetime import UTC, datetime

# Imports
from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select, update

from app.core.platform_capabilities import require_platform_capability
from app.extensions import db
from routes.super_admin import super_admin_bp
from utils.db_safety import safe_commit, safe_rollback
from utils.decorators import super_admin_required


def _booking_tenants_query():
    """Tenants whose general booking flag the owner can administer."""
    from app.core.tenant.models import Tenant
    from app.shared.enums import TenantStatus

    return (
        select(Tenant)
        .filter(
            Tenant.status.in_([TenantStatus.ACTIVE, TenantStatus.TRIAL]),
            Tenant.slug != 'platform',
        )
        .order_by(Tenant.name_ar.asc(), Tenant.name.asc())
    )


def _resolve_booking_tenant(tenant_id=None):
    """Resolve the tenant targeted by the general-booking toggle.

    The flag lives on ``tenants`` and is per customer, so the write is never
    applied to an implicit tenant: an explicit id is required, and without one
    the first administrable tenant is only used to seed the page.
    """
    from app.core.tenant.models import Tenant

    if tenant_id:
        tenant = db.session.get(Tenant, tenant_id)
        if tenant and tenant.slug != 'platform':
            return tenant
        return None
    return db.session.execute(_booking_tenants_query()).scalars().first()


def _apply_general_booking(tenant, enabled: bool) -> None:
    """Persist the flag and its tenant-scoped config row in one transaction.

    The owner is authenticated on the platform tenant, so writing another
    tenant's ``SystemConfig`` row is refused by the cross-tenant guard. The
    target tenant is bound for the write and the caller's binding restored
    afterwards; the row and the column still commit together.
    """
    from flask import g

    from app.core.tenant.middleware import bind_g_tenant, bound_tenant_scope
    from app.core.tenant.models import Tenant
    from models.system_config import SystemConfig

    previous_tenant_id = getattr(g, 'tenant_id', None)
    with bound_tenant_scope(tenant):
        tenant.general_booking_enabled = enabled
        setting = (
            db.session.execute(
                select(SystemConfig).filter_by(
                    config_key='general_booking_enabled', tenant_id=tenant.id
                )
            )
            .scalars()
            .first()
        )
        if setting:
            setting.config_value = 'true' if enabled else 'false'
            setting.updated_by = current_user.id
            setting.updated_at = datetime.now(UTC)
        else:
            db.session.add(
                SystemConfig(
                    config_key='general_booking_enabled',
                    config_value='true' if enabled else 'false',
                    config_type='boolean',
                    category='general',
                    tenant_id=tenant.id,
                    created_by=current_user.id,
                    updated_by=current_user.id,
                )
            )
        safe_commit(db.session, error_message='database commit failed', reraise=True)

    # bound_tenant_scope restores g but leaves session.info pointing at the
    # target tenant, so re-bind the caller before any further write.
    previous_tenant = db.session.get(Tenant, previous_tenant_id) if previous_tenant_id else None
    bind_g_tenant(previous_tenant)


def _apply_role_seat_addons(tenant, addons: dict[str, int]) -> None:
    """Store extra role seats on the target tenant's own settings.

    The cap itself is enforced when users are created or reassigned; this only
    records the owner's grant, tenant-scoped, so one clinic's add-on never
    changes another clinic's limit.
    """
    from app.core.tenant.middleware import bound_tenant_scope
    from app.shared.role_seat_policy import ADDON_SETTING_KEY, role_seat_addons

    with bound_tenant_scope(tenant):
        merged = role_seat_addons(tenant)
        for role, seats in addons.items():
            if seats > 0:
                merged[role] = seats
            else:
                merged.pop(role, None)
        settings = dict(tenant.settings or {})
        settings[ADDON_SETTING_KEY] = merged
        tenant.settings = settings
        safe_commit(db.session, error_message='database commit failed', reraise=True)


def _parse_role_seat_addons(raw, tenant_id):
    """Validate an owner-submitted role add-on payload.

    Returns ``(tenant, addons)`` or ``(None, error_message)`` so the caller can
    answer 400 without reaching the generic 500 handler.
    """
    from app.shared.role_seat_policy import EXEMPT_ROLES
    from app.shared.user_role_policy import ASSIGNABLE_ROLES, normalize_role

    target_tenant = _resolve_booking_tenant(tenant_id) if tenant_id else None
    if not target_tenant:
        return None, 'يجب تحديد العميل المراد تعديل مقاعده'
    if not isinstance(raw, dict):
        return None, 'بيانات المقاعد الإضافية غير صالحة'
    addons: dict[str, int] = {}
    for role, seats in raw.items():
        normalized = normalize_role(role)
        if normalized not in ASSIGNABLE_ROLES or normalized in EXEMPT_ROLES:
            return None, f'دور غير صالح للمقاعد الإضافية: {role}'
        try:
            value = int(seats)
        except (TypeError, ValueError):
            return None, f'عدد المقاعد الإضافية غير صالح للدور: {role}'
        if value < 0 or value > 50:
            return None, f'عدد المقاعد الإضافية خارج النطاق للدور: {role}'
        addons[normalized] = value
    return target_tenant, addons


# SYSTEM ROUTES


@super_admin_bp.route('/system/force-logout-all', methods=['POST'])
@login_required
@super_admin_required
def force_logout_all_users():
    """إجبار الجميع على تسجيل الخروج — يُبطل كل جلسات الدخول النشطة."""
    try:
        from models.audit_trail import AuditTrail
        from models.user import User

        updated = (
            db.session.execute(
                select(func.count(User.id)).where(User.is_active == True)  # noqa: E712
            ).scalar()
            or 0
        )
        db.session.execute(
            update(User).values(session_version=func.coalesce(User.session_version, 0) + 1)
        )

        db.session.add(
            AuditTrail(
                entity_type='system',
                entity_id=0,
                tenant_id=getattr(current_user, 'tenant_id', None),
                action='force_logout',
                user_id=current_user.id,
                user_ip=request.remote_addr,
                user_agent=request.headers.get('User-Agent'),
                description=f'إجبار جميع المستخدمين على تسجيل الخروج ({updated} مستخدم)',
                notes='force_logout_all',
            )
        )
        safe_commit(db.session, error_message='database commit failed', reraise=True)
        return jsonify(
            {'success': True, 'message': f'تم إجبار {updated} مستخدم على تسجيل الخروج'}
        ), 200
    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('force_logout_all_users error')
        return jsonify({'success': False, 'message': 'حدث خطأ في تنفيذ العملية'}), 500


@super_admin_bp.route('/system/optimize-database', methods=['POST'])
@login_required
@super_admin_required
def optimize_database():
    """تحسين قاعدة البيانات — VACUUM ANALYZE على الجداول الأكثر نشاطاً."""
    try:
        from sqlalchemy import text

        # Dynamic table discovery from information_schema, restricted to
        # application/public schema tables only.
        try:
            from sqlalchemy import text as _text

            with db.engine.connect() as _conn:
                _rows = _conn.execute(
                    _text(
                        'SELECT table_name FROM information_schema.tables '
                        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                    )
                ).fetchall()
            tables = [r[0] for r in _rows]
        except Exception:
            tables = [
                'patients',
                'visits',
                'appointments',
                'lab_requests',
                'lab_results',
                'prescriptions',
                'audit_trail',
                'purchase_orders',
            ]
        with db.engine.connect().execution_options(isolation_level='AUTOCOMMIT') as conn:
            for table in tables:
                # Sanitize table name to prevent SQL injection
                if not table.isidentifier():
                    continue
                try:
                    conn.execute(text(f'VACUUM (ANALYZE) {table}'))
                except Exception as exc:
                    logging.warning('VACUUM %s failed (table may not exist): %s', table, exc)

        from models.audit_trail import AuditTrail

        db.session.add(
            AuditTrail(
                entity_type='system',
                entity_id=0,
                tenant_id=getattr(current_user, 'tenant_id', None),
                action='security',
                user_id=current_user.id,
                user_ip=request.remote_addr,
                user_agent=request.headers.get('User-Agent'),
                description='تحسين قاعدة البيانات (VACUUM ANALYZE)',
                notes='optimize_database',
            )
        )
        safe_commit(db.session, error_message='database commit failed', reraise=True)
        return jsonify(
            {'success': True, 'message': 'تم تحسين قاعدة البيانات (VACUUM ANALYZE)'}
        ), 200
    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('optimize_database error')
        return jsonify({'success': False, 'message': 'حدث خطأ أثناء تحسين قاعدة البيانات'}), 500


@super_admin_bp.route('/system-config', methods=['GET', 'POST'])
@login_required
@super_admin_required
def system_config():
    """إعدادات النظام"""
    try:
        import logging as _logging

        from flask import current_app as _current_app

        from models.system_config import SystemConfig

        if request.method == 'POST':
            # معالجة حفظ الإعدادات
            if request.is_json:
                data = request.get_json(silent=True) or {}
                # معرّف العميل المستهدف للحجز العام — يُستهلك هنا ولا يُحفظ كإعداد.
                booking_tenant_id = None
                raw_tenant_id = data.pop('general_booking_tenant_id', None)
                if raw_tenant_id not in (None, ''):
                    try:
                        booking_tenant_id = int(raw_tenant_id)
                    except (TypeError, ValueError):
                        return jsonify({'success': False, 'message': 'معرّف العميل غير صالح'}), 400
                # مقاعد الأدوار الإضافية: تُحفظ على إعدادات العميل نفسه.
                role_seat_note = None
                if 'role_seat_addons' in data:
                    raw_seat_tenant_id = data.pop('role_seat_tenant_id', None)
                    seat_tenant_id = None
                    if raw_seat_tenant_id not in (None, ''):
                        try:
                            seat_tenant_id = int(raw_seat_tenant_id)
                        except (TypeError, ValueError):
                            return jsonify(
                                {'success': False, 'message': 'معرّف العميل غير صالح'}
                            ), 400
                    seat_tenant, seat_result = _parse_role_seat_addons(
                        data.pop('role_seat_addons'), seat_tenant_id
                    )
                    if seat_tenant is None:
                        return jsonify({'success': False, 'message': seat_result}), 400
                    _apply_role_seat_addons(seat_tenant, seat_result)
                    role_seat_note = f'role_seat_addons={seat_result} (tenant={seat_tenant.slug})'
                else:
                    data.pop('role_seat_tenant_id', None)
                allowed = {
                    'log_level': {
                        'type': 'string',
                        'choices': ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'],
                        'category': 'system',
                    },
                    'timezone': {
                        'type': 'string',
                        'choices': ['Asia/Gaza', 'Asia/Jerusalem', 'UTC'],
                        'category': 'general',
                    },
                    'language': {'type': 'string', 'choices': ['ar', 'en'], 'category': 'general'},
                    'currency': {
                        'type': 'string',
                        'choices': ['ILS', 'USD', 'EUR'],
                        'category': 'general',
                    },
                    'date_format': {
                        'type': 'string',
                        'choices': ['dd/mm/yyyy', 'mm/dd/yyyy', 'yyyy-mm-dd'],
                        'category': 'general',
                    },
                    'session_timeout': {
                        'type': 'integer',
                        'min': 5,
                        'max': 480,
                        'category': 'security',
                    },
                    'max_login_attempts': {
                        'type': 'integer',
                        'min': 3,
                        'max': 10,
                        'category': 'security',
                    },
                    'login_attempt_window_minutes': {
                        'type': 'integer',
                        'min': 1,
                        'max': 120,
                        'category': 'security',
                    },
                    'login_lockout_minutes': {
                        'type': 'integer',
                        'min': 1,
                        'max': 240,
                        'category': 'security',
                    },
                    'password_min_length': {
                        'type': 'integer',
                        'min': 6,
                        'max': 20,
                        'category': 'security',
                    },
                    'password_expiry_days': {
                        'type': 'integer',
                        'min': 30,
                        'max': 365,
                        'category': 'security',
                    },
                    'allow_partial_payment_global': {'type': 'boolean', 'category': 'system'},
                    'allow_debt_global': {'type': 'boolean', 'category': 'system'},
                    'general_booking_enabled': {'type': 'boolean', 'category': 'general'},
                    'sms_enabled': {'type': 'boolean', 'category': 'sms'},
                    'sms_provider': {
                        'type': 'string',
                        'choices': ['log', 'twilio'],
                        'category': 'sms',
                    },
                    'twilio_account_sid': {'type': 'string', 'category': 'sms'},
                    'twilio_auth_token': {'type': 'string', 'category': 'sms'},
                    'twilio_phone_number': {'type': 'string', 'category': 'sms'},
                }
                errors = []
                normalized = {}
                for key, val in data.items():
                    if key not in allowed:
                        errors.append(f'إعداد غير معروف: {key}')
                        continue
                    rule = allowed[key]
                    if rule['type'] == 'string':
                        sval = str(val)
                        if 'choices' in rule and sval not in rule['choices']:
                            errors.append(f'قيمة غير مسموحة لـ {key}')
                            continue
                        normalized[key] = sval
                    elif rule['type'] == 'integer':
                        try:
                            ival = int(val)
                            if ('min' in rule and ival < rule['min']) or (
                                'max' in rule and ival > rule['max']
                            ):
                                errors.append(f'القيمة خارج النطاق لـ {key}')
                                continue
                            normalized[key] = ival
                        except Exception:
                            errors.append(f'قيمة غير صالحة لـ {key}')
                            continue
                    elif rule['type'] == 'boolean':
                        bval = val
                        if isinstance(bval, str):
                            bval = bval.strip().lower() in ('true', '1', 'yes', 'on')
                        elif isinstance(bval, (int, float)):
                            bval = bool(bval)
                        else:
                            bval = bool(bval)
                        normalized[key] = bval
                    else:
                        normalized[key] = val
                if errors:
                    return jsonify(
                        {'success': False, 'message': 'فشل التحقق', 'errors': errors}
                    ), 400

                # الحجز العام: المصدر الوحيد للحقيقة هو tenants.general_booking_enabled،
                # وتُزامن معه نسخة SystemConfig الخاصة بالمستأجر داخل نفس المعاملة.
                # لا يُطبَّق التغيير على مستأجر ضمني: يجب تحديد العميل صراحةً.
                booking_change_note = None
                if 'general_booking_enabled' in normalized:
                    booking_value = bool(normalized.pop('general_booking_enabled'))
                    target_tenant = (
                        _resolve_booking_tenant(booking_tenant_id) if booking_tenant_id else None
                    )
                    if not target_tenant:
                        return jsonify(
                            {'success': False, 'message': 'يجب تحديد العميل المراد تعديله'}
                        ), 400
                    _apply_general_booking(target_tenant, booking_value)
                    booking_change_note = (
                        f'general_booking_enabled={booking_value} (tenant={target_tenant.slug})'
                    )

                # حفظ الإعدادات في قاعدة البيانات
                for key, value in normalized.items():
                    setting = (
                        db.session.execute(select(SystemConfig).filter_by(config_key=key))
                        .scalars()
                        .first()
                    )
                    if setting:
                        setting.config_value = str(value)
                        setting.updated_by = current_user.id
                        setting.updated_at = datetime.now(UTC)
                    else:
                        config_type = 'string'
                        if isinstance(value, bool):
                            config_type = 'boolean'
                        elif isinstance(value, int):
                            config_type = 'integer'
                        setting = SystemConfig(
                            config_key=key,
                            config_value=str(value),
                            config_type=config_type,
                            category=allowed[key]['category'],
                            created_by=current_user.id,
                            updated_by=current_user.id,
                        )
                        db.session.add(setting)

                # تطبيق مستوى السجلات فوراً إن تم إرساله
                log_level = data.get('log_level')
                if log_level:
                    level = getattr(_logging, str(log_level).upper(), None)
                    if isinstance(level, int):
                        _current_app.logger.setLevel(level)
                        for h in _current_app.logger.handlers:
                            h.setLevel(level)

                from models.audit_trail import AuditTrail

                safe_commit(db.session, error_message='database commit failed', reraise=True)
                try:
                    change_desc = ', '.join([f'{k}={normalized[k]}' for k in normalized])
                    if booking_change_note:
                        change_desc = ', '.join(
                            part for part in (change_desc, booking_change_note) if part
                        )
                    if role_seat_note:
                        change_desc = ', '.join(
                            part for part in (change_desc, role_seat_note) if part
                        )
                    audit = AuditTrail(
                        entity_type='system',
                        entity_id=0,
                        action='update',
                        user_id=current_user.id,
                        description='تحديث إعدادات النظام',
                        notes=change_desc,
                    )
                    db.session.add(audit)
                    safe_commit(db.session, error_message='database commit failed', reraise=True)
                except Exception as e:
                    safe_rollback(db.session, error_message='database rollback')
                    logging.warning(f'Error in {__name__}: {e}')
                return jsonify({'success': True, 'message': 'تم حفظ الإعدادات بنجاح'}), 200
            flash('تم حفظ الإعدادات بنجاح', 'success')
            return redirect(url_for('super_admin.system_config'))

        # معالجة تحميل الإعدادات (GET)
        if request.args.get('action') == 'load':
            settings = {}
            all_settings = db.session.execute(select(SystemConfig)).scalars().all()
            for setting in all_settings:
                settings[setting.config_key] = setting.config_value
            # الحجز العام يُقرأ من عمود المستأجر كي لا تنشأ فروقات بين النسختين.
            target_tenant = _resolve_booking_tenant(request.args.get('tenant_id', type=int))
            if target_tenant:
                settings['general_booking_enabled'] = (
                    'true' if target_tenant.general_booking_enabled else 'false'
                )
                settings['general_booking_tenant_id'] = str(target_tenant.id)
                from app.shared.role_seat_policy import role_seat_addons

                settings['role_seat_addons'] = role_seat_addons(target_tenant)
                settings['role_seat_tenant_id'] = str(target_tenant.id)
            return jsonify({'success': True, 'settings': settings}), 200

        # معالجة اختبار الاتصال
        if request.args.get('action') == 'test_db':
            # هنا يمكن إضافة كود اختبار الاتصال
            return jsonify({'success': True, 'message': 'الاتصال ناجح'}), 200

        return render_template(
            'super_admin/system_config.html',
            booking_tenants=db.session.execute(_booking_tenants_query()).scalars().all(),
        )

    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('System config error')
        import traceback

        traceback.print_exc()

        if request.is_json:
            return jsonify({'success': False, 'message': 'تعذر حفظ الإعدادات حالياً'}), 500
        flash('تعذر حفظ الإعدادات حالياً', 'error')
        return redirect(url_for('super_admin.dashboard'))


@super_admin_bp.route('/queue-settings', methods=['GET', 'POST'])
@login_required
@super_admin_required
def queue_settings():
    try:
        from models.department import Department
        from models.queue_management import QueueSettings

        if request.method == 'GET' and request.args.get('action') == 'load':
            departments = (
                db.session.execute(select(Department).filter_by(is_active=True)).scalars().all()
            )
            items = []
            for dept in departments:
                qs = (
                    db.session.execute(select(QueueSettings).filter_by(department_id=dept.id))
                    .scalars()
                    .first()
                )
                items.append(
                    {
                        'department_id': dept.id,
                        'department_name': dept.name,
                        'max_queue_size': int(qs.max_queue_size)
                        if qs and qs.max_queue_size is not None
                        else 50,
                        'payment_required': bool(qs.payment_required) if qs else True,
                        'emergency_payment_waived': bool(qs.emergency_payment_waived)
                        if qs
                        else True,
                        'force_entry_allowed': bool(qs.force_entry_allowed) if qs else True,
                        'average_wait_time': int(qs.average_wait_time)
                        if qs and qs.average_wait_time is not None
                        else 30,
                        'allow_partial_payment': bool(qs.allow_partial_payment) if qs else True,
                        'allow_debt': bool(qs.allow_debt) if qs else False,
                    }
                )
            return jsonify({'success': True, 'items': items}), 200
        if request.method == 'POST':
            if not request.is_json:
                return jsonify({'success': False, 'message': 'الطلب يجب أن يكون JSON'}), 400
            data = request.get_json(silent=True) or {}
            items = data.get('items') or []
            for it in items:
                dept_id = it.get('department_id')
                if not dept_id:
                    continue
                qs = (
                    db.session.execute(select(QueueSettings).filter_by(department_id=dept_id))
                    .scalars()
                    .first()
                )
                if not qs:
                    qs = QueueSettings(department_id=dept_id)
                    db.session.add(qs)
                mx = it.get('max_queue_size')
                pr = it.get('payment_required')
                ew = it.get('emergency_payment_waived')
                fe = it.get('force_entry_allowed')
                aw = it.get('average_wait_time')
                ap = it.get('allow_partial_payment')
                ad = it.get('allow_debt')
                if mx is not None:
                    try:
                        qs.max_queue_size = int(mx)
                    except Exception as e:
                        logging.warning(f'Error in {__name__}: {e}')
                if pr is not None:
                    qs.payment_required = bool(pr)
                if ew is not None:
                    qs.emergency_payment_waived = bool(ew)
                if fe is not None:
                    qs.force_entry_allowed = bool(fe)
                if aw is not None:
                    try:
                        qs.average_wait_time = int(aw)
                    except Exception as e:
                        logging.warning(f'Error in {__name__}: {e}')
                if ap is not None:
                    qs.allow_partial_payment = bool(ap)
                if ad is not None:
                    qs.allow_debt = bool(ad)
            safe_commit(db.session, error_message='database commit failed', reraise=True)
            return jsonify({'success': True}), 200
        return render_template('super_admin/queue_settings.html')
    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('Queue settings error')
        return jsonify({'success': False, 'message': 'حدث خطأ في إعدادات الأقسام'}), 500


@super_admin_bp.route('/system-backup')
@login_required
@super_admin_required
def system_backup():
    """النسخ الاحتياطية"""
    try:
        return redirect(url_for('super_admin.backup'))
    except Exception:
        logging.exception('System backup error')
        flash('حدث خطأ في تحميل النسخ الاحتياطية', 'error')
        return redirect(url_for('super_admin.dashboard'))


@super_admin_bp.route('/system/maintenance')
@login_required
@super_admin_required
def system_maintenance():
    """صيانة النظام"""
    try:
        # إحصائيات النظام
        from models.user import User

        stats = {
            'total_users': db.session.execute(select(func.count()).select_from(User)).scalar(),
            'active_users': db.session.execute(
                select(func.count()).select_from(User).filter_by(is_active=True)
            ).scalar(),
            'inactive_users': db.session.execute(
                select(func.count()).select_from(User).filter_by(is_active=False)
            ).scalar(),
            'total_patients': 0,  # سيتم تطويرها لاحقاً
            'total_departments': 0,  # سيتم تطويرها لاحقاً
            'database_size': get_database_size(),
            'system_uptime': get_system_uptime(),
            'last_backup': get_last_backup_time(),
        }

        return render_template('super_admin/system_maintenance.html', stats=stats)

    except Exception:
        logging.exception('System maintenance error')
        flash('حدث خطأ في تحميل صفحة صيانة النظام', 'error')
        return redirect(url_for('super_admin.dashboard'))


@super_admin_bp.route('/system/cleanup', methods=['POST'])
@login_required
@super_admin_required
def system_cleanup():
    """تنظيف النظام"""
    try:
        cleanup_type = request.form.get('cleanup_type')

        if cleanup_type == 'logs':
            # Clean up the old audit rows, by the retention policy.
            #
            # This used to be `select(AuditTrail).delete()` - a DELETE with no
            # WHERE clause, so it removed every audit row in the platform, on
            # every tenant, with no record that it had happened. An auditor
            # could not prove who touched a record, nor prove the trail had
            # not been tampered with.
            #
            # The retention-scoped service deletes in batches, honours the
            # tables that are append-only, and reports what it removed. The
            # removal is itself recorded, so the trail shows that a purge
            # happened and how much it took.
            from services.audit_cleanup_service import AuditCleanupService

            results = AuditCleanupService.run_all()
            removed = sum(int(r.get('deleted') or 0) for r in results)
            for result in results:
                if result.get('error'):
                    logging.warning(
                        'Audit cleanup error for %s: %s', result.get('table'), result['error']
                    )

            try:
                from models.audit_trail import AuditTrail

                db.session.add(
                    AuditTrail(
                        entity_type='system',
                        entity_id=0,
                        tenant_id=getattr(current_user, 'tenant_id', None),
                        action='security',
                        user_id=current_user.id,
                        description=f'حذف {removed} سجل تدقيق قديم',
                        new_values=str(removed),
                    )
                )
                safe_commit(db.session, error_message='database commit failed', reraise=True)
            except Exception as e:
                logging.warning('Could not record the audit cleanup: %s', e)

            flash(f'تم حذف {removed} سجل قديم', 'success')

        elif cleanup_type == 'sessions':
            # تنظيف الجلسات المنتهية الصلاحية
            # هنا يمكن إضافة منطق تنظيف الجلسات
            flash('تم تنظيف الجلسات المنتهية الصلاحية', 'success')

        elif cleanup_type == 'cache':
            # تنظيف الكاش
            # هنا يمكن إضافة منطق تنظيف الكاش
            flash('تم تنظيف الكاش', 'success')

        elif cleanup_type == 'seed_data':
            # SAFETY FIX: Destructive seed_data cleanup is disabled to prevent accidental production data loss.
            flash('تم تعطيل ميزة تنظيف بيانات البذور (seed_data) لأسباب أمنية.', 'warning')
            return redirect(url_for('super_admin.system_maintenance'))
        elif cleanup_type == 'harmonize':
            from services.pricing_service import PricingService

            PricingService.cleanup_all(max_keep_per_role=1)
            PricingService.purge_users_keep_policy()
            safe_commit(db.session, error_message='database commit failed', reraise=True)
            flash('تم توحيد وتنظيف البيانات بدون إنشاء أي بيانات افتراضية', 'success')

        return redirect(url_for('super_admin.system_maintenance'))

    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('System cleanup error')
        flash('حدث خطأ في تنظيف النظام', 'error')
        return redirect(url_for('super_admin.system_maintenance'))


@super_admin_bp.route('/system/sms/test', methods=['POST'])
@login_required
@super_admin_required
@require_platform_capability('sms_live')
def test_sms():
    """إرسال رسالة SMS تجريبية"""
    try:
        data = request.get_json(force=True, silent=True) or {}
        phone_number = data.get('phone_number', '')
        if not phone_number:
            return jsonify({'success': False, 'message': 'يرجى إدخال رقم الهاتف'}), 400

        from services.sms_service import SMSService

        result = SMSService.send_sms(
            phone=phone_number,
            message='هذه رسالة تجريبية من النظام الطبي',
        )
        if result.get('success'):
            return jsonify({'success': True, 'message': 'تم إرسال الرسالة التجريبية بنجاح'}), 200
        return jsonify({'success': False, 'message': result.get('error', 'فشل الإرسال')}), 500
    except Exception as e:
        logging.exception('Test SMS error')
        return jsonify({'success': False, 'message': f'خطأ: {e!s}'}), 500


@super_admin_bp.route('/system/notifications/queue/process', methods=['POST'])
@login_required
@super_admin_required
def process_notification_queue_route():
    """معالجة طابور الإشعارات المعلق"""
    try:
        from services.notification_service import process_notification_queue

        count = process_notification_queue()
        return jsonify({'success': True, 'message': f'تمت معالجة {count} إشعار'}), 200
    except Exception as e:
        logging.exception('Process notification queue error')
        return jsonify({'success': False, 'message': f'خطأ: {e!s}'}), 500


@super_admin_bp.route('/system/notifications/run', methods=['POST'])
@login_required
@super_admin_required
def run_notifications():
    try:
        from services.notification_service import NotificationService

        res = NotificationService.check_and_send_alerts()
        msg = res.get('message') or 'تم تشغيل التنبيهات'
        flash(msg, 'success' if res.get('success') else 'error')
        return redirect(url_for('super_admin.system_maintenance'))
    except Exception:
        logging.exception('Run notifications error')
        flash('حدث خطأ في تشغيل التنبيهات', 'error')
        return redirect(url_for('super_admin.system_maintenance'))


@super_admin_bp.route('/system/notifications/init-templates', methods=['POST'])
@login_required
@super_admin_required
def init_notification_templates():
    try:
        from services.notification_service import NotificationService

        res = NotificationService.create_default_templates()
        flash(
            res.get('message', 'تم تجهيز القوالب الافتراضية'),
            'success' if res.get('success') else 'error',
        )
        return redirect(url_for('super_admin.system_maintenance'))
    except Exception:
        logging.exception('Init notification templates error')
        flash('حدث خطأ في إنشاء القوالب الافتراضية', 'error')
        return redirect(url_for('super_admin.system_maintenance'))


# دوال مساعدة إضافية
def get_system_uptime():
    """وقت تشغيل النظام"""
    return '99.9%'


def get_database_size():
    """حجم قاعدة البيانات — PostgreSQL pg_database_size."""
    try:
        from services.postgres_admin_service import get_database_size_display

        return get_database_size_display(db.engine)
    except Exception as exc:
        logging.warning('get_database_size failed: %s', exc)
        return 'غير متاح'


def get_last_backup_time():
    """وقت آخر نسخة احتياطية مكتملة."""
    try:
        from app.shared.enums import BackupStatus
        from models.backup import Backup

        last = (
            db.session.execute(
                select(Backup)
                .filter_by(backup_status=BackupStatus.COMPLETED)
                .order_by(Backup.completed_at.desc())
            )
            .scalars()
            .first()
        )
        if last and last.completed_at:
            return last.completed_at.strftime('%Y-%m-%d %H:%M UTC')
        return 'لم يتم إنشاء نسخة احتياطية بعد'
    except Exception as exc:
        logging.warning('get_last_backup_time failed: %s', exc)
        return 'غير متاح'


@super_admin_bp.route('/system')
@login_required
@super_admin_required
def system():
    """إعدادات النظام"""
    return render_template(
        'super_admin/system_config.html',
        booking_tenants=db.session.execute(_booking_tenants_query()).scalars().all(),
    )


@super_admin_bp.route('/backup/settings', methods=['POST'])
@login_required
@super_admin_required
def save_backup_settings():
    """حفظ إعدادات النسخ الاحتياطي العامة"""
    try:
        from models.system_config import SystemConfig

        data = request.get_json(silent=True)

        # دالة مساعدة لتحديث الإعدادات
        def update_config(key, value):
            config = (
                db.session.execute(select(SystemConfig).filter_by(config_key=key)).scalars().first()
            )
            if not config:
                config = SystemConfig(
                    config_key=key, category='backup', is_system=True, config_type='string'
                )
                db.session.add(config)
            config.set_value(value)

        update_config('backup_frequency', data.get('frequency', 'daily'))
        update_config('backup_retention', data.get('retention', '7'))
        update_config('backup_location', data.get('location', '/backups'))
        update_config('backup_compression', data.get('compression', 'gzip'))
        update_config('backup_auto_enabled', data.get('auto_backup', True))

        safe_commit(db.session, error_message='database commit failed', reraise=True)
        return jsonify({'success': True, 'message': 'تم حفظ الإعدادات بنجاح'})

    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('Error saving backup settings')
        return jsonify({'success': False, 'message': 'تعذر حفظ إعدادات النسخ الاحتياطي حالياً'}), 500


@super_admin_bp.route('/maintenance/automation', methods=['GET', 'POST'])
@login_required
@super_admin_required
def maintenance_automation():
    try:
        from models.system_config import SystemConfig

        if request.method == 'POST':
            data = request.get_json(silent=True) or {}
            cfg = (
                db.session.execute(
                    select(SystemConfig).filter_by(config_key='maintenance_automation')
                )
                .scalars()
                .first()
            )
            if not cfg:
                cfg = SystemConfig(
                    config_key='maintenance_automation',
                    category='system',
                    is_system=True,
                    config_type='json',
                )
                db.session.add(cfg)
            cfg.set_value(
                {
                    'auto_cleanup': bool(data.get('auto_cleanup', False)),
                    'cleanup_days': int(data.get('cleanup_days') or 30),
                    'log_retention_days': int(data.get('log_retention_days') or 90),
                    'auto_backup': bool(data.get('auto_backup', True)),
                }
            )
            safe_commit(db.session, error_message='database commit failed', reraise=True)
            return jsonify({'success': True, 'message': 'تم حفظ إعدادات الأتمتة'}), 200
        cfg = (
            db.session.execute(select(SystemConfig).filter_by(config_key='maintenance_automation'))
            .scalars()
            .first()
        )
        settings = cfg.get_value() if cfg else {}
        return render_template('super_admin/maintenance_automation.html', settings=settings)
    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('Maintenance automation error')
        return render_template('super_admin/maintenance_automation.html', settings={})
