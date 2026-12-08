"""
Telemedicine Routes
"""

import logging

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from models import TelemedicineAppointment
from utils.decorators import role_required

telemedicine_bp = Blueprint('telemedicine', __name__)


VIEW_ROLES = ('super_admin', 'admin', 'manager', 'reception', 'doctor')


@telemedicine_bp.route('/')
@login_required
@role_required('admin', 'manager', 'super_admin', 'doctor', 'reception')
def index():
    try:
        status = request.args.get('status', '')
        query = TelemedicineAppointment.query
        if current_user.role == 'doctor':
            query = query.filter_by(doctor_id=current_user.id)
        elif current_user.role not in VIEW_ROLES:
            flash('ليس لديك صلاحية لعرض المواعيد عن بعد', 'error')
            return redirect(url_for('main.dashboard'))
        if status:
            query = query.filter_by(status=status)
        appointments = query.order_by(TelemedicineAppointment.scheduled_start.desc()).all()
        return render_template('telemedicine/index.html', appointments=appointments)
    except Exception:
        logging.exception('Telemedicine index error')
        flash('حدث خطأ أثناء تحميل المواعيد', 'error')
        return redirect(url_for('main.dashboard'))


@telemedicine_bp.route('/new', methods=['GET', 'POST'])
@login_required
@role_required('doctor', 'reception', 'manager', 'super_admin')
def new_appointment():
    """Legacy alias — scheduling is centralised in the reception desk."""
    flash('تُدار المواعيد من جدول الاستقبال الموحد', 'info')
    return redirect(url_for('reception.create_appointment'))


@telemedicine_bp.route('/<int:tm_id>')
@login_required
@role_required('admin', 'manager', 'super_admin', 'doctor', 'reception')
def view_appointment(tm_id):
    try:
        tm = db.get_or_404(TelemedicineAppointment, tm_id)
        if current_user.role == 'doctor' and tm.doctor_id != current_user.id:
            flash('ليس لديك صلاحية لعرض هذا الموعد', 'error')
            return redirect(url_for('telemedicine.index'))
        if current_user.role not in VIEW_ROLES:
            flash('ليس لديك صلاحية لعرض الموعد', 'error')
            return redirect(url_for('main.dashboard'))
        return render_template('telemedicine/view.html', tm=tm)
    except Exception:
        logging.exception('Telemedicine view error')
        flash('حدث خطأ أثناء عرض الموعد', 'error')
        return redirect(url_for('telemedicine.index'))
