"""payments routes - extracted from monolithic accountant.py"""

import logging
from datetime import UTC

# Imports
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.orm import joinedload
from werkzeug.exceptions import HTTPException

from app.extensions import db
from app.shared.enums import InvoiceStatus
from app.shared.print_context import generate_qr_data_uri
from models.invoice import Invoice
from models.payment import Payment
from routes.accountant import accountant_bp
from utils.decorators import role_required

# PAYMENTS ROUTES


@accountant_bp.route('/open-invoices')
@login_required
@role_required('accountant', 'admin', 'manager')
def open_invoices():
    """الفواتير المفتوحة"""

    try:
        # جلب الفواتير المفتوحة — same bounded paging as the finance screens.
        per_page = request.args.get('per_page', type=int) or 50
        per_page = max(10, min(per_page, 200))
        page = request.args.get('page', type=int) or 1
        page = max(1, page)
        invoices = (
            db.session.execute(
                select(Invoice)
                .filter(
                    Invoice.tenant_id == current_user.tenant_id,
                    Invoice.status.in_([InvoiceStatus.DRAFT, InvoiceStatus.ISSUED]),
                )
                .order_by(Invoice.created_at.desc())
                .limit(per_page)
                .offset((page - 1) * per_page)
            )
            .scalars()
            .all()
        )

        return render_template('accountant/open_invoices.html', invoices=invoices)
    except Exception:
        logging.exception('Error loading open invoices')
        flash('حدث خطأ في تحميل الفواتير المفتوحة', 'error')
        return redirect(url_for('accountant.dashboard'))


@accountant_bp.route('/payments')
@login_required
@role_required('accountant', 'admin', 'manager')
def payments():
    """سجل المدفوعات"""

    try:
        # جلب المدفوعات — bounded paging plus the patient label used per row.
        per_page = request.args.get('per_page', type=int) or 50
        per_page = max(10, min(per_page, 200))
        page = request.args.get('page', type=int) or 1
        page = max(1, page)
        payments = (
            db.session.execute(
                select(Payment)
                .options(joinedload(Payment.patient))
                .filter(Payment.tenant_id == current_user.tenant_id)
                .order_by(Payment.created_at.desc())
                .limit(per_page)
                .offset((page - 1) * per_page)
            )
            .scalars()
            .all()
        )

        return render_template('accountant/payments.html', payments=payments)
    except Exception:
        logging.exception('Error loading payments')
        flash('حدث خطأ في تحميل سجل المدفوعات', 'error')
        return redirect(url_for('accountant.dashboard'))


@accountant_bp.route('/payment-documentation/<int:payment_id>')
@login_required
@role_required('accountant', 'admin', 'manager')
def payment_documentation(payment_id):
    """توثيق الدفع"""

    try:
        payment = db.session.get(Payment, payment_id)
        if not payment:
            abort(404)
        return render_template('accountant/payment_documentation.html', payment=payment)
    except HTTPException:
        raise
    except Exception:
        logging.exception('Error loading payment documentation')
        flash('حدث خطأ في تحميل توثيق الدفع', 'error')
        return redirect(url_for('accountant.payments'))


@accountant_bp.route('/receipt/<int:payment_id>')
@login_required
@role_required('accountant', 'admin', 'manager')
def receipt(payment_id):
    """طباعة وصل القبض"""

    try:
        payment = db.session.get(Payment, payment_id)
        if not payment:
            abort(404)
        from datetime import datetime

        visit = payment.visit
        if not visit:
            flash('لا توجد زيارة مرتبطة بهذا الدفع', 'error')
            return redirect(url_for('accountant.payments'))
        survey_url = None
        try:
            from models.patient_satisfaction import PatientSatisfactionSurvey

            survey = (
                db.session.execute(select(PatientSatisfactionSurvey).filter_by(visit_id=visit.id))
                .scalars()
                .first()
            )
            if survey:
                survey_url = url_for('reception.survey', token=survey.token, _external=True)
        except Exception:
            survey_url = None
        qr_data_uri = generate_qr_data_uri(
            f'RCPT|{visit.id}|{visit.patient_id}|{visit.total_amount}'
        )
        from models.payment import Payment as PaymentModel

        last_payment = (
            db.session.execute(
                select(PaymentModel)
                .filter_by(visit_id=visit.id)
                .order_by(PaymentModel.created_at.desc())
            )
            .scalars()
            .first()
        )
        return render_template(
            'print/receipt.html',
            visit=visit,
            qr_data_uri=qr_data_uri,
            queue_ticket=None,
            printed_at=datetime.now(UTC),
            service_cost=None,
            doctor_fee=None,
            follow_up_discount=None,
            last_payment=last_payment,
            survey_url=survey_url,
        )
    except HTTPException:
        raise
    except Exception:
        logging.exception('Error generating receipt')
        flash('حدث خطأ في إنشاء وصل القبض', 'error')
        return redirect(url_for('accountant.payments'))
