"""worklist routes - extracted from monolithic lab.py"""

import logging
from datetime import UTC, datetime

# Imports
from flask import (
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import select

from app.extensions import db
from app.shared.enums import LabResultStatus, OrderState
from models.audit_trail import AuditTrail
from models.lab_request import LabRequest, LabResult
from routes.lab import _log_lab_workflow, lab_bp
from services.lab_service import lab_service
from utils.db_safety import safe_commit, safe_rollback
from utils.decorators import role_required

# WORKLIST ROUTES


@lab_bp.route('/requests')
@login_required
@role_required('lab', 'manager')
def requests():
    """طلبات المختبر"""

    return redirect(url_for('lab.worklist'))


@lab_bp.route('/results')
@login_required
@role_required('lab', 'manager')
def results():
    """نتائج المختبر"""

    return redirect(url_for('lab.worklist', status='DONE_TODAY'))


@lab_bp.route('/tests')
@login_required
@role_required('lab', 'admin', 'manager')
def tests():
    """الفحوصات"""

    return redirect(url_for('lab.requests'))


@lab_bp.route('/worklist')
@login_required
@role_required('lab', 'technician', 'admin', 'manager')
def worklist():
    try:
        status = (request.args.get('status') or 'REQUESTED').strip().upper()
        reqs = lab_service.get_worklist(status=status)
        counts = lab_service.get_request_counts()
        return render_template('lab/process.html', requests=reqs, status=status, counts=counts)
    except Exception:
        logging.exception('Error loading lab worklist')
        flash('حدث خطأ في تحميل قائمة العمل', 'error')
        return redirect(url_for('lab.dashboard'))


def _process_lab_results_form(lab_request, form):
    """معالجة نتائج المختبر من بيانات النموذج"""
    from services.lab_service import lab_service

    result_ids = form.getlist('result_id[]')
    test_codes = form.getlist('test_code[]')
    test_names = form.getlist('test_name[]')
    values = form.getlist('value[]')
    units = form.getlist('unit[]')
    ranges = form.getlist('reference_range[]')
    critical_flags = form.getlist('is_critical[]')
    statuses = form.getlist('status[]')
    notes_list = form.getlist('notes[]')

    any_change = False
    max_len = max(
        len(result_ids),
        len(test_codes),
        len(test_names),
        len(values),
        len(units),
        len(ranges),
        len(critical_flags),
        len(statuses),
        len(notes_list),
        0,
    )
    for i in range(max_len):
        rid_raw = result_ids[i] if i < len(result_ids) else ''
        test_code = (test_codes[i] if i < len(test_codes) else '').strip()
        test_name = (test_names[i] if i < len(test_names) else '').strip()
        value = (values[i] if i < len(values) else '').strip()
        unit = (units[i] if i < len(units) else '').strip() or None
        reference_range = (ranges[i] if i < len(ranges) else '').strip() or None
        is_critical = str((critical_flags[i] if i < len(critical_flags) else '').strip()) in {
            '1',
            'true',
            'True',
            'yes',
            'on',
        }
        status_val = (statuses[i] if i < len(statuses) else '').strip().upper() or 'PENDING'
        notes = (notes_list[i] if i < len(notes_list) else '').strip() or None

        if not (test_code or test_name or value or unit or reference_range or notes):
            continue

        if not unit or not reference_range:
            catalog_entry = lab_service.lookup_catalog_by_code(
                test_code, getattr(current_user, 'tenant_id', None)
            )
            if catalog_entry:
                if not unit:
                    unit = catalog_entry.unit or None
                if not reference_range:
                    reference_range = catalog_entry.default_reference_range or None

        if rid_raw and str(rid_raw).isdigit():
            res = (
                db.session.execute(
                    select(LabResult).filter(
                        LabResult.id == int(rid_raw), LabResult.tenant_id == g.tenant_id
                    )
                )
                .scalars()
                .first()
            )
            if not res or res.request_id != lab_request.id:
                continue
            res.performed_by = current_user.id
            if test_code:
                res.test_code = test_code
            if test_name:
                res.test_name = test_name
            res.value = value or None
            res.unit = unit
            res.reference_range = reference_range
            if status_val in {'PENDING', 'READY', 'VALIDATED'}:
                res.status = status_val
            res.notes = notes
            res.is_critical = is_critical
            any_change = True
        else:
            if not (test_code and test_name):
                continue
            res = LabResult(
                request_id=lab_request.id,
                patient_id=lab_request.patient_id,
                performed_by=current_user.id,
                test_code=test_code,
                test_name=test_name,
                value=value or None,
                unit=unit,
                reference_range=reference_range,
                status=status_val if status_val in {'PENDING', 'READY', 'VALIDATED'} else 'PENDING',
                notes=notes,
                is_critical=is_critical,
            )
            db.session.add(res)
            any_change = True
    return any_change


def _notify_lab_results_ready(lab_request):
    """إرسال إشعار للطبيب باستكمال نتائج المختبر"""
    try:
        from services.notification_service import NotificationService

        doctor_id = lab_request.requester.id if lab_request.requester else None
        has_critical = False
        try:
            for res in lab_request.results:
                if res.is_critical and (res.value or '').strip():
                    has_critical = True
                    break
        except Exception:
            has_critical = False
        if doctor_id:
            NotificationService.send_notification(
                recipient_id=doctor_id,
                title='نتيجة فحص مختبر جاهزة',
                message=f'تم اعتماد نتيجة فحص المختبر لطلب #{lab_request.id}'
                + (' (نتائج حرجة)' if has_critical else ''),
                notification_type='error' if has_critical else 'info',
                is_urgent=bool(has_critical),
            )
        if has_critical:
            NotificationService.send_notification(
                recipient_role='reception',
                title='نتائج مختبر حرجة',
                message=f'يوجد نتائج مختبر حرجة لطلب #{lab_request.id} للمريض #{lab_request.patient_id}',
                notification_type='error',
                is_urgent=True,
            )
    except Exception as e:
        logging.warning(f'Error in {__name__}: {e}')


@lab_bp.route('/worklist/request/<int:request_id>', methods=['GET', 'POST'])
@login_required
@role_required('lab', 'technician', 'admin', 'manager', 'super_admin')
def worklist_request(request_id):
    try:
        lab_request = (
            db.session.execute(
                select(LabRequest).filter(
                    LabRequest.id == request_id, LabRequest.tenant_id == g.tenant_id
                )
            )
            .scalars()
            .first()
        )
        if not lab_request:
            flash('الطلب غير موجود', 'error')
            return redirect(url_for('lab.worklist'))

        if request.method == 'POST':
            action = (request.form.get('action') or 'save').strip().lower()
            finalized = False
            if action in {'collect', 'receive', 'analyze', 'review', 'approve', 'start'}:
                status_map = {
                    'collect': 'COLLECTED',
                    'receive': 'RECEIVED',
                    'analyze': 'ANALYZING',
                    'review': 'REVIEWED',
                    'approve': 'APPROVED',
                    'start': 'IN_PROGRESS',
                }
                new_status = status_map.get(action)
                # Enforce the lab state machine: no skipping steps and no
                # reactivating terminal (DONE/CANCELLED) requests.
                from services.lab_service import LabService

                if new_status and not LabService.can_transition_lab(lab_request.status, new_status):
                    flash('انتقال حالة غير صالح لطلب التحليل', 'warning')
                elif new_status and lab_request.status != new_status:
                    lab_request.status = new_status
                    lab_request.updated_at = datetime.now(UTC)
                    if action == 'collect':
                        lab_request.collection_time = datetime.now(UTC)
                    elif action == 'receive':
                        lab_request.received_time = datetime.now(UTC)
                    _log_lab_workflow(lab_request.id, new_status, action)
            any_change = _process_lab_results_form(lab_request, request.form)

            if action == 'finalize':
                results = list(lab_request.results)
                # Finalizing is the point at which the report stops being
                # pending and the doctor is told to look at it, so it has to be
                # refused unless the panel is genuinely complete. Previously the
                # loop below validated only the results that already carried a
                # value and then marked the request DONE regardless, so an
                # untouched panel and a part-filled one both reported as
                # finished - a doctor opened a DONE report to find nothing.
                missing = [res for res in results if not (res.value or '').strip()]
                if not results:
                    flash(
                        'لا يمكن إنهاء طلب المختبر: لا توجد نتائج مسجلة على اللوحة',
                        'error',
                    )
                    return redirect(url_for('lab.worklist_request', request_id=lab_request.id))
                if missing:
                    flash(
                        f'لا يمكن إنهاء طلب المختبر: {len(missing)} نتيجة غير مكتملة '
                        'ولا يمكن إعلان التقرير جاهزاً قبل إدخالها جميعاً',
                        'error',
                    )
                    return redirect(url_for('lab.worklist_request', request_id=lab_request.id))

                from services.lab_service import LabService

                if not LabService.can_transition_lab(lab_request.status, 'DONE'):
                    flash('لا يمكن إنهاء هذا الطلب من حالته الحالية', 'warning')
                    return redirect(url_for('lab.worklist_request', request_id=lab_request.id))
                # Dual verification: a critical result must be approved by
                # someone other than the person who entered it.
                self_entered_critical = [
                    res
                    for res in results
                    if res.is_critical and res.performed_by == current_user.id
                ]
                if self_entered_critical:
                    flash(
                        'النتائج الحرجة تتطلب اعتماد مستخدم آخر غير الذي أدخلها',
                        'error',
                    )
                    return redirect(url_for('lab.worklist_request', request_id=lab_request.id))
                for res in results:
                    res.status = LabResultStatus.VALIDATED
                lab_request.status = OrderState.DONE
                lab_request.completed_at = datetime.now(UTC)
                lab_request.updated_at = datetime.now(UTC)
                _log_lab_workflow(lab_request.id, 'DONE', 'finalize')
                any_change = True
                finalized = True

            if any_change:
                try:
                    db.session.add(
                        AuditTrail(
                            entity_type='lab_test',  # chk_entity_type forbids 'lab_request'
                            entity_id=lab_request.id,
                            action='update',
                            user_id=current_user.id,
                            user_ip=request.remote_addr,
                            user_agent=request.headers.get('User-Agent'),
                            description='تحديث نتائج المختبر',
                        )
                    )
                except Exception:
                    logging.warning(f'Error in {__name__}: no audit trail')
            safe_commit(db.session, error_message='database commit failed', reraise=True)
            if finalized:
                # After the commit: a critical-result alert must never be sent
                # for a report whose write then rolled back.
                _notify_lab_results_ready(lab_request)
            flash('تم حفظ نتائج المختبر', 'success')
            return redirect(url_for('lab.worklist_request', request_id=lab_request.id))

        return render_template('lab/process.html', lab_request=lab_request)
    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('Error in lab worklist request')
        flash('حدث خطأ في إدارة الطلب', 'error')
        return redirect(url_for('lab.worklist'))


@lab_bp.route('/worklist/claim/<int:request_id>', methods=['POST'])
@login_required
@role_required('lab', 'technician', 'admin', 'manager', 'super_admin')
def worklist_claim(request_id):
    try:
        req = (
            db.session.execute(
                select(LabRequest).filter(
                    LabRequest.id == request_id, LabRequest.tenant_id == g.tenant_id
                )
            )
            .scalars()
            .first()
        )
        if not req or req.status not in ('REQUESTED',):
            return jsonify({'success': False, 'message': 'الطلب غير صالح'}), 400
        req.status = OrderState.RECEIVED
        req.updated_at = datetime.now(UTC)
        _log_lab_workflow(req.id, 'RECEIVED', 'claim')
        safe_commit(db.session, error_message='database commit failed', reraise=True)
        return jsonify({'success': True, 'message': 'تم استلام الطلب'}), 200
    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('Error claiming lab request')
        return jsonify({'success': False, 'message': 'حدث خطأ'}), 500


@lab_bp.route('/worklist/complete/<int:request_id>', methods=['POST'])
@login_required
@role_required('lab', 'technician', 'admin', 'manager', 'super_admin')
def worklist_complete(request_id):
    try:
        req = (
            db.session.execute(
                select(LabRequest).filter(
                    LabRequest.id == request_id, LabRequest.tenant_id == g.tenant_id
                )
            )
            .scalars()
            .first()
        )
        if not req:
            return jsonify({'success': False, 'message': 'الطلب غير موجود'}), 404
        # إنشاء نتيجة مبسطة إذا لم تُرفق
        result_payload = request.get_json(silent=True) or {}
        if result_payload:
            res = LabResult(
                request_id=req.id,
                patient_id=req.patient_id,
                performed_by=current_user.id,
                test_code=result_payload.get('test_code') or 'GEN',
                test_name=result_payload.get('test_name') or 'Generic Test',
                value=result_payload.get('value'),
                unit=result_payload.get('unit'),
                reference_range=result_payload.get('reference_range'),
                status='VALIDATED',
                notes=result_payload.get('notes'),
                is_critical=bool(result_payload.get('is_critical') or False),
            )
            db.session.add(res)
        # The order cannot be closed as finished with nothing to report.
        #
        # The panel route refuses to finalise a request with no results, or with
        # any result that has no value. This sibling route did not, so a
        # troponin or a potassium order was closed as DONE with no result row
        # at all, and the ordering doctor was told the result was ready - and
        # then opened a finished report to find nothing there.
        results = (
            db.session.execute(select(LabResult).filter(LabResult.request_id == req.id))
            .scalars()
            .all()
        )
        if not results:
            return (
                jsonify(
                    {
                        'success': False,
                        'message': 'لا يمكن إنهاء طلب المختبر: لا توجد نتائج مسجلة على اللوحة',
                    }
                ),
                400,
            )
        missing = [res for res in results if not (res.value or '').strip()]
        if missing:
            return (
                jsonify(
                    {
                        'success': False,
                        'message': (
                            f'لا يمكن إنهاء طلب المختبر: {len(missing)} نتيجة غير مكتملة '
                            'ولا يمكن إعلان التقرير جاهزاً قبل إدخالها جميعاً'
                        ),
                    }
                ),
                400,
            )
        # Dual verification: a critical result must be approved by someone
        # other than the person who entered it.
        self_entered_critical = [
            res for res in results if res.is_critical and res.performed_by == current_user.id
        ]
        if self_entered_critical:
            return (
                jsonify(
                    {
                        'success': False,
                        'message': 'النتائج الحرجة تتطلب اعتماد مستخدم آخر غير الذي أدخلها',
                    }
                ),
                403,
            )
        for res in results:
            res.status = LabResultStatus.VALIDATED
        req.status = OrderState.DONE
        req.completed_at = datetime.now(UTC)
        req.updated_at = datetime.now(UTC)
        _log_lab_workflow(req.id, 'DONE', 'complete')
        safe_commit(db.session, error_message='database commit failed', reraise=True)

        try:
            # Same critical-aware notification as the panel finalize path:
            # this quick-complete route used to send a plain info message even
            # when a critical result had just been validated, so the doctor
            # got no urgent alert for a potassium of 7.
            _notify_lab_results_ready(req)
        except Exception:
            logging.warning(f'Error in {__name__}: notification skipped')
        return jsonify({'success': True, 'message': 'تم إكمال الطلب'}), 200
    except Exception:
        safe_rollback(db.session, error_message='database rollback')
        logging.exception('Error completing lab request')
        return jsonify({'success': False, 'message': 'حدث خطأ'}), 500
