"""dashboard routes - extracted from monolithic lab.py"""

import logging

# Imports
from flask import (
    flash,
    redirect,
    url_for,
)
from flask_login import current_user, login_required

from app.core.saas.decorators import require_entitlement
from routes.lab import lab_bp
from utils.decorators import role_required

# DASHBOARD ROUTES


@lab_bp.route('/')
@login_required
def index():
    return redirect(url_for('lab.dashboard'))


@lab_bp.route('/dashboard')
@login_required
@require_entitlement('lab_order')
@role_required('lab', 'admin', 'manager')
def dashboard():
    """لوحة تحكم المختبر الذكية"""

    try:
        # Every aggregate and "smart analytics" call that used to live here had
        # its result discarded immediately before render_command_center(). They
        # were ~20 blocking queries per request with no template contract.
        from app.shared.dashboard_service import render_command_center

        return render_command_center(current_user)

    except Exception:
        logging.exception('Error in lab dashboard')
        flash('حدث خطأ في تحميل لوحة التحكم', 'error')
        return redirect(url_for('main.dashboard'))
