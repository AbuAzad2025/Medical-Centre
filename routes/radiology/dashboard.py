"""dashboard routes - extracted from monolithic radiology.py"""

import logging

# Imports
from flask import (
    flash,
    redirect,
    url_for,
)
from flask_login import current_user, login_required

from routes.radiology import radiology_bp
from utils.decorators import role_required

# DASHBOARD ROUTES


@radiology_bp.route('/')
@login_required
def index():
    return redirect(url_for('radiology.dashboard'))


@radiology_bp.route('/dashboard')
@login_required
@role_required('radiology', 'manager')
def dashboard():
    """لوحة تحكم الأشعة الذكية"""

    try:
        # The discarded count/sum and "smart analytics" calls were removed;
        # none of their values reached the template. render_command_center()
        # is the only source of dashboard data.
        from app.shared.dashboard_service import render_command_center

        return render_command_center(current_user)

    except Exception:
        logging.exception('Error in radiology dashboard')
        flash('حدث خطأ في تحميل لوحة التحكم', 'error')
        return redirect(url_for('main.dashboard'))
