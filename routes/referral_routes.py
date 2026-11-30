"""
Referral Management Routes
"""

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from app.extensions import db
from models.referral import Referral
from models.visit import Visit
from utils.db_safety import safe_commit
from utils.decorators import handle_route_errors, role_required

referral_bp = Blueprint('referral', __name__)


@referral_bp.route('/list', methods=['GET', 'POST'])
@login_required
@role_required('doctor', 'nurse', 'admin', 'manager', 'receptionist')
@handle_route_errors
def list_referrals():
    if request.method == 'POST':
        if current_user.role not in ('doctor', 'admin', 'manager'):
            flash('ليس لديك صلاحية لإنشاء إحالة', 'error')
            return redirect(url_for('doctor.patient_queue'))
        enabled = getattr(g, 'enabled_modules', set()) or set()
        if enabled and 'doctor' not in enabled:
            flash('وحدة الطبيب غير مفعّلة في باقتك', 'warning')
            return redirect(url_for('doctor.patient_queue'))

        visit_id = request.form.get('visit_id', type=int)
        visit = db.session.get(Visit, visit_id) if visit_id else None
        if not visit or visit.tenant_id != g.tenant_id:
            flash('الزيارة غير موجودة', 'error')
            return redirect(url_for('doctor.patient_queue'))
        if current_user.role == 'doctor' and visit.doctor_id != current_user.id:
            flash('ليست زيارتك — لا يمكنك إحالتها', 'error')
            return redirect(url_for('doctor.patient_queue'))

        reason = (request.form.get('reason_for_referral') or '').strip()
        if not reason:
            flash('سبب الإحالة مطلوب', 'warning')
            return redirect(url_for('doctor.patient_details', visit_id=visit.id))

        referral = Referral(
            tenant_id=g.tenant_id,
            patient_id=visit.patient_id,
            visit_id=visit.id,
            referral_type='OUTGOING',
            referring_doctor_id=current_user.id,
            receiving_facility=(request.form.get('receiving_facility') or '').strip() or None,
            receiving_specialty=(request.form.get('receiving_specialty') or '').strip() or None,
            reason_for_referral=reason,
            urgency=(request.form.get('urgency') or 'ROUTINE'),
            status='PENDING',
        )
        db.session.add(referral)
        if not safe_commit(db.session, error_message='Failed to create referral'):
            flash('تعذر إنشاء الإحالة', 'error')
        else:
            flash('تم إنشاء الإحالة الخارجية بنجاح', 'success')
        return redirect(url_for('doctor.patient_details', visit_id=visit.id))

    status = request.args.get('status', 'PENDING')
    items = (
        db.session.execute(
            select(Referral)
            .filter_by(status=status)
            .order_by(Referral.created_at.desc())
            .limit(200)
        )
        .scalars()
        .all()
    )
    return render_template('referral/list.html', referrals=items, status=status)


@referral_bp.route('/detail/<int:referral_id>')
@login_required
@role_required('doctor', 'nurse', 'admin', 'manager')
@handle_route_errors
def detail(referral_id):
    ref = db.get_or_404(Referral, referral_id)
    return render_template('referral/detail.html', referral=ref)
