"""
مسارات الحجز عن بعد - Online Booking Routes
Medical System Online Booking Routes
"""

import logging
import secrets
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user
from sqlalchemy import select

from app.core.rate_limiter import rate_limit
from app.core.tenant.models import Tenant
from app.extensions import db
from models.appointment import Appointment
from models.department import Department
from models.online_booking import OnlineBooking, PaymentTransaction
from models.patient import Patient
from models.patient_account import PatientAccount
from models.user import StaffAbsence, StaffWorkSchedule, User
from utils.db_safety import safe_commit, safe_rollback
from utils.tenant_query import TenantContextError, get_tenant_record


def _user_email_exists(email: str) -> bool:
    """Whether any user already uses *email*.

    ``User.email`` is encrypted, so ``filter_by(email=...)`` can never match: the
    ciphertext of the same address differs on every write. The comparison is done
    in Python over the candidate set instead, which is correct and bounded
    because it only ever runs during signup or booking validation.
    """
    from models.user import User

    if not email:
        return False
    wanted = email.strip().casefold()
    if not wanted:
        return False
    return any(
        u.email and u.email.strip().casefold() == wanted
        for u in db.session.execute(select(User)).scalars().all()
    )


booking_bp = Blueprint('booking', __name__)


def _extract_meeting_link(notes):
    if not notes:
        return None
    for part in notes.split():
        if part.startswith('MEET:'):
            return part.replace('MEET:', '')
    return None


def _resolve_booking_fee(booking):
    from models.pricing import DoctorPricing

    tier_map = {'follow_up': 'follow_up', 'emergency': 'emergency'}
    tier = tier_map.get((booking.visit_type or '').strip().lower(), 'consultation')
    pricing = (
        db.session.execute(
            select(DoctorPricing)
            .filter(
                DoctorPricing.doctor_id == booking.doctor_id,
                DoctorPricing.is_active,
            )
            .order_by(DoctorPricing.effective_from.desc())
        )
        .scalars()
        .first()
        if booking.doctor_id
        else None
    )
    if pricing:
        fee = pricing.get_price(tier)
        if fee is not None:
            return Decimal(str(fee)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return Decimal(str(booking.payment_amount or 0)).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP
    )


@booking_bp.route('/register', methods=['GET', 'POST'])
@rate_limit(max_requests=10, window_seconds=3600, namespace='booking_public')
def register():
    if request.method == 'POST':
        try:
            full_name = (request.form.get('full_name') or '').strip()
            phone = (request.form.get('phone') or '').strip()
            email = (request.form.get('email') or '').strip() or None
            national_id = (request.form.get('national_id') or '').strip() or None
            password = (request.form.get('password') or '').strip()

            if not full_name:
                raise ValueError('الاسم مطلوب')
            if not phone:
                raise ValueError('رقم الهاتف مطلوب')
            if not password:
                raise ValueError('كلمة المرور مطلوبة')

            if not email:
                import uuid

                email = f'patient_{phone}_{uuid.uuid4().hex[:6]}@booking.local'

            if _user_email_exists(email):
                raise ValueError('البريد الإلكتروني مستخدم مسبقاً')

            base_username = f'patient_{phone}'.replace('+', '').replace(' ', '')
            username = base_username
            i = 0
            while db.session.execute(select(User).filter_by(username=username)).scalars().first():
                i += 1
                username = f'{base_username}_{i}'

            parts = [p for p in full_name.split(' ') if p]
            first_name = parts[0] if parts else full_name
            last_name = ' '.join(parts[1:]) if len(parts) > 1 else '-'

            patient = None
            tenant_id = getattr(g, 'tenant_id', None) if g else None
            if national_id:
                # Blind index: comparing the encrypted column can never match,
                # so this lookup silently returned nothing for every booking.
                patient = Patient.find_by_national_id(national_id, tenant_id=tenant_id)
            if not patient and phone:
                patient = Patient.find_by_phone(phone, tenant_id=tenant_id)
            if not patient:
                patient = Patient(
                    first_name=first_name, last_name=last_name, national_id=national_id, phone=phone
                )
                db.session.add(patient)
                db.session.flush()

            user = User(
                username=username,
                email=email,
                full_name=full_name,
                role='patient',
                phone=phone,
                is_active=True,
            )
            user.set_password(password)
            db.session.add(user)
            db.session.flush()

            existing_link = (
                db.session.execute(select(PatientAccount).filter_by(patient_id=patient.id))
                .scalars()
                .first()
            )
            if existing_link:
                raise ValueError('هذا المريض مرتبط بحساب آخر')
            db.session.add(
                PatientAccount(
                    user_id=user.id,
                    patient_id=patient.id,
                    tenant_id=patient.tenant_id or getattr(user, 'tenant_id', None),
                )
            )
            safe_commit(db.session, error_message='database commit failed', reraise=True)

            login_user(user, remember=True)
            flash('تم إنشاء الحساب بنجاح', 'success')
            return redirect(url_for('booking.dashboard_portal'))
        except Exception:
            safe_rollback(db.session, error_message='database rollback')
            flash('تعذر إنشاء الحساب، يرجى التحقق من البيانات والمحاولة مرة أخرى', 'error')

    return render_template('booking/register.html')


@booking_bp.route('/dashboard')
@login_required
def dashboard_portal():
    if current_user.role not in [
        'patient',
        'doctor',
        'accountant',
        'admin',
        'super_admin',
        'manager',
        'reception',
    ]:
        flash('ليس لديك صلاحية للوصول إلى هذه الصفحة', 'error')
        return redirect(url_for('main.dashboard'))

    link = (
        db.session.execute(select(PatientAccount).filter_by(user_id=current_user.id))
        .scalars()
        .first()
        if current_user.role == 'patient'
        else None
    )
    patient = db.session.get(Patient, link.patient_id) if link else None

    is_staff_view = current_user.role in (
        'admin',
        'manager',
        'super_admin',
        'reception',
        'doctor',
        'accountant',
    )
    bookings = []
    if is_staff_view:
        # Clinics without reception still need to see the bookings their
        # appointments module collected.
        bookings = (
            db.session.execute(
                select(OnlineBooking)
                .filter(OnlineBooking.tenant_id == g.tenant_id)
                .order_by(OnlineBooking.created_at.desc())
                .limit(100)
            )
            .scalars()
            .all()
        )
    elif patient:
        bookings = (
            db.session.execute(
                select(OnlineBooking)
                .filter(OnlineBooking.patient_id == patient.id)
                .order_by(OnlineBooking.created_at.desc())
                .limit(50)
            )
            .scalars()
            .all()
        )

    return render_template(
        'booking/dashboard.html',
        patient=patient,
        bookings=bookings,
        is_staff_view=is_staff_view,
    )


@booking_bp.route('/cancel/<int:booking_id>', methods=['POST'])
@login_required
def cancel_booking(booking_id):
    # Allow staff (reception, admin, manager, doctor) to cancel any booking.
    # Patients can only cancel their own bookings via PatientAccount link.
    is_staff = current_user.role in {'reception', 'admin', 'manager', 'doctor'}

    # Authorization: determine booking and validate access
    if is_staff:
        # Staff can cancel any booking
        booking = db.session.get(OnlineBooking, booking_id)
        if not booking:
            if request.accept_mimetypes.best == 'application/json':
                return jsonify({'success': False, 'message': 'الحجز غير موجود'}), 404
            flash('الحجز غير موجود', 'error')
            return redirect(url_for('booking.dashboard_portal'))
    else:
        # Patient path: must be patient role and have linked PatientAccount
        if current_user.role != 'patient':
            if request.accept_mimetypes.best == 'application/json':
                return jsonify({'success': False, 'message': 'غير مصرح'}), 403
            flash('ليس لديك صلاحية', 'error')
            return redirect(url_for('booking.dashboard_portal'))

        link = (
            db.session.execute(select(PatientAccount).filter_by(user_id=current_user.id))
            .scalars()
            .first()
        )
        if not link:
            if request.accept_mimetypes.best == 'application/json':
                return jsonify({'success': False, 'message': 'لا يوجد حساب مريض مرتبط'}), 403
            flash('لا يوجد حساب مريض مرتبط', 'error')
            return redirect(url_for('booking.dashboard_portal'))

        booking = db.session.get(OnlineBooking, booking_id)
        if not booking or booking.patient_id != link.patient_id:
            if request.accept_mimetypes.best == 'application/json':
                return jsonify({'success': False, 'message': 'الحجز غير موجود'}), 404
            flash('الحجز غير موجود', 'error')
            return redirect(url_for('booking.dashboard_portal'))

    # Shared cancellation logic for both staff and patient
    if not booking.can_be_cancelled():
        if request.accept_mimetypes.best == 'application/json':
            return jsonify({'success': False, 'message': 'لا يمكن إلغاء هذا الحجز حالياً'}), 409
        flash('لا يمكن إلغاء هذا الحجز', 'warning')
        return redirect(url_for('booking.dashboard_portal'))

    booking.status = 'cancelled'
    booking.cancelled_at = datetime.now(UTC)
    safe_commit(db.session, error_message='database commit failed', reraise=True)

    try:
        from services.notification_service import NotificationService

        actor_desc = f'بواسطة {current_user.role}' if is_staff else 'بواسطة المريض'

        NotificationService.send_notification(
            recipient_role='reception',
            title='إلغاء حجز',
            message=f'تم إلغاء الحجز {booking.booking_reference} {actor_desc}.',
            notification_type='warning',
            is_urgent=False,
        )
        if booking.email:
            NotificationService.add_to_notification_queue(
                user_id=current_user.id,
                notification_type='email',
                recipient=booking.email,
                subject='إلغاء حجز',
                content=f'تم إلغاء حجزك رقم {booking.booking_reference}.',
                priority='normal',
                scheduled_at=datetime.now(UTC),
            )
        NotificationService.send_notification(
            recipient_id=current_user.id,
            title='تم إلغاء الحجز',
            message=f'تم إلغاء حجزك رقم {booking.booking_reference}.',
            notification_type='info',
            is_urgent=False,
        )
    except Exception as e:
        logging.warning(f'Error in {__name__}: {e}')

    if request.accept_mimetypes.best == 'application/json':
        return jsonify({'success': True}), 200
    flash('تم إلغاء الحجز', 'success')
    return redirect(url_for('booking.dashboard_portal'))


@booking_bp.route('/convert-to-visit/<int:booking_id>', methods=['POST'])
@login_required
def convert_booking_to_visit(booking_id):
    """Turn a public booking into a visit from the booking dashboard itself."""
    if current_user.role not in {
        'reception',
        'admin',
        'manager',
        'doctor',
        'accountant',
        'super_admin',
    }:
        flash('ليس لديك صلاحية لتحويل الحجز', 'error')
        return redirect(url_for('booking.dashboard_portal'))

    booking = db.session.get(OnlineBooking, booking_id)
    if not booking or getattr(booking, 'tenant_id', None) != g.tenant_id:
        flash('الحجز غير موجود', 'error')
        return redirect(url_for('booking.dashboard_portal'))
    if (booking.status or '').lower() in {'cancelled', 'converted', 'expired'}:
        flash('لا يمكن تحويل هذا الحجز إلى زيارة', 'warning')
        return redirect(url_for('booking.dashboard_portal'))
    enabled_modules = getattr(g, 'enabled_modules', set()) or set()
    if enabled_modules and 'doctor' not in enabled_modules:
        flash('تحويل الحجز إلى زيارة يتطلب وحدة الطبيب في باقتك', 'warning')
        return redirect(url_for('booking.dashboard_portal'))

    from services.booking_conversion_service import OnlineBookingConversionService

    try:
        result = OnlineBookingConversionService.convert_to_visit(booking)
    except Exception:
        logging.exception('Error converting booking to visit')
        flash('تعذر تحويل الحجز إلى زيارة', 'error')
        return redirect(url_for('booking.dashboard_portal'))

    # The converted patient is in the clinic now — open the treatment screen
    # with the visit already started, just like a walk-in registration.
    from app.shared.enums import VisitState
    from models.medical_record import MedicalRecord
    from models.visit import Visit
    from services.visit_state_machine_service import VisitStateMachineService

    visit = db.session.get(Visit, result['visit_id'])
    if visit:
        for target in (VisitState.CHECKED_IN, VisitState.IN_PROGRESS):
            if VisitStateMachineService.can_transition(visit, target):
                VisitStateMachineService.transition(visit, target, actor=current_user)
        # Public bookings often arrive without a doctor assigned. Assign it
        # after the state transitions so no lifecycle hook can clear it.
        if not visit.doctor_id:
            visit.doctor_id = current_user.id
        db.session.add(
            MedicalRecord(
                patient_id=visit.patient_id,
                visit_id=visit.id,
                title='بدء العلاج',
                details=f'تم تحويل حجز وبدء العلاج بواسطة {current_user.full_name}',
                created_by=current_user.id,
            )
        )
        safe_commit(db.session, error_message='Failed to start converted visit')

    flash('تم تحويل الحجز وبدء العلاج مباشرة', 'success')
    return redirect(url_for('doctor.patient_details', visit_id=result['visit_id']))


@booking_bp.route('/clinics')
def clinic_directory():
    """Public clinic picker: choose the centre, then its departments/doctors."""
    from app.shared.enums import TenantStatus

    tenants = (
        db.session.execute(
            select(Tenant)
            .filter(
                Tenant.status.in_([TenantStatus.ACTIVE, TenantStatus.TRIAL]),
                Tenant.slug != 'platform',
            )
            .order_by(Tenant.name_ar.asc(), Tenant.name.asc())
        )
        .scalars()
        .all()
    )
    return render_template('booking/clinics.html', tenants=tenants)


@booking_bp.route('/')
def index():
    """صفحة الحجز الرئيسية"""
    try:
        # Scope the public booking page to the selected clinic. Without this,
        # a visitor who picked one clinic could see every tenant's departments.
        tenant_id = getattr(g, 'tenant_id', None)
        dept_q = select(Department).filter_by(is_active=True)
        doc_q = select(User).filter_by(role='doctor', is_active=True)
        if tenant_id:
            dept_q = dept_q.filter(Department.tenant_id == tenant_id)
            doc_q = doc_q.filter(User.tenant_id == tenant_id)
        departments = db.session.execute(dept_q).scalars().all()
        doctors = db.session.execute(doc_q).scalars().all()

        return render_template('booking/index.html', departments=departments, doctors=doctors)
    except Exception:
        logging.exception('Error loading booking page')
        flash('حدث خطأ في تحميل صفحة الحجز', 'error')
        return redirect(url_for('main.dashboard'))


@booking_bp.route('/create', methods=['GET', 'POST'])
@rate_limit(max_requests=10, window_seconds=3600, namespace='booking_public')
def create_booking():
    """إنشاء حجز جديد"""
    if request.method == 'POST':
        try:
            first_name = (request.form.get('first_name') or '').strip()
            last_name = (request.form.get('last_name') or '').strip()
            if not first_name and not last_name:
                patient_name = (request.form.get('patient_name') or '').strip()
                parts = [p for p in patient_name.split(' ') if p]
                if len(parts) == 0:
                    raise ValueError('اسم المريض مطلوب')
                if len(parts) == 1:
                    first_name = parts[0]
                    last_name = '-'
                else:
                    first_name = parts[0]
                    last_name = ' '.join(parts[1:])

            phone = (request.form.get('phone') or request.form.get('patient_phone') or '').strip()
            if not phone:
                raise ValueError('رقم الهاتف مطلوب')

            email = (
                request.form.get('email') or request.form.get('patient_email') or ''
            ).strip() or None
            national_id = (request.form.get('national_id') or '').strip() or None
            whatsapp = (request.form.get('whatsapp') or '').strip() or None
            reason = (request.form.get('reason') or '').strip() or None
            notes = (request.form.get('notes') or '').strip() or None

            if not national_id:
                raise ValueError('رقم الهوية مطلوب')
            if not whatsapp:
                raise ValueError('رقم الواتساب مطلوب')
            if not reason:
                raise ValueError('سبب الحجز مطلوب')
            if not notes:
                raise ValueError('الملاحظات مطلوبة')
            age_raw = (request.form.get('age') or '').strip()
            if not age_raw.isdigit() or not 1 <= int(age_raw) <= 120:
                raise ValueError('العمر مطلوب (من 1 إلى 120 سنة)')
            age = int(age_raw)

            department_id = request.form.get('department_id')
            department_id = int(department_id) if department_id else None
            if not department_id:
                raise ValueError('القسم مطلوب')

            doctor_id = request.form.get('doctor_id')
            doctor_id = int(doctor_id) if doctor_id else None

            date_str = request.form.get('appointment_date') or request.form.get('preferred_date')
            if not date_str:
                raise ValueError('تاريخ الموعد مطلوب')
            appointment_date = datetime.strptime(date_str, '%Y-%m-%d').date()

            time_str = (
                request.form.get('appointment_time') or request.form.get('preferred_time') or ''
            ).strip()
            if not time_str:
                raise ValueError('وقت الموعد مطلوب')
            try:
                appointment_time = datetime.strptime(time_str, '%H:%M').time()
            except ValueError:
                appointment_time = datetime.strptime(time_str, '%H:%M:%S').time()

            visit_type = (request.form.get('visit_type') or 'first').strip()
            if visit_type not in {'first', 'follow_up', 'emergency', 'telemedicine'}:
                visit_type = 'first'

            booking = OnlineBooking(
                booking_reference=OnlineBooking.generate_booking_reference(),
                confirmation_code=OnlineBooking.generate_confirmation_code(),
                first_name=first_name,
                last_name=last_name,
                phone=phone,
                whatsapp=whatsapp,
                email=email,
                national_id=national_id,
                age=age,
                department_id=department_id,
                doctor_id=doctor_id,
                appointment_date=appointment_date,
                appointment_time=appointment_time,
                visit_type=visit_type,
                reason=reason,
                notes=notes,
                status='pending',
            )

            try:
                if current_user.is_authenticated and current_user.role == 'patient':
                    link = (
                        db.session.execute(
                            select(PatientAccount).filter_by(user_id=current_user.id)
                        )
                        .scalars()
                        .first()
                    )
                    if link:
                        booking.patient_id = link.patient_id
                        booking.is_new_patient = False
                        booking.is_registered = True
            except Exception as e:
                logging.warning(f'Error in {__name__}: {e}')
            db.session.add(booking)
            safe_commit(db.session, error_message='database commit failed', reraise=True)

            if visit_type == 'telemedicine':
                meeting_token = secrets.token_urlsafe(8)
                meeting_link = (
                    url_for('booking.telemedicine_room', booking_id=booking.id, _external=True)
                    + f'?token={meeting_token}'
                )
                booking.notes = (booking.notes or '').strip()
                booking.notes = (
                    booking.notes + ' ' if booking.notes else ''
                ) + f'MEET:{meeting_link}'
                safe_commit(db.session, error_message='database commit failed', reraise=True)

            try:
                from services.notification_service import NotificationService

                dept = (
                    db.session.get(Department, booking.department_id)
                    if booking.department_id
                    else None
                )
                doctor = db.session.get(User, booking.doctor_id) if booking.doctor_id else None
                dt_str = f'{booking.appointment_date} {booking.appointment_time.strftime("%H:%M") if booking.appointment_time else ""}'.strip()
                msg = f'حجز جديد {booking.booking_reference} للمريض {booking.get_full_name()} بتاريخ {dt_str} في {dept.name_ar if dept else "القسم"} {("مع " + doctor.full_name) if doctor else ""}'.strip()
                NotificationService.send_notification(
                    recipient_role='reception',
                    title='حجز جديد',
                    message=msg,
                    notification_type='info',
                    is_urgent=False,
                )
                if booking.email:
                    queue_user_id = None
                    try:
                        queue_user_id = current_user.id if current_user.is_authenticated else None
                    except Exception:
                        queue_user_id = None
                    if not queue_user_id:
                        queue_user_id = doctor.id if doctor else None
                    if not queue_user_id:
                        any_user = db.session.execute(select(User)).scalars().first()
                        queue_user_id = any_user.id if any_user else 1
                    NotificationService.add_to_notification_queue(
                        user_id=queue_user_id,
                        notification_type='email',
                        recipient=booking.email,
                        subject='تأكيد حجز',
                        content=f'تم استلام حجزك رقم {booking.booking_reference} بتاريخ {dt_str}.',
                        priority='normal',
                        scheduled_at=datetime.now(UTC),
                    )
                if current_user.is_authenticated and current_user.role == 'patient':
                    NotificationService.send_notification(
                        recipient_id=current_user.id,
                        title='تم استلام الحجز',
                        message=f'تم استلام حجزك رقم {booking.booking_reference} بتاريخ {dt_str}.',
                        notification_type='success',
                        is_urgent=False,
                    )
            except Exception as e:
                logging.warning(f'Error in {__name__}: {e}')
            flash('تم إنشاء الحجز بنجاح', 'success')
            return redirect(
                url_for(
                    'booking.confirmation',
                    booking_id=booking.id,
                    code=booking.confirmation_code,
                )
            )

        except Exception:
            safe_rollback(db.session, error_message='database rollback')
            logging.exception('Error creating booking')
            flash('تعذر إنشاء الحجز، يرجى التحقق من البيانات والمحاولة مرة أخرى', 'error')

    preset_department_id = request.args.get('department_id', type=int)
    preset_doctor_id = request.args.get('doctor_id', type=int)
    preset_date = request.args.get('appointment_date') or None
    preset_time = request.args.get('appointment_time') or None

    patient_prefill = None
    if current_user.is_authenticated and current_user.role == 'patient':
        link = (
            db.session.execute(select(PatientAccount).filter_by(user_id=current_user.id))
            .scalars()
            .first()
        )
        if link:
            patient_prefill = db.session.get(Patient, link.patient_id)

    # جلب البيانات المطلوبة للنموذج — filter by the active tenant explicitly.
    # The tenant GUC is normally set by before_request, but this form is also
    # rendered from contexts where the GUC may lag; an explicit tenant_id keeps
    # the dropdown correct for day-one tenants with a single department.
    # Prefer the authenticated user's tenant (always set) over g.tenant_id,
    # which may not be populated on this blueprint's render path.
    tenant_id = getattr(g, 'tenant_id', None) or (
        current_user.tenant_id if getattr(current_user, 'is_authenticated', False) else None
    )
    dept_q = select(Department).filter_by(is_active=True)
    doc_q = select(User).filter_by(role='doctor', is_active=True)
    if tenant_id:
        dept_q = dept_q.filter(Department.tenant_id == tenant_id)
        doc_q = doc_q.filter(User.tenant_id == tenant_id)
    departments = db.session.execute(dept_q).scalars().all()
    doctors = db.session.execute(doc_q).scalars().all()

    return render_template(
        'booking/create.html',
        departments=departments,
        doctors=doctors,
        preset_department_id=preset_department_id,
        preset_doctor_id=preset_doctor_id,
        preset_date=preset_date,
        preset_time=preset_time,
        patient_prefill=patient_prefill,
    )


@booking_bp.route('/confirmation/<int:booking_id>')
def confirmation(booking_id):
    """Confirm a booking without forcing an account on the visitor.

    Public bookings are anonymous. Access is granted either by the private
    confirmation code carried in the redirect URL or by the owning patient
    account, so the page is not an IDOR on the numeric booking id.
    """
    try:
        try:
            booking = get_tenant_record(OnlineBooking, booking_id)
        except TenantContextError:
            abort(404)

        supplied_code = (request.args.get('code') or '').strip()
        allowed = bool(
            supplied_code
            and booking.confirmation_code
            and secrets.compare_digest(supplied_code, booking.confirmation_code)
        )
        if not allowed and current_user.is_authenticated and current_user.role == 'patient':
            link = (
                db.session.execute(select(PatientAccount).filter_by(user_id=current_user.id))
                .scalars()
                .first()
            )
            allowed = bool(link and booking.patient_id == link.patient_id)
        if not allowed:
            abort(403)

        meeting_link = _extract_meeting_link(booking.notes or '')
        return render_template(
            'booking/confirmation.html', booking=booking, meeting_link=meeting_link
        )
    except Exception:
        logging.exception('Error loading booking confirmation')
        flash('حدث خطأ في تحميل تأكيد الحجز', 'error')
        return redirect(url_for('booking.index'))


@booking_bp.route('/telemedicine/<int:booking_id>')
@login_required
def telemedicine_room(booking_id):
    try:
        try:
            booking = get_tenant_record(OnlineBooking, booking_id)
        except TenantContextError:
            abort(404)
        meeting_link = _extract_meeting_link(booking.notes or '')
        return render_template(
            'booking/telemedicine_room.html', booking=booking, meeting_link=meeting_link
        )
    except Exception:
        logging.exception('Error loading telemedicine room')
        flash('تعذر تحميل جلسة التطبيب عن بُعد', 'error')
        return redirect(url_for('booking.index'))


@booking_bp.route('/payment/<int:booking_id>', methods=['GET', 'POST'])
@rate_limit(max_requests=10, window_seconds=3600, namespace='booking_public')
def payment(booking_id):
    """دفع رسوم الحجز"""
    try:
        booking = get_tenant_record(OnlineBooking, booking_id)
    except TenantContextError:
        abort(404)

    if request.method == 'POST':
        try:
            expected_amount = _resolve_booking_fee(booking)
            try:
                amount_val = Decimal(str(request.form.get('amount', '')).strip())
            except Exception:
                amount_val = None
            if amount_val is None or abs(amount_val - expected_amount) > Decimal('0.01'):
                msg = 'المبلغ المطلوب غير مطابق'
                if request.accept_mimetypes.best == 'application/json':
                    return jsonify({'success': False, 'message': msg}), 400
                flash(msg, 'error')
                return redirect(url_for('booking.payment', booking_id=booking_id))

            payment_method = (request.form.get('payment_method') or 'CASH').strip().upper()

            # إنشاء معاملة دفع
            payment = PaymentTransaction(
                booking_id=booking_id,
                transaction_reference=PaymentTransaction.generate_transaction_reference(),
                amount=expected_amount,
                payment_method=payment_method,
                status='pending',
            )

            db.session.add(payment)
            safe_commit(db.session, error_message='database commit failed', reraise=True)

            flash('تم إنشاء معاملة الدفع بنجاح', 'success')
            return redirect(url_for('booking.confirmation', booking_id=booking_id))

        except Exception:
            safe_rollback(db.session, error_message='database rollback')
            logging.exception('Error processing payment')
            flash('تعذر معالجة الدفع حالياً، يرجى المحاولة مرة أخرى', 'error')

    return render_template('booking/payment.html', booking=booking)


@booking_bp.route('/api/available-doctors')
# Intentionally public — used for public booking flow without authentication
def api_available_doctors():
    """API لجلب الأطباء المتاحين مع تصفية حسب القسم ونوع الموعد (اختياري)"""
    try:
        department_id = request.args.get('department_id', type=int)
        request.args.get('appointment_type', type=str)

        query = select(User).where(User.role == 'doctor', User.is_active.is_(True))
        if department_id:
            query = query.where(User.department_id == department_id)

        # full_name is encrypted at rest, so SQL cannot order by it; use id for a
        # stable order. The caller can sort the decrypted names if it needs to.
        doctors = db.session.execute(query.order_by(User.id)).scalars().all()

        return jsonify(
            {
                'success': True,
                'doctors': [{'id': doctor.id, 'full_name': doctor.full_name} for doctor in doctors],
            }
        )

    except Exception:
        logging.exception('Error getting available doctors')
        return jsonify({'success': False, 'message': 'تعذر جلب الأطباء المتاحين حالياً'})


@booking_bp.route('/api/available-times')
# Intentionally public — used for public booking flow without authentication
def api_available_times():
    """API لجلب الأوقات المتاحة"""
    try:
        doctor_id = request.args.get('doctor_id', type=int)
        date_str = request.args.get('date')

        if not doctor_id or not date_str:
            return jsonify({'success': False, 'message': 'معاملات مطلوبة'}), 400

        date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()

        from sqlalchemy import func, inspect, select

        insp = inspect(db.engine)

        existing_appointments = (
            db.session.execute(
                select(Appointment).filter(
                    Appointment.doctor_id == doctor_id,
                    func.date(Appointment.starts_at) == date_obj,
                    Appointment.tenant_id == g.tenant_id
                    if hasattr(Appointment, 'tenant_id') and g.tenant_id
                    else True,
                )
            )
            .scalars()
            .all()
        )

        taken_times = set()
        for apt in existing_appointments:
            try:
                taken_times.add(apt.starts_at.strftime('%H:%M'))
            except Exception:
                continue

        available_times = []

        has_schedule = insp.has_table('staff_work_schedules')
        has_absence = insp.has_table('staff_absences')

        if has_absence:
            absent = (
                db.session.execute(
                    select(StaffAbsence).filter(
                        StaffAbsence.user_id == doctor_id,
                        StaffAbsence.start_date <= date_obj,
                        StaffAbsence.end_date >= date_obj,
                    )
                )
                .scalars()
                .first()
            )
            if absent:
                return jsonify({'success': True, 'available_times': []})

        if has_schedule:
            dow = date_obj.weekday()
            sched = (
                db.session.execute(
                    select(StaffWorkSchedule).filter(
                        StaffWorkSchedule.user_id == doctor_id,
                        StaffWorkSchedule.day_of_week == dow,
                        StaffWorkSchedule.is_active,
                    )
                )
                .scalars()
                .first()
            )
            if sched:
                start_hour = sched.start_time.hour
                end_hour = sched.end_time.hour
                for hour in range(start_hour, end_hour):
                    time_str = f'{hour:02d}:00'
                    if time_str not in taken_times:
                        available_times.append(time_str)
            else:
                for hour in range(9, 17):
                    time_str = f'{hour:02d}:00'
                    if time_str not in taken_times:
                        available_times.append(time_str)
        else:
            for hour in range(9, 17):
                time_str = f'{hour:02d}:00'
                if time_str not in taken_times:
                    available_times.append(time_str)

        return jsonify({'success': True, 'available_times': available_times})

    except Exception:
        logging.exception('Error getting available times')
        return jsonify({'success': False, 'message': 'تعذر جلب الأوقات المتاحة حالياً'})


@booking_bp.route('/api/smart-slots')
def api_smart_slots():
    try:
        doctor_id = request.args.get('doctor_id', type=int)
        date_str = request.args.get('date')
        if not doctor_id or not date_str:
            return jsonify({'success': False, 'message': 'معاملات مطلوبة'}), 400
        date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
        from sqlalchemy import func, inspect

        insp = inspect(db.engine)
        existing_appointments = (
            db.session.execute(
                select(Appointment).filter(
                    Appointment.doctor_id == doctor_id,
                    func.date(Appointment.starts_at) == date_obj,
                    Appointment.tenant_id == g.tenant_id
                    if hasattr(Appointment, 'tenant_id') and g.tenant_id
                    else True,
                )
            )
            .scalars()
            .all()
        )
        taken_times = set()
        for apt in existing_appointments:
            try:
                taken_times.add(apt.starts_at.strftime('%H:%M'))
            except Exception:
                continue
        available_times = []
        has_schedule = insp.has_table('staff_work_schedules')
        if has_schedule:
            dow = date_obj.weekday()
            sched = (
                db.session.execute(
                    select(StaffWorkSchedule).filter(
                        StaffWorkSchedule.user_id == doctor_id,
                        StaffWorkSchedule.day_of_week == dow,
                        StaffWorkSchedule.is_active,
                    )
                )
                .scalars()
                .first()
            )
            if sched:
                start_hour = sched.start_time.hour
                end_hour = sched.end_time.hour
            else:
                start_hour = 9
                end_hour = 17
        else:
            start_hour = 9
            end_hour = 17
        for hour in range(start_hour, end_hour):
            time_str = f'{hour:02d}:00'
            if time_str not in taken_times:
                available_times.append(time_str)
        suggested = []
        for t in available_times:
            if t.startswith('10') or t.startswith('11'):
                suggested.append(t)
        suggested = available_times[:3] if not suggested else suggested[:3]
        return jsonify(
            {'success': True, 'suggested_times': suggested, 'available_times': available_times}
        ), 200
    except Exception:
        logging.exception('Error getting smart slots')
        return jsonify({'success': False, 'message': 'تعذر اقتراح الأوقات'}), 500


# --- Scheduling enhancements (booking) ---

from datetime import timedelta

from flask_login import login_required

from routes.booking_routes import booking_bp
from utils.decorators import role_required


@booking_bp.route('/appointments/recurring', methods=['POST', 'GET'])
@booking_bp.route('/recurring-appointments', methods=['POST', 'GET'])
@login_required
@role_required('reception', 'admin', 'manager', 'doctor')
def booking_recurring_appointments():
    tenant_id = getattr(g, 'tenant_id', None)
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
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
        count = int(data.get('count', 1) or 1)
        count = max(count, 1)
        count = min(count, 52)
        interval_days = int(data.get('interval_days', 7) or 7)
        interval_days = max(interval_days, 1)
        created = []
        try:
            for i in range(count):
                ap = Appointment(
                    tenant_id=tenant_id,
                    patient_id=patient_id,
                    doctor_id=int(data.get('doctor_id'))
                    if data.get('doctor_id') not in (None, '')
                    else None,
                    department_id=int(data.get('department_id'))
                    if data.get('department_id') not in (None, '')
                    else None,
                    starts_at=starts_at + timedelta(days=i * interval_days),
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
    q = select(Appointment).order_by(Appointment.starts_at.desc()).limit(50)
    if tenant_id is not None:
        q = q.filter(Appointment.tenant_id == tenant_id)
    items = db.session.execute(q).scalars().all()
    return jsonify({'success': True, 'appointments': [a.to_dict() for a in items]})


from services import waitlist_service


def _waitlist_error(exc):
    return jsonify({'success': False, 'error': exc.message, **exc.extra}), exc.status


@booking_bp.route('/waitlist', methods=['GET', 'POST'])
@booking_bp.route('/appointments/waitlist', methods=['GET', 'POST'])
@login_required
@role_required('reception', 'admin', 'manager', 'doctor')
def booking_waitlist_management():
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


@booking_bp.route('/waitlist/<int:entry_id>/cancel', methods=['POST'])
@booking_bp.route('/appointments/waitlist/<int:entry_id>/cancel', methods=['POST'])
@login_required
@role_required('reception', 'admin', 'manager', 'doctor')
def booking_waitlist_cancel(entry_id):
    tenant_id = getattr(g, 'tenant_id', None)
    try:
        entry = waitlist_service.cancel_waitlist_entry(entry_id, tenant_id)
    except waitlist_service.WaitlistError as exc:
        return _waitlist_error(exc)
    return jsonify({'success': True, 'data': entry})


@booking_bp.route('/waitlist/<int:entry_id>/notify', methods=['POST'])
@booking_bp.route('/appointments/waitlist/<int:entry_id>/notify', methods=['POST'])
@login_required
@role_required('reception', 'admin', 'manager')
def booking_waitlist_notify(entry_id):
    tenant_id = getattr(g, 'tenant_id', None)
    try:
        entry, queued = waitlist_service.notify_waitlist_entry(
            entry_id, tenant_id, getattr(current_user, 'id', None)
        )
    except waitlist_service.WaitlistError as exc:
        return _waitlist_error(exc)
    return jsonify({'success': True, 'data': entry, 'sms_queued': queued})


@booking_bp.route('/waitlist/<int:entry_id>/convert', methods=['POST'])
@booking_bp.route('/appointments/waitlist/<int:entry_id>/convert', methods=['POST'])
@login_required
@role_required('reception', 'admin', 'manager', 'doctor')
def booking_waitlist_convert(entry_id):
    tenant_id = getattr(g, 'tenant_id', None)
    data = request.get_json(silent=True) or {}
    try:
        appointment, entry = waitlist_service.convert_waitlist_entry(
            entry_id, tenant_id, data.get('starts_at'), getattr(current_user, 'id', None)
        )
    except waitlist_service.WaitlistError as exc:
        return _waitlist_error(exc)
    return jsonify({'success': True, 'appointment': appointment, 'data': entry}), 201


@booking_bp.route('/appointment-reminders', methods=['GET', 'POST'])
@booking_bp.route('/appointments/reminders', methods=['GET', 'POST'])
@login_required
@role_required('reception', 'admin', 'manager')
def booking_appointment_reminders():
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


@booking_bp.route('/no-shows', methods=['GET'])
@booking_bp.route('/appointments/no-shows', methods=['GET'])
@login_required
@role_required('reception', 'admin', 'manager', 'doctor')
def booking_no_show_list():
    tenant_id = getattr(g, 'tenant_id', None)
    q = select(Appointment).filter(Appointment.status == 'NO_SHOW')
    if tenant_id is not None:
        q = q.filter(Appointment.tenant_id == tenant_id)
    items = db.session.execute(q.order_by(Appointment.starts_at.desc()).limit(100)).scalars().all()
    return jsonify(
        {'success': True, 'appointments': [a.to_dict() for a in items], 'count': len(items)}
    )
