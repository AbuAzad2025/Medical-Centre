"""dashboard routes - extracted from monolithic medication_routes.py"""

import logging

# Imports
from flask import flash, redirect, url_for
from flask_login import current_user, login_required

from routes.medication_routes import medication_bp
from utils.decorators import role_required

# DASHBOARD ROUTES


@medication_bp.route('/')
@login_required
def index():
    return redirect(url_for('medication.dashboard'))


@medication_bp.route('/dashboard')
@login_required
@role_required('doctor', 'nurse', 'pharmacist', 'admin', 'manager')
def dashboard():
    """لوحة تحكم الأدوية"""
    try:
        # The discarded stock/sale/prescription aggregates were removed; their
        # scalar results were never passed to render_command_center().
        from app.shared.dashboard_service import render_command_center

        return render_command_center(current_user)
    except Exception as e:
        logging.error(f'Error in medication dashboard: {e!s}', exc_info=True)
        flash('حدث خطأ في تحميل لوحة التحكم', 'error')
        return redirect(url_for('auth.login'))
