"""financial routes - extracted from monolithic accountant.py"""

import logging
from datetime import date, datetime, timedelta

# Imports
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import case, func, select
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.shared.enums import VisitArchiveStatus
from models import Account
from models.gl import GLJournal, GLJournalLine
from models.invoice import Invoice
from models.payment import Payment
from models.visit import Visit
from routes.accountant import accountant_bp
from services.gl_service import gl_service
from utils.decorators import role_required

# FINANCIAL ROUTES


@accountant_bp.route('/financial-report')
@login_required
@role_required('accountant', 'admin', 'manager')
def financial_report():
    """التقرير المالي"""

    try:
        # تحديد الفترة الزمنية
        start_date = request.args.get(
            'start_date', (date.today() - timedelta(days=30)).strftime('%Y-%m-%d')
        )
        end_date = request.args.get('end_date', date.today().strftime('%Y-%m-%d'))

        # تحويل التواريخ
        start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date, '%Y-%m-%d').date()

        # Aggregate in SQL; a half-open range keeps created_at sargable. The old
        # func.date() predicate wrapped the indexed timestamp and forced a scan.
        # Adding one day reproduces the inclusive end_date of the original query.
        start_dt = datetime.combine(start_date, datetime.min.time())
        end_dt = datetime.combine(end_date + timedelta(days=1), datetime.min.time())
        totals = db.session.execute(
            select(
                func.coalesce(func.sum(Payment.amount), 0).label('total_payments'),
                func.coalesce(
                    func.sum(case((Payment.method == 'CASH', Payment.amount), else_=0)),
                    0,
                ).label('cash_payments'),
                func.coalesce(
                    func.sum(case((Payment.method == 'CARD', Payment.amount), else_=0)),
                    0,
                ).label('card_payments'),
                func.coalesce(
                    func.sum(case((Payment.method == 'INSURANCE', Payment.amount), else_=0)),
                    0,
                ).label('insurance_payments'),
                func.count().label('payments_count'),
            ).filter(
                Payment.tenant_id == current_user.tenant_id,
                Payment.created_at >= start_dt,
                Payment.created_at < end_dt,
            )
        ).one()

        report_data = {
            'start_date': start_date,
            'end_date': end_date,
            'total_payments': float(totals.total_payments),
            'cash_payments': float(totals.cash_payments),
            'card_payments': float(totals.card_payments),
            'insurance_payments': float(totals.insurance_payments),
            'payments_count': totals.payments_count,
        }

        return render_template('accountant/financial_report.html', report=report_data)
    except Exception:
        logging.exception('Error generating financial report')
        flash('حدث خطأ في إنشاء التقرير المالي', 'error')
        return redirect(url_for('accountant.dashboard'))


@accountant_bp.route('/daily-summary')
@login_required
@role_required('accountant', 'admin', 'manager')
def daily_summary():
    """الملخص اليومي"""

    try:
        today = date.today()
        day_start = datetime.combine(today, datetime.min.time())
        next_day = day_start + timedelta(days=1)

        # Three COUNT/SUM aggregates replace three unbounded .all() fetches.
        payment_totals = db.session.execute(
            select(
                func.coalesce(func.sum(Payment.amount), 0).label('payments_total'),
                func.count().label('payments_count'),
            ).filter(
                Payment.tenant_id == current_user.tenant_id,
                Payment.created_at >= day_start,
                Payment.created_at < next_day,
            )
        ).one()
        completed_visits = db.session.execute(
            select(func.count())
            .select_from(Visit)
            .filter(
                Visit.tenant_id == current_user.tenant_id,
                Visit.archive_status == VisitArchiveStatus.ARCHIVED,
                Visit.completed_at >= day_start,
                Visit.completed_at < next_day,
            )
        ).scalar()
        new_invoices = db.session.execute(
            select(func.count())
            .select_from(Invoice)
            .filter(
                Invoice.tenant_id == current_user.tenant_id,
                Invoice.created_at >= day_start,
                Invoice.created_at < next_day,
            )
        ).scalar()

        summary = {
            'date': today,
            'payments_count': payment_totals.payments_count,
            'payments_total': payment_totals.payments_total,
            'completed_visits': completed_visits,
            'new_invoices': new_invoices,
        }

        return render_template('accountant/daily_summary.html', summary=summary)
    except Exception:
        logging.exception('Error generating daily summary')
        flash('حدث خطأ في إنشاء الملخص اليومي', 'error')
        return redirect(url_for('accountant.dashboard'))


# ==================== الميزات الذكية للمحاسبة ====================


@accountant_bp.route('/reports')
@login_required
@role_required('accountant', 'admin', 'manager')
def reports():
    """التقارير المالية"""

    return redirect(url_for('payment.payment_reports'))


# ==================== دليل الحسابات و الدفتر اليومي ====================


@accountant_bp.route('/accounts')
@login_required
@role_required('accountant', 'admin', 'manager')
def accounts():
    """دليل الحسابات"""
    gl_service.ensure_coa(current_user.tenant_id)
    tenant_id = current_user.tenant_id
    stmt = select(Account).where(Account.tenant_id == tenant_id).order_by(Account.code)
    accounts = db.session.execute(stmt).scalars().all()
    line_stmt = (
        select(
            GLJournalLine.account_id,
            func.sum(GLJournalLine.debit_amount).label('total_debit'),
            func.sum(GLJournalLine.credit_amount).label('total_credit'),
        )
        .where(GLJournalLine.tenant_id == tenant_id)
        .group_by(GLJournalLine.account_id)
    )
    lines = db.session.execute(line_stmt).all()
    balances = {row.account_id: (row.total_debit or 0, row.total_credit or 0) for row in lines}
    rows = []
    for a in accounts:
        td, tc = balances.get(a.id, (0, 0))
        balance = td - tc if a.normal_balance == 'DEBIT' else tc - td
        rows.append(
            {
                'id': a.id,
                'code': a.code,
                'name': a.name,
                'name_ar': a.name_ar,
                'type': a.account_type,
                'normal_balance': a.normal_balance,
                'total_debit': float(td),
                'total_credit': float(tc),
                'balance': float(balance),
            }
        )
    return render_template('accountant/accounts.html', accounts=rows)


@accountant_bp.route('/journals')
@login_required
@role_required('accountant', 'admin', 'manager')
def journals():
    """الدفتر اليومي"""
    tenant_id = current_user.tenant_id
    page = request.args.get('page', 1, type=int)
    per_page = 30
    journals = (
        db.session.execute(
            select(GLJournal)
            .where(GLJournal.tenant_id == tenant_id)
            .order_by(GLJournal.created_at.desc())
            .limit(per_page)
            .offset((page - 1) * per_page)
        )
        .scalars()
        .all()
    )
    total = db.session.execute(
        select(func.count()).where(GLJournal.tenant_id == tenant_id)
    ).scalar()
    total_pages = (total + per_page - 1) // per_page if total else 1
    return render_template(
        'accountant/journals.html',
        journals=journals,
        page=page,
        total_pages=total_pages,
        total=total,
    )


# ==================== الميزانية المرجعية و الدفتر التفصيلي ====================


@accountant_bp.route('/trial-balance')
@login_required
@role_required('accountant', 'admin', 'manager')
def trial_balance():
    """الميزانية المرجعية"""
    gl_service.ensure_coa(current_user.tenant_id)
    tenant_id = current_user.tenant_id
    start_date = request.args.get(
        'from_date', type=lambda v: datetime.strptime(v, '%Y-%m-%d').date()
    )
    end_date = request.args.get('to_date', type=lambda v: datetime.strptime(v, '%Y-%m-%d').date())
    if not start_date or not end_date:
        today = date.today()
        start_date = today.replace(month=1, day=1)
        end_date = today
    start_dt = datetime.combine(start_date, datetime.min.time())
    end_dt = datetime.combine(end_date, datetime.max.time())

    stmt = (
        select(Account)
        .where(Account.tenant_id == tenant_id, Account.is_active == True)  # noqa: E712
        .order_by(Account.code)
    )
    accounts = db.session.execute(stmt).scalars().all()
    line_stmt = (
        select(
            GLJournalLine.account_id,
            func.sum(GLJournalLine.debit_amount).label('total_debit'),
            func.sum(GLJournalLine.credit_amount).label('total_credit'),
        )
        .join(GLJournal)
        .where(
            GLJournal.tenant_id == tenant_id,
            GLJournalLine.tenant_id == tenant_id,
            GLJournal.journal_date >= start_dt,
            GLJournal.journal_date <= end_dt,
            GLJournal.status == 'POSTED',
        )
        .group_by(GLJournalLine.account_id)
    )
    lines = db.session.execute(line_stmt).all()
    balances = {row.account_id: (row.total_debit or 0, row.total_credit or 0) for row in lines}
    rows = []
    for a in accounts:
        td, tc = balances.get(a.id, (0, 0))
        balance = td - tc if a.normal_balance == 'DEBIT' else tc - td
        rows.append(
            {
                'code': a.code,
                'name': a.name,
                'name_ar': a.name_ar,
                'type': a.account_type,
                'normal_balance': a.normal_balance,
                'total_debit': float(td),
                'total_credit': float(tc),
                'balance': float(balance),
            }
        )
    total_debit = sum(r['total_debit'] for r in rows)
    total_credit = sum(r['total_credit'] for r in rows)
    equal = abs(total_debit - total_credit) < 0.01
    return render_template(
        'accountant/trial_balance.html',
        accounts=rows,
        start_date=start_date,
        end_date=end_date,
        total_debit=total_debit,
        total_credit=total_credit,
        equal=equal,
    )


@accountant_bp.route('/accounts/<int:account_id>')
@login_required
@role_required('accountant', 'admin', 'manager')
def account_ledger(account_id: int):
    """الدفتر التفصيلي للحساب"""
    tenant_id = current_user.tenant_id
    start_date = request.args.get(
        'from_date', type=lambda v: datetime.strptime(v, '%Y-%m-%d').date()
    )
    end_date = request.args.get('to_date', type=lambda v: datetime.strptime(v, '%Y-%m-%d').date())
    if not start_date or not end_date:
        today = date.today()
        start_date = today.replace(month=1, day=1)
        end_date = today
    start_dt = datetime.combine(start_date, datetime.min.time())
    end_dt = datetime.combine(end_date, datetime.max.time())

    account = db.session.get(Account, account_id)
    if account is None or account.tenant_id != tenant_id:
        abort(404)

    lines_stmt = (
        select(GLJournalLine)
        .join(GLJournal)
        .where(
            GLJournalLine.account_id == account_id,
            GLJournal.tenant_id == tenant_id,
            GLJournal.journal_date >= start_dt,
            GLJournal.journal_date <= end_dt,
            GLJournal.status == 'POSTED',
        )
        .options(joinedload(GLJournalLine.journal))
        .order_by(GLJournal.journal_date, GLJournal.created_at, GLJournalLine.id)
    )
    all_lines = db.session.execute(lines_stmt).unique().scalars().all()
    running = 0
    rows = []
    for line in all_lines:
        debit = float(line.debit_amount or 0)
        credit = float(line.credit_amount or 0)
        if account.normal_balance == 'DEBIT':
            running += debit - credit
        else:
            running += credit - debit
        journal = line.journal
        rows.append(
            {
                'date': journal.journal_date,
                'journal_number': journal.journal_number or str(journal.id),
                'description': line.line_description or journal.description or '',
                'debit': debit,
                'credit': credit,
                'running_balance': running,
            }
        )
    return render_template(
        'accountant/account_ledger.html',
        account=account,
        lines=rows,
        start_date=start_date,
        end_date=end_date,
        running_balance=running,
    )


@accountant_bp.route('/periods/close', methods=['POST'])
@login_required
@role_required('accountant', 'admin', 'manager')
def close_period():
    """إغلاق فترة مالية"""
    period_id = request.form.get('period_id', type=int)
    if not period_id:
        flash('رقم الفترة مطلوب', 'error')
        return redirect(url_for('accountant.dashboard'))
    try:
        result = gl_service.close_period(
            current_user.tenant_id, period_id, closed_by=current_user.id
        )
        flash(f'تم إغلاق الفترة بنجاح: {result["closed_at"]}', 'success')
    except ValueError as e:
        flash(str(e), 'error')
    return redirect(url_for('accountant.journals'))


@accountant_bp.route('/refunds')
@login_required
@role_required('accountant', 'admin', 'manager')
def refund_requests():
    """قائمة طلبات الاسترداد"""
    from models.refund_request import RefundRequest

    status = request.args.get('status', '')
    q = select(RefundRequest).filter_by(tenant_id=current_user.tenant_id)
    if status:
        q = q.filter(RefundRequest.status == status)
    refunds = (
        db.session.execute(q.order_by(RefundRequest.requested_at.desc()).limit(100)).scalars().all()
    )
    return render_template('accountant/refund_requests.html', refunds=refunds, status=status)


@accountant_bp.route('/refunds/<int:refund_id>/approve', methods=['POST'])
@login_required
@role_required('admin', 'manager')
def refund_approve(refund_id):
    from services.refund_service import RefundService

    ok, payload = RefundService.approve_refund(refund_id, approved_by=current_user.id)
    if ok:
        from utils.db_safety import safe_commit

        safe_commit(db.session, error_message='failed to persist refund action', reraise=True)
        flash('تمت الموافقة على الاسترداد', 'success')
    else:
        flash(payload if isinstance(payload, str) else payload.get('error', 'فشل العملية'), 'error')
    return redirect(url_for('accountant.refund_requests'))


@accountant_bp.route('/refunds/<int:refund_id>/reject', methods=['POST'])
@login_required
@role_required('admin', 'manager')
def refund_reject(refund_id):
    from services.refund_service import RefundService

    reason = request.form.get('reason', '')
    ok, payload = RefundService.reject_refund(refund_id, rejected_by=current_user.id, reason=reason)
    if ok:
        from utils.db_safety import safe_commit

        safe_commit(db.session, error_message='failed to persist refund action', reraise=True)
        flash('تم رفض الاسترداد', 'success')
    else:
        flash(payload if isinstance(payload, str) else payload.get('error', 'فشل العملية'), 'error')
    return redirect(url_for('accountant.refund_requests'))


@accountant_bp.route('/refunds/<int:refund_id>/execute', methods=['POST'])
@login_required
@role_required('accountant', 'admin', 'manager')
def refund_execute(refund_id):
    from services.refund_service import RefundService

    ok, payload = RefundService.execute_refund(refund_id, executed_by=current_user.id)
    if ok:
        from utils.db_safety import safe_commit

        safe_commit(db.session, error_message='failed to persist refund action', reraise=True)
        flash('تم تنفيذ الاسترداد وعكس القيد', 'success')
    else:
        flash(payload if isinstance(payload, str) else payload.get('error', 'فشل العملية'), 'error')
    return redirect(url_for('accountant.refund_requests'))


@accountant_bp.route('/patient-accounts')
@login_required
@role_required('accountant', 'admin', 'manager')
def patient_accounts():
    """سجل حسابات المرضى / الأرصدة"""
    from models.patient_account import PatientAccount

    accounts = (
        db.session.execute(
            select(PatientAccount).filter_by(tenant_id=current_user.tenant_id).limit(100)
        )
        .scalars()
        .all()
    )
    return render_template('accountant/patient_accounts.html', accounts=accounts)
