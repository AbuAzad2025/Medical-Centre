"""appointments routes - extracted from monolithic reception.py"""

import logging
from datetime import UTC, datetime

# Imports
from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.shared.enums import AppointmentState
from models.appointment import Appointment
from models.department import Department
from models.follow_up import FollowUpRequest
from models.online_booking import OnlineBooking
from models.patient import Patient
from models.user import User
from models.visit import Visit
from routes.reception import _wants_json, reception_bp
from routes.reception.queue import add_patient_to_queue_auto
from utils.db_safety import safe_commit, safe_rollback
from utils.decorators import (
    role_required,
    role_required_json,
)
from utils.tenant_query import TenantContextError, get_tenant_record

# ═══════════════════════════════════════
# APPOINTMENT ROUTES
# ═══════════════════════════════════════


@reception_bp.route('/online-bookings/checkin', methods=['POST'])
@login_required
@role_required('reception', 'super_admin', 'manager')
def checkin_online_booking():
    booking_id = request.form.get('booking_id', type=int)
    booking_reference = (request.form.get('booking_reference') or '').strip().upper() or None

    booking = None
    if booking_id:
        try:
            booking = get_tenant_record(OnlineBooking, booking_id)
        except TenantContextError:
            booking = None
    elif booking_reference:
        booking = (
            db.session.execute(select(OnlineBooking).filter_by(booking_reference=booking_reference))
            .scalars()
            .first()
        )

    if not booking:
        flash('الحجز غير موجود', 'error')
        return redirect(url_for('reception.dashboard'))

    if booking.status in {'cancelled', 'no_show'}:
        flash('لا يمكن تحويل هذا الحجز إلى زيارة', 'warning')
        return redirect(url_for('reception.dashboard'))

    if booking.patient_id:
        try:
            patient = get_tenant_record(Patient, booking.patient_id)
        except TenantContextError:
            patient = None
    else:
        patient = None

    if not patient:
        patient = None
        national_id = (booking.national_id or '').strip() or None
        phone = (booking.phone or '').strip() or None

        if national_id:
            patient = Patient.find_by_national_id(national_id)
        if not patient and phone:
            patient = Patient.find_by_phone(phone)

        if not patient:
            patient = Patient(
                first_name=booking.first_name,
                last_name=booking.last_name,
                national_id=national_id,
                phone=phone,
                birth_date=booking.date_of_birth,
                gender=booking.gender,
            )
            db.session.add(patient)
            db.session.flush()

        booking.patient_id = patient.id
        booking.is_new_patient = False

    marker = f'[ONLINE_BOOKING:{booking.booking_reference}]'
    existing_visit = (
        db.session.execute(
            select(Visit)
            .filter(
                Visit.visit_date == booking.appointment_date,
                Visit.patient_id == patient.id,
                Visit.notes.ilike(f'%{marker}%'),
            )
            .order_by(Visit.created_at.desc())
        )
        .scalars()
        .first()
    )
    if existing_visit:
        flash('تم تحويل هذا الحجز مسبقاً إلى زيارة', 'info')
        return redirect(url_for('reception.visits'))

    visit_type = 'CONSULTATION'
    booking_visit_type = (booking.visit_type or '').strip().lower()
    if booking_visit_type in {'follow_up', 'followup'}:
        visit_type = 'FOLLOW_UP'
    elif booking_visit_type in {'emergency'}:
        visit_type = 'EMERGENCY'

    visit_notes_parts = []
    if booking.notes:
        visit_notes_parts.append(booking.notes)
    visit_notes_parts.append(marker)

    visit = Visit(
        patient_id=patient.id,
        department_id=booking.department_id,
        doctor_id=booking.doctor_id,
        visit_type=visit_type,
        visit_date=booking.appointment_date,
        symptoms=booking.symptoms,
        notes='\n'.join([p for p in visit_notes_parts if p]),
        status='OPEN',
        payment_method=(booking.payment_method or 'CASH').upper(),
        payment_status='PENDING',
        is_emergency=(visit_type == 'EMERGENCY'),
        created_by=current_user.id,
        currency='ILS',
        created_at=datetime.now(UTC),
    )
    db.session.add(visit)
    db.session.flush()

    booking.status = 'completed'
    booking.confirmed_at = booking.confirmed_at or datetime.now(UTC)
    safe_commit(db.session, error_message='database commit failed', reraise=True)

    try:
        queue_result = add_patient_to_queue_auto(visit.id, booking.department_id, booking.doctor_id)
        if isinstance(queue_result, tuple):
            q_success, q_msg = queue_result
        else:
            q_success, q_msg = queue_result, 'خطأ غير محدد'
        if q_success:
            flash(f'تمت إضافة المريض للطابور: {q_msg}', 'info')
        else:
            flash(f'تنبيه: لم يتم إضافة المريض للطابور ({q_msg})', 'warning')
    except Exception as queue_error:
        logging.warning(f'Could not add to queue from online booking: {queue_error!s}')

    flash('تم تحويل الحجز إلى زيارة بنجاح.', 'success')
    return redirect(url_for('reception.visits'))


@reception_bp.route('/appointments/<int:appointment_id>/checkin', methods=['POST'])
@login_required
@role_required('reception', 'super_admin', 'manager')
def checkin_appointment(appointment_id: int):
    try:
        appointment = get_tenant_record(Appointment, appointment_id)
    except TenantContextError:
        flash('الموعد غير موجود', 'error')
        return redirect(url_for('reception.appointments'))

    if appointment.status in {'CANCELLED', 'NO_SHOW', 'DONE', 'COMPLETED'}:
        flash('لا يمكن تحويل هذا الموعد إلى زيارة', 'warning')
        return redirect(url_for('reception.appointments'))

    if not appointment.department_id:
        flash('لا يمكن تحويل الموعد بدون تحديد قسم', 'warning')
        return redirect(url_for('reception.appointments'))

    if appointment.patient_id:
        try:
            patient = get_tenant_record(Patient, appointment.patient_id)
        except TenantContextError:
            patient = None
    else:
        patient = None
    if not patient:
        flash('المريض غير موجود', 'error')
        return redirect(url_for('reception.appointments'))

    marker = f'[APPOINTMENT:{appointment.id}]'
    appt_date = appointment.starts_at.date() if appointment.starts_at else datetime.now(UTC).date()
    existing_visit = (
        db.session.execute(
            select(Visit)
            .filter(
                Visit.visit_date == appt_date,
                Visit.patient_id == patient.id,
                Visit.notes.ilike(f'%{marker}%'),
            )
            .order_by(Visit.created_at.desc())
        )
        .scalars()
        .first()
    )
    if existing_visit:
        flash('تم تحويل هذا الموعد مسبقاً إلى زيارة', 'info')
        return redirect(url_for('reception.visits'))

    visit_notes_parts = []
    if appointment.notes:
        visit_notes_parts.append(appointment.notes)
    visit_notes_parts.append(marker)

    visit = Visit(
        patient_id=patient.id,
        department_id=appointment.department_id,
        doctor_id=appointment.doctor_id,
        visit_type='CONSULTATION',
        visit_date=appt_date,
        notes='\n'.join([p for p in visit_notes_parts if p]),
        status='OPEN',
        payment_method='CASH',
        payment_status='PENDING',
        is_emergency=False,
        created_by=current_user.id,
        currency='ILS',
        created_at=datetime.now(UTC),
    )
    db.session.add(visit)
    db.session.flush()

    if appointment.status in (AppointmentState.SCHEDULED, AppointmentState.CONFIRMED):
        # Check-in means the patient has arrived: move to CHECKED_IN, not CONFIRMED.
        appointment.status = AppointmentState.CHECKED_IN

    safe_commit(db.session, error_message='database commit failed', reraise=True)

    try:
        queue_result = add_patient_to_queue_auto(
            visit.id, appointment.department_id, appointment.doctor_id
        )
        if isinstance(queue_result, tuple):
            q_success, q_msg = queue_result
        else:
            q_success, q_msg = queue_result, 'خطأ غير محدد'
        if q_success:
            flash(f'تمت إضافة المريض للطابور: {q_msg}', 'info')
        else:
            flash(f'تنبيه: لم يتم إضافة المريض للطابور ({q_msg})', 'warning')
    except Exception as queue_error:
        logging.warning(f'Could not add to queue from appointment: {queue_error!s}')

    flash('تم تحويل الموعد إلى زيارة بنجاح.', 'success')
    return redirect(url_for('reception.visits'))

    # ---------------------------------------\n# HELPERS\n# ---------------------------------------\n\ndef _wants_json():
    """تحديد ما إذا كان الطلب يتوقع JSON (طلبات fetch)"""
    accept = (request.headers.get('Accept') or '').lower()
    xreq = (request.headers.get('X-Requested-With') or '').lower()
    return ('application/json' in accept) or (xreq == 'xmlhttprequest')


@reception_bp.route('/appointments')
@login_required
@role_required('reception', 'manager')
def appointments():
    """قائمة المواعيد - الوحدة المركزية"""

    # البحث والفلترة
    search = request.args.get('search', '')
    department_id = request.args.get('department_id', type=int)
    doctor_id = request.args.get('doctor_id', type=int)
    status = request.args.get('status', '')
    date_str = (request.args.get('date') or '').strip()

    query = Appointment.query.options(
        joinedload(Appointment.patient),
        joinedload(Appointment.doctor),
    )

    if search:
        query = query.join(Patient).filter(
            # These columns hold AES-GCM ciphertext, so an ilike on them can
            # never match: the same plaintext encrypts differently on every
            # write. Reception saw an empty list for every search. The blind
            # index plus the trigram table answer it.
            Patient.id.in_(Patient.search_ids(search, limit=1000))
        )

    if department_id:
        query = query.filter(Appointment.department_id == department_id)

    if doctor_id:
        query = query.filter(Appointment.doctor_id == doctor_id)

    if status:
        query = query.filter(Appointment.status == status)

    if date_str:
        try:
            from datetime import datetime as _dt

            d0 = _dt.strptime(date_str, '%Y-%m-%d').date()
            from sqlalchemy import func

            query = query.filter(func.date(Appointment.starts_at) == d0)
        except Exception as e:
            logging.warning(f'Error in {__name__}: {e}')
    per_page = request.args.get('per_page', type=int) or 50
    per_page = max(10, min(per_page, 200))
    page = request.args.get('page', type=int) or 1
    page = max(1, page)
    filtered_total = query.count()
    appointments = (
        query.order_by(Appointment.starts_at.desc())
        .limit(per_page)
        .offset((page - 1) * per_page)
        .all()
    )
    departments = db.session.execute(select(Department)).scalars().all()
    doctors = (
        db.session.execute(
            select(User).filter_by(role='doctor', is_active=True).order_by(User.full_name.asc())
        )
        .scalars()
        .all()
    )

    def _split_appt_notes(notes_text):
        base_lines = []
        appt_type = None
        symptoms = None
        for raw in (notes_text or '').splitlines():
            line = (raw or '').strip()
            if not line:
                continue
            if line.startswith('نوع الموعد:'):
                appt_type = line.replace('نوع الموعد:', '').strip() or appt_type
                continue
            if line.startswith('الأعراض:'):
                symptoms = line.replace('الأعراض:', '').strip() or symptoms
                continue
            base_lines.append(line)
        return '\n'.join(base_lines).strip() or None, appt_type, symptoms

    type_labels = {
        'first': 'زيارة أولى',
        'follow_up': 'متابعة',
        'consultation': 'استشارة',
        'emergency': 'طوارئ',
    }
    appt_meta = {}
    for a in appointments:
        base_notes, appt_type, symptoms = _split_appt_notes(getattr(a, 'notes', None))
        appt_meta[a.id] = {
            'appointment_type': appt_type,
            'appointment_type_label': type_labels.get((appt_type or '').strip().lower(), appt_type),
            'symptoms': symptoms,
            'base_notes': base_notes,
        }

    # إحصائيات ديناميكية حقيقية
    from sqlalchemy import func

    total_count = db.session.execute(select(func.count(Appointment.id))).scalar() or 0
    today_count = (
        db.session.execute(
            select(func.count(Appointment.id)).filter(
                func.date(Appointment.starts_at) == func.current_date()
            )
        ).scalar()
        or 0
    )
    confirmed_count = (
        db.session.execute(
            select(func.count(Appointment.id)).filter(
                Appointment.status == AppointmentState.CONFIRMED
            )
        ).scalar()
        or 0
    )
    pending_count = (
        db.session.execute(
            select(func.count(Appointment.id)).filter(
                Appointment.status == AppointmentState.SCHEDULED
            )
        ).scalar()
        or 0
    )

    appointments_json = [
        {
            'id': a.id,
            'patient': {'full_name': a.patient.full_name} if getattr(a, 'patient', None) else None,
            'doctor': {'full_name': a.doctor.full_name} if getattr(a, 'doctor', None) else None,
            'starts_at': a.starts_at.isoformat() if a.starts_at else None,
            'status': (a.status or '').lower(),
            'appointment_type': appt_meta.get(a.id, {}).get('appointment_type'),
        }
        for a in appointments
    ]

    return render_template(
        'reception/appointments.html',
        appointments=appointments,
        appointments_json=appointments_json,
        departments=departments,
        doctors=doctors,
        search=search,
        selected_department=department_id,
        selected_doctor=doctor_id,
        selected_status=status,
        selected_date=date_str,
        appt_meta=appt_meta,
        total_count=total_count,
        today_count=today_count,
        confirmed_count=confirmed_count,
        pending_count=pending_count,
        page=page,
        per_page=per_page,
        filtered_total=filtered_total,
    )


@reception_bp.route('/follow-ups')
@login_required
@role_required('reception', 'super_admin', 'manager')
def follow_ups():
    search = (request.args.get('search') or '').strip()
    status = (request.args.get('status') or '').strip().upper()
    date_str = (request.args.get('date') or '').strip()

    query = select(FollowUpRequest)

    if search:
        # Correlate through FollowUpRequest.patient_id, not Patient.id. Naming the
        # Patient entity here put `patients` into the FROM clause beside
        # follow_up_requests with nothing joining them, so the two were cross
        # joined and the filter matched once per patient in the search result --
        # every follow-up came back once per hit, and the list showed duplicates.
        # The FK column needs only the id list, so patients stays out of the query.
        query = query.filter(
            # Encrypted columns: contains() on ciphertext never matches either.
            FollowUpRequest.patient_id.in_(Patient.search_ids(search, limit=1000))
        )

    if status:
        query = query.filter(FollowUpRequest.status == status)

    if date_str:
        try:
            from datetime import datetime as _dt

            d0 = _dt.strptime(date_str, '%Y-%m-%d').date()
            query = query.filter(FollowUpRequest.suggested_date == d0)
        except Exception as e:
            logging.warning(f'Error in {__name__}: {e}')
    followups = (
        db.session.execute(
            query.order_by(
                FollowUpRequest.suggested_date.asc(), FollowUpRequest.created_at.desc()
            ).limit(500)
        )
        .scalars()
        .all()
    )

    return render_template(
        'reception/follow_ups.html',
        followups=followups,
        search=search,
        selected_status=status,
        selected_date=date_str,
    )


@reception_bp.route('/appointments/<int:appointment_id>/confirm', methods=['POST'])
@login_required
@role_required('reception', 'super_admin', 'manager')
def confirm_appointment(appointment_id: int):
    try:
        appointment = get_tenant_record(Appointment, appointment_id)
    except TenantContextError:
        return jsonify({'success': False, 'message': 'الموعد غير موجود'}), 404
    if appointment.status in {'CANCELLED', 'NO_SHOW', 'DONE'}:
        return jsonify({'success': False, 'message': 'لا يمكن تأكيد هذا الموعد'}), 400
    appointment.status = AppointmentState.CONFIRMED
    appointment.updated_at = datetime.now(UTC)
    safe_commit(db.session, error_message='database commit failed', reraise=True)
    return jsonify({'success': True})


@reception_bp.route('/appointments/<int:appointment_id>/cancel', methods=['POST'])
@login_required
@role_required('reception', 'super_admin', 'manager')
def cancel_appointment(appointment_id: int):
    try:
        appointment = get_tenant_record(Appointment, appointment_id)
    except TenantContextError:
        return jsonify({'success': False, 'message': 'الموعد غير موجود'}), 404
    if appointment.status == AppointmentState.DONE:
        return jsonify({'success': False, 'message': 'لا يمكن إلغاء موعد مكتمل'}), 400
    appointment.status = AppointmentState.CANCELLED
    appointment.updated_at = datetime.now(UTC)
    safe_commit(db.session, error_message='database commit failed', reraise=True)
    return jsonify({'success': True})


@reception_bp.route('/appointments/<int:appointment_id>/no-show', methods=['POST'])
@login_required
@role_required('reception', 'super_admin', 'manager')
def no_show_appointment(appointment_id: int):
    try:
        appointment = get_tenant_record(Appointment, appointment_id)
    except TenantContextError:
        return jsonify({'success': False, 'message': 'الموعد غير موجود'}), 404
    if appointment.status in {'CANCELLED', 'DONE'}:
        return jsonify({'success': False, 'message': 'لا يمكن وضع هذه الحالة'}), 400
    appointment.status = AppointmentState.NO_SHOW
    appointment.updated_at = datetime.now(UTC)
    safe_commit(db.session, error_message='database commit failed', reraise=True)
    return jsonify({'success': True})


@reception_bp.route('/create_appointment', methods=['GET', 'POST'])
@login_required
@role_required('reception', 'manager')
def create_appointment():
    """إنشاء موعد جديد - الوحدة المركزية"""

    if request.method == 'POST':
        try:
            from datetime import datetime, timedelta

            # دمج التاريخ والوقت
            appointment_date = request.form.get('appointment_date')
            appointment_time = request.form.get('appointment_time')
            starts_at = datetime.strptime(
                f'{appointment_date} {appointment_time}', '%Y-%m-%d %H:%M'
            )

            # حقول إضافية من الواجهة: نوع الموعد، المدة، الأعراض
            appointment_type = (request.form.get('appointment_type') or '').strip() or None
            duration_raw = request.form.get('duration')
            duration_minutes = (
                int(duration_raw) if duration_raw and str(duration_raw).isdigit() else 30
            )
            symptoms = (request.form.get('symptoms') or '').strip() or None
            ends_at = starts_at + timedelta(minutes=duration_minutes)

            # دمج الملاحظات مع نوع الموعد والأعراض لضمان حفظها بدون تغيير المخطط
            base_notes = (request.form.get('notes') or '').strip()
            extra_parts = []
            if appointment_type:
                extra_parts.append(f'نوع الموعد: {appointment_type}')
            if symptoms:
                extra_parts.append(f'الأعراض: {symptoms}')
            combined_notes = base_notes
            if extra_parts:
                combined_notes = (base_notes + '\n' + '\n'.join(extra_parts)).strip()

            from app.modules.workflows.appointment import AppointmentService

            _doctor_id = request.form.get('doctor_id', type=int)
            if _doctor_id and AppointmentService.check_double_booking(
                _doctor_id, starts_at, ends_at
            ):
                flash('الطبيب لديه موعد متداخل في هذا الوقت', 'error')
                return redirect(url_for('reception.create_appointment'))

            appointment = Appointment(
                patient_id=request.form.get('patient_id'),
                doctor_id=request.form.get('doctor_id'),
                department_id=request.form.get('department_id'),
                starts_at=starts_at,
                ends_at=ends_at,
                notes=combined_notes,
                created_by=current_user.id,
            )

            db.session.add(appointment)
            db.session.flush()

            follow_up_id = request.form.get('follow_up_id')
            follow_up_id = (
                int(follow_up_id) if follow_up_id and str(follow_up_id).isdigit() else None
            )
            if follow_up_id:
                try:
                    fu = get_tenant_record(FollowUpRequest, follow_up_id)
                    if fu.status in {'PENDING'}:
                        fu.status = 'SCHEDULED'
                        fu.appointment_id = appointment.id
                        fu.updated_at = datetime.now(UTC)
                except TenantContextError:
                    pass

            safe_commit(db.session, error_message='database commit failed', reraise=True)

            if _wants_json():
                return jsonify({'success': True, 'appointment_id': appointment.id})
            flash('تم إنشاء الموعد بنجاح.', 'success')
            return redirect(url_for('reception.appointments'))

        except Exception:
            safe_rollback(db.session, error_message='database rollback')
            if _wants_json():
                return jsonify(
                    {
                        'success': False,
                        'message': 'تعذر إنشاء الموعد، يرجى التحقق من البيانات والمحاولة مرة أخرى',
                    }
                ), 400
            flash('تعذر إنشاء الموعد، يرجى التحقق من البيانات والمحاولة مرة أخرى', 'error')
            logging.exception('Error creating appointment')

    # جلب البيانات المطلوبة للنموذج
    patients = db.session.execute(select(Patient)).scalars().all()
    departments = db.session.execute(select(Department).filter_by(is_active=True)).scalars().all()
    doctors = (
        db.session.execute(select(User).filter_by(role='doctor', is_active=True)).scalars().all()
    )
    from datetime import date

    preselected_patient_id = request.args.get('patient_id', type=int)
    preset_department_id = request.args.get('department_id', type=int)
    preset_doctor_id = request.args.get('doctor_id', type=int)
    preset_date = (request.args.get('date') or '').strip() or None
    preset_type = (request.args.get('type') or '').strip() or None
    preset_duration = (request.args.get('duration') or '').strip() or None
    preset_symptoms = (request.args.get('symptoms') or '').strip() or None
    preset_notes = (request.args.get('notes') or '').strip() or None
    follow_up_id = request.args.get('follow_up_id', type=int)
    today = date.today()
    return render_template(
        'reception/create_appointment.html',
        patients=patients,
        departments=departments,
        doctors=doctors,
        patient_id=preselected_patient_id,
        preset_department_id=preset_department_id,
        preset_doctor_id=preset_doctor_id,
        preset_date=preset_date,
        preset_type=preset_type,
        preset_duration=preset_duration,
        preset_symptoms=preset_symptoms,
        preset_notes=preset_notes,
        follow_up_id=follow_up_id,
        today=today,
    )


@reception_bp.route('/view_appointment/<int:appointment_id>')
@login_required
@role_required('reception', 'manager')
def view_appointment(appointment_id):
    """عرض تفاصيل الموعد - الوحدة المركزية"""

    appointment = db.session.get(Appointment, appointment_id)
    if not appointment:
        flash('الموعد غير موجود', 'error')
        return redirect(url_for('reception.queue_management'))
    appt_type = None
    symptoms = None
    base_notes_lines = []
    for raw in (appointment.notes or '').splitlines():
        line = (raw or '').strip()
        if not line:
            continue
        if line.startswith('نوع الموعد:'):
            appt_type = line.replace('نوع الموعد:', '').strip() or appt_type
            continue
        if line.startswith('الأعراض:'):
            symptoms = line.replace('الأعراض:', '').strip() or symptoms
            continue
        base_notes_lines.append(line)
    base_notes = '\n'.join(base_notes_lines).strip() or None
    return render_template(
        'reception/view_appointment.html',
        appointment=appointment,
        appt_type=appt_type,
        symptoms=symptoms,
        base_notes=base_notes,
    )


@reception_bp.route('/edit_appointment/<int:appointment_id>', methods=['GET', 'POST'])
@login_required
@role_required('reception', 'manager')
def edit_appointment(appointment_id):
    """تعديل الموعد - الوحدة المركزية"""

    try:
        appointment = get_tenant_record(Appointment, appointment_id)
    except TenantContextError:
        flash('الموعد غير موجود', 'error')
        return redirect(url_for('reception.queue_management'))

    if request.method == 'POST':
        try:
            from datetime import datetime, timedelta

            appointment_date = request.form.get('appointment_date')
            appointment_time = request.form.get('appointment_time')
            starts_at = datetime.strptime(
                f'{appointment_date} {appointment_time}', '%Y-%m-%d %H:%M'
            )

            duration_raw = request.form.get('duration')
            duration_minutes = (
                int(duration_raw) if duration_raw and str(duration_raw).isdigit() else 30
            )
            ends_at = starts_at + timedelta(minutes=duration_minutes)

            appointment.doctor_id = request.form.get('doctor_id')
            appointment.department_id = request.form.get('department_id')
            from app.modules.workflows.appointment import AppointmentService

            _doctor_id = request.form.get('doctor_id', type=int)
            if _doctor_id and AppointmentService.check_double_booking(
                _doctor_id, starts_at, ends_at, exclude_id=appointment.id
            ):
                flash('الطبيب لديه موعد متداخل في هذا الوقت', 'error')
                return redirect(
                    url_for('reception.edit_appointment', appointment_id=appointment.id)
                )
            appointment.starts_at = starts_at
            appointment.ends_at = ends_at

            appointment_type = (request.form.get('appointment_type') or '').strip() or None
            symptoms = (request.form.get('symptoms') or '').strip() or None

            def _split_appt_notes(notes_text):
                base_lines = []
                for raw in (notes_text or '').splitlines():
                    line = (raw or '').strip()
                    if not line:
                        continue
                    if line.startswith('نوع الموعد:') or line.startswith('الأعراض:'):
                        continue
                    base_lines.append(line)
                return '\n'.join(base_lines).strip() or None

            base_notes = _split_appt_notes((request.form.get('notes') or '').strip())
            extra_parts = []
            if appointment_type:
                extra_parts.append(f'نوع الموعد: {appointment_type}')
            if symptoms:
                extra_parts.append(f'الأعراض: {symptoms}')
            combined_notes = base_notes or ''
            if extra_parts:
                combined_notes = (combined_notes + '\n' + '\n'.join(extra_parts)).strip()
            appointment.notes = combined_notes or None

            safe_commit(db.session, error_message='database commit failed', reraise=True)
            flash('تم تحديث الموعد بنجاح.', 'success')
            return redirect(url_for('reception.view_appointment', appointment_id=appointment_id))

        except Exception:
            safe_rollback(db.session, error_message='database rollback')
            flash('تعذر تحديث الموعد، يرجى التحقق من البيانات والمحاولة مرة أخرى', 'error')
            logging.exception('Error updating appointment')

    patients = db.session.execute(select(Patient)).scalars().all()
    departments = db.session.execute(select(Department).filter_by(is_active=True)).scalars().all()
    doctors = (
        db.session.execute(select(User).filter_by(role='doctor', is_active=True)).scalars().all()
    )

    appt_type = None
    symptoms = None
    base_notes_lines = []
    for raw in (appointment.notes or '').splitlines():
        line = (raw or '').strip()
        if not line:
            continue
        if line.startswith('نوع الموعد:'):
            appt_type = line.replace('نوع الموعد:', '').strip() or appt_type
            continue
        if line.startswith('الأعراض:'):
            symptoms = line.replace('الأعراض:', '').strip() or symptoms
            continue
        base_notes_lines.append(line)

    appt_notes_base = '\n'.join(base_notes_lines).strip()
    time_value = appointment.starts_at.strftime('%H:%M') if appointment.starts_at else ''
    date_value = appointment.starts_at.strftime('%Y-%m-%d') if appointment.starts_at else ''
    duration_value = 30
    try:
        if appointment.starts_at and appointment.ends_at:
            duration_value = int(
                max(0, (appointment.ends_at - appointment.starts_at).total_seconds()) // 60
            )
    except Exception:
        duration_value = 30

    return render_template(
        'reception/create_appointment.html',
        patients=patients,
        departments=departments,
        doctors=doctors,
        appointment=appointment,
        patient_id=appointment.patient_id,
        preset_department_id=appointment.department_id,
        preset_doctor_id=appointment.doctor_id,
        preset_date=date_value,
        preset_time=time_value,
        preset_type=(appt_type or ''),
        preset_duration=str(duration_value),
        preset_symptoms=(symptoms or ''),
        preset_notes=(appt_notes_base or ''),
        mode='edit',
    )


# API endpoints للاستقبال


@reception_bp.route('/api/available-times')
@login_required
@role_required_json('reception', 'manager')
def api_available_times():
    """API لجلب الأوقات المتاحة"""

    doctor_id = request.args.get('doctor_id', type=int)
    date_str = request.args.get('date')

    if not doctor_id or not date_str:
        return jsonify({'success': False, 'message': 'معاملات مطلوبة'}), 400

    # جلب المواعيد الموجودة للطبيب في التاريخ المحدد
    try:
        from datetime import datetime

        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except Exception:
        return jsonify({'success': False, 'message': 'تنسيق التاريخ غير صحيح'}), 400

    start_of_day = datetime.combine(target_date, datetime.min.time())
    end_of_day = datetime.combine(target_date, datetime.max.time())

    existing_appointments = (
        db.session.execute(
            select(Appointment).filter(
                Appointment.doctor_id == doctor_id,
                Appointment.starts_at >= start_of_day,
                Appointment.starts_at <= end_of_day,
                Appointment.status.in_([AppointmentState.SCHEDULED, AppointmentState.CONFIRMED]),
            )
        )
        .scalars()
        .all()
    )

    # الأوقات المتاحة (من 8 صباحاً إلى 5 مساءً)
    available_times = []
    for hour in range(8, 17):
        for minute in [0, 30]:
            slot_str = f'{hour:02d}:{minute:02d}'
            is_available = True

            for appointment in existing_appointments:
                if appointment.starts_at.strftime('%H:%M') == slot_str:
                    is_available = False
                    break

            if is_available:
                available_times.append(slot_str)

    return jsonify({'success': True, 'available_times': available_times})


# --- Scheduling enhancements ---

from datetime import timedelta

from flask import g
from flask_login import login_required

from routes.reception import reception_bp
from services import waitlist_service
from utils.decorators import role_required


@reception_bp.route('/appointments/recurring', methods=['POST', 'GET'])
@reception_bp.route('/recurring-appointments', methods=['POST', 'GET'])
@login_required
@role_required('reception', 'admin', 'manager', 'doctor')
def recurring_appointments():
    tenant_id = getattr(g, 'tenant_id', None)
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        if not data and request.form:
            data = request.form.to_dict()
        try:
            patient_id = int(data.get('patient_id'))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'patient_id required'}), 400
        patient = db.session.get(Patient, patient_id)
        if patient is None or (
            tenant_id is not None and getattr(patient, 'tenant_id', None) != tenant_id
        ):
            return jsonify({'success': False, 'error': 'Patient not found'}), 404
        try:
            starts_at = datetime.fromisoformat(str(data.get('starts_at')).replace('Z', '+00:00'))
        except Exception:
            return jsonify({'success': False, 'error': 'starts_at required (ISO)'}), 400
        try:
            count = int(data.get('count', 1) or 1)
        except (TypeError, ValueError):
            count = 1
        count = max(count, 1)
        count = min(count, 52)
        try:
            interval_days = int(data.get('interval_days', 7) or 7)
        except (TypeError, ValueError):
            interval_days = 7
        interval_days = max(interval_days, 1)
        doctor_id = data.get('doctor_id')
        department_id = data.get('department_id')
        duration = data.get('duration_minutes')
        created = []
        try:
            for i in range(count):
                ap = Appointment(
                    tenant_id=tenant_id,
                    patient_id=patient_id,
                    doctor_id=int(doctor_id) if doctor_id not in (None, '') else None,
                    department_id=int(department_id) if department_id not in (None, '') else None,
                    starts_at=starts_at + timedelta(days=i * interval_days),
                    ends_at=(
                        starts_at + timedelta(days=i * interval_days, minutes=int(duration))
                        if duration not in (None, '')
                        else None
                    ),
                    status='SCHEDULED',
                    notes=data.get('notes'),
                    created_by=getattr(current_user, 'id', None),
                )
                db.session.add(ap)
                db.session.flush()
                created.append(ap.to_dict())
            db.session.commit()
        except Exception:
            db.session.rollback()
            import logging

            logging.exception('Error creating recurring appointments')
            return jsonify({'success': False, 'error': 'Internal server error'}), 500
        return jsonify({'success': True, 'created': created, 'count': len(created)}), 201
    # GET: list recent appointments for tenant
    q = select(Appointment).order_by(Appointment.starts_at.desc()).limit(50)
    if tenant_id is not None:
        q = q.filter(Appointment.tenant_id == tenant_id)
    items = db.session.execute(q).scalars().all()
    return jsonify({'success': True, 'appointments': [a.to_dict() for a in items]})


def _waitlist_error(exc):
    return jsonify({'success': False, 'error': exc.message, **exc.extra}), exc.status


@reception_bp.route('/appointments/waitlist', methods=['GET', 'POST'])
@reception_bp.route('/waitlist', methods=['GET', 'POST'])
@login_required
@role_required('reception', 'admin', 'manager', 'doctor')
def waitlist_management():
    tenant_id = getattr(g, 'tenant_id', None)
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        if not data and request.form:
            data = request.form.to_dict()
        try:
            entry = waitlist_service.add_to_waitlist(
                patient_id=data.get('patient_id'),
                doctor_id=data.get('doctor_id'),
                department_id=data.get('department_id'),
                preferred_time=data.get('preferred_time'),
                notes=data.get('notes'),
                tenant_id=tenant_id,
                created_by_id=getattr(current_user, 'id', None),
            )
        except waitlist_service.WaitlistError as exc:
            return _waitlist_error(exc)
        return jsonify({'success': True, 'data': entry}), 201
    status_filter = request.args.get('status')
    items = waitlist_service.list_waitlist(tenant_id=tenant_id, status=status_filter)
    return jsonify({'success': True, 'waitlist': items, 'count': len(items)})


@reception_bp.route('/appointments/waitlist/<int:entry_id>', methods=['DELETE', 'POST'])
@login_required
@role_required('reception', 'admin', 'manager')
def remove_waitlist_entry(entry_id: int):
    tenant_id = getattr(g, 'tenant_id', None)
    try:
        waitlist_service.cancel_waitlist_entry(entry_id, tenant_id)
    except waitlist_service.WaitlistError as exc:
        return _waitlist_error(exc)
    return jsonify({'success': True})


@reception_bp.route('/appointments/waitlist/<int:entry_id>/cancel', methods=['POST'])
@login_required
@role_required('reception', 'admin', 'manager')
def cancel_waitlist_entry(entry_id: int):
    tenant_id = getattr(g, 'tenant_id', None)
    try:
        entry = waitlist_service.cancel_waitlist_entry(entry_id, tenant_id)
    except waitlist_service.WaitlistError as exc:
        return _waitlist_error(exc)
    return jsonify({'success': True, 'data': entry})


@reception_bp.route('/appointments/waitlist/<int:entry_id>/notify', methods=['POST'])
@login_required
@role_required('reception', 'admin', 'manager')
def notify_waitlist_entry(entry_id: int):
    tenant_id = getattr(g, 'tenant_id', None)
    try:
        entry, queued = waitlist_service.notify_waitlist_entry(
            entry_id, tenant_id, getattr(current_user, 'id', None)
        )
    except waitlist_service.WaitlistError as exc:
        return _waitlist_error(exc)
    return jsonify({'success': True, 'data': entry, 'sms_queued': queued})


@reception_bp.route('/appointments/waitlist/<int:entry_id>/convert', methods=['POST'])
@login_required
@role_required('reception', 'admin', 'manager', 'doctor')
def convert_waitlist_entry(entry_id: int):
    tenant_id = getattr(g, 'tenant_id', None)
    data = request.get_json(silent=True) or {}
    try:
        appointment, entry = waitlist_service.convert_waitlist_entry(
            entry_id, tenant_id, data.get('starts_at'), getattr(current_user, 'id', None)
        )
    except waitlist_service.WaitlistError as exc:
        return _waitlist_error(exc)
    return jsonify({'success': True, 'appointment': appointment, 'data': entry}), 201


@reception_bp.route('/appointments/reminders', methods=['GET', 'POST'])
@reception_bp.route('/appointment-reminders', methods=['GET', 'POST'])
@login_required
@role_required('reception', 'admin', 'manager')
def appointment_reminders():
    tenant_id = getattr(g, 'tenant_id', None)
    if request.method == 'POST':
        try:
            from services.notification_service import NotificationService

            result = NotificationService.send_appointment_reminders(tenant_id=tenant_id)
            return jsonify({'success': True, 'data': result})
        except Exception:
            import logging

            logging.exception('Error sending appointment reminders')
            return jsonify({'success': False, 'error': 'Internal server error'}), 500
    return jsonify({'success': True, 'message': 'Use POST to send reminders'})


@reception_bp.route('/appointments/no-shows', methods=['GET'])
@reception_bp.route('/no-shows', methods=['GET'])
@login_required
@role_required('reception', 'admin', 'manager', 'doctor')
def no_show_list():
    tenant_id = getattr(g, 'tenant_id', None)
    q = select(Appointment).filter(Appointment.status == 'NO_SHOW')
    if tenant_id is not None:
        q = q.filter(Appointment.tenant_id == tenant_id)
    items = db.session.execute(q.order_by(Appointment.starts_at.desc()).limit(100)).scalars().all()
    return jsonify(
        {'success': True, 'appointments': [a.to_dict() for a in items], 'count': len(items)}
    )
