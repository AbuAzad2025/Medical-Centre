"""prescriptions routes - extracted from monolithic doctor.py"""

import json
import logging
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

# Imports
from flask import flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import desc, select

from app.extensions import db
from app.shared.enums import VisitState
from app.shared.print_context import generate_qr_data_uri
from models.audit_trail import AuditTrail
from models.department import Department
from models.drug_interaction import DrugInteraction
from models.medication import Prescription
from models.visit import Visit
from routes.doctor import doctor_bp
from services.prescription_service import prescription_service
from utils.db_safety import safe_commit
from utils.decorators import role_required

# PRESCRIPTIONS ROUTES


def _check_drug_interaction_warnings(used_med_ids):
    warnings = []
    try:
        med_ids_sorted = sorted({int(x) for x in used_med_ids if x})
        pairs = []
        for i in range(len(med_ids_sorted)):
            for j in range(i + 1, len(med_ids_sorted)):
                a = min(med_ids_sorted[i], med_ids_sorted[j])
                b = max(med_ids_sorted[i], med_ids_sorted[j])
                pairs.append((a, b))
        if pairs:
            from sqlalchemy import and_, or_

            from models.medication import Medication

            conds = [
                and_(DrugInteraction.medication_a_id == a, DrugInteraction.medication_b_id == b)
                for a, b in pairs
            ]
            rows = (
                db.session.execute(
                    select(DrugInteraction).filter(DrugInteraction.is_active).filter(or_(*conds))
                )
                .scalars()
                .all()
            )
            needed = set()
            for row in rows:
                needed.add(row.medication_a_id)
                needed.add(row.medication_b_id)
            med_map = {}
            if needed:
                meds = (
                    db.session.execute(
                        select(Medication).filter(
                            Medication.id.in_(needed), Medication.tenant_id == g.tenant_id
                        )
                    )
                    .scalars()
                    .all()
                )
                med_map = {m.id: m for m in meds}
            for row in rows:
                a = med_map.get(row.medication_a_id)
                b = med_map.get(row.medication_b_id)
                warnings.append(
                    f'تحذير: تداخل دوائي {a.trade_name if a else row.medication_a_id} ↔ {b.trade_name if b else row.medication_b_id} ({row.severity})'
                )
    except Exception as e:
        logging.warning(f'Error in {__name__}: {e}')
    return warnings


def _notify_pharmacy_non_catalog(non_catalog_medications, visit, current_user):
    """إرسال إشعار للصيدلية بوجود أدوية غير موجودة في النظام"""
    if not non_catalog_medications:
        return
    try:
        from models.notification import Notification

        dept = (
            db.session.execute(
                select(Department).filter(
                    db.or_(Department.name.ilike('%pharmacy%'), Department.name_ar.ilike('%صيدل%'))
                )
            )
            .scalars()
            .first()
        )
        dept_id = dept.id if dept else None
        notif = Notification(
            title='طلب إضافة أدوية غير موجودة',
            message=f'تمت كتابة وصفة تحتوي على أدوية غير موجودة في النظام:\n{non_catalog_medications}\nالزيارة رقم: {visit.id}\nالطبيب: {current_user.full_name}',
            notification_type='info',
            priority='normal',
            recipient_role='pharmacist',
            recipient_department_id=dept_id,
            sender_id=current_user.id,
        )
        db.session.add(notif)
    except Exception as e:
        logging.warning(f'Error in {__name__}: {e}')


@doctor_bp.route('/prescription/<int:visit_id>', methods=['GET', 'POST'])
@login_required
@role_required('doctor', 'admin', 'manager')
def prescription(visit_id):
    """كتابة الوصفة الطبية"""

    try:
        visit = (
            db.session.execute(
                select(Visit).filter(
                    Visit.id == visit_id,
                    Visit.tenant_id == g.tenant_id,
                    Visit.doctor_id == current_user.id,
                )
            )
            .scalars()
            .first()
        )
        if not visit:
            flash('الزيارة غير موجودة', 'error')
            return redirect(url_for('doctor.patient_queue'))
        if visit.status != VisitState.IN_PROGRESS:
            flash('لا يمكن كتابة وصفة إلا أثناء سير العلاج', 'warning')
            return redirect(url_for('doctor.patient_details', visit_id=visit_id))

        from models.medication import Medication
        from models.system_config import SystemConfig

        medications = (
            db.session.execute(
                select(Medication)
                .filter_by(is_active=True)
                .order_by(Medication.trade_name.asc())
                .limit(1000)
            )
            .scalars()
            .all()
        )

        templates_key = f'doctor_rx_templates_{current_user.id}'
        doctor_templates = []
        try:
            cfg = (
                db.session.execute(select(SystemConfig).filter_by(config_key=templates_key))
                .scalars()
                .first()
            )
            if cfg and cfg.config_type == 'json':
                doctor_templates = cfg.get_value() or []
        except Exception:
            doctor_templates = []

        visit_prescriptions = (
            db.session.execute(
                select(Prescription)
                .filter(Prescription.visit_id == visit_id)
                .order_by(desc(Prescription.created_at))
                .limit(10)
            )
            .scalars()
            .all()
        )

        if request.method == 'POST':
            item_med_ids = request.form.getlist('item_medication_id[]')
            item_med_refs = request.form.getlist('item_medication_ref[]')
            item_dosages = request.form.getlist('item_dosage[]')
            item_frequencies = request.form.getlist('item_frequency[]')
            item_durations = request.form.getlist('item_duration_days[]')
            item_quantities = request.form.getlist('item_quantity[]')
            item_instructions = request.form.getlist('item_instructions[]')

            if not item_med_ids and item_med_refs:
                for ref in item_med_refs:
                    ref = (ref or '').strip()
                    if '|' in ref:
                        item_med_ids.append(ref.split('|', 1)[0].strip())
                    else:
                        item_med_ids.append('')

            additional_notes = (request.form.get('additional_notes') or '').strip()
            non_catalog_medications = (request.form.get('non_catalog_medications') or '').strip()

            legacy_medication_name = (request.form.get('medication_name') or '').strip()
            legacy_dosage = (request.form.get('dosage') or '').strip()
            legacy_frequency = (request.form.get('frequency') or '').strip()
            legacy_duration = (request.form.get('duration') or '').strip()
            legacy_instructions = (request.form.get('instructions') or '').strip()

            legacy_duration_days = 0
            if legacy_duration:
                for part in legacy_duration.replace('-', ' ').replace('/', ' ').split():
                    if part.isdigit():
                        legacy_duration_days = int(part)
                        break

            any_item = any((x or '').strip() for x in item_med_ids)
            if (not any_item) and legacy_medication_name:
                try:
                    med = (
                        db.session.execute(
                            select(Medication).filter(
                                db.or_(
                                    Medication.trade_name.ilike(legacy_medication_name),
                                    Medication.generic_name.ilike(legacy_medication_name),
                                    Medication.scientific_name.ilike(legacy_medication_name),
                                )
                            )
                        )
                        .scalars()
                        .first()
                    )
                except Exception:
                    med = None
                if med and legacy_dosage and legacy_frequency and legacy_duration_days > 0:
                    item_med_ids = [str(med.id)]
                    item_dosages = [legacy_dosage]
                    item_frequencies = [legacy_frequency]
                    item_durations = [str(legacy_duration_days)]
                    item_quantities = ['1']
                    item_instructions = [legacy_instructions]
                    any_item = True
                else:
                    legacy_line_parts = [legacy_medication_name]
                    if legacy_dosage:
                        legacy_line_parts.append(f'جرعة: {legacy_dosage}')
                    if legacy_frequency:
                        legacy_line_parts.append(f'تكرار: {legacy_frequency}')
                    if legacy_duration:
                        legacy_line_parts.append(f'المدة: {legacy_duration}')
                    if legacy_instructions:
                        legacy_line_parts.append(f'تعليمات: {legacy_instructions}')
                    legacy_line = ' | '.join([x for x in legacy_line_parts if x])
                    non_catalog_medications = (
                        non_catalog_medications + '\n' if non_catalog_medications else ''
                    ) + legacy_line

            if (not any_item) and (not additional_notes) and (not non_catalog_medications):
                flash('يرجى إضافة دواء واحد على الأقل من القائمة', 'warning')
                return render_template(
                    'doctor/prescription.html',
                    visit=visit,
                    medications=medications,
                    doctor_templates=doctor_templates,
                    visit_prescriptions=visit_prescriptions,
                )

            # A per-row discriminator, not a timestamp. prescription_number is
            # unique, and a clock-derived number collides whenever two drugs are
            # written for one visit inside the same second - an amendment, a
            # double-click, or any retry after a timeout is enough. Higher time
            # resolution only narrows the window; the uuid makes it unreachable.
            prescription_number = f'RX-{visit_id}-{uuid4().hex[:12]}'
            notes_parts = []
            if additional_notes:
                notes_parts.append(additional_notes)
            if non_catalog_medications:
                notes_parts.append('أدوية غير موجودة بالمخزون:\n' + non_catalog_medications)
            notes = '\n\n'.join([p for p in notes_parts if p]) or None

            warnings = []
            used_med_ids = set()
            items = []
            for i in range(
                max(
                    len(item_med_ids),
                    len(item_med_refs),
                    len(item_dosages),
                    len(item_frequencies),
                    len(item_durations),
                    len(item_instructions),
                    len(item_quantities),
                )
            ):
                med_id_raw = item_med_ids[i] if i < len(item_med_ids) else ''
                if not (med_id_raw or '').strip():
                    continue
                try:
                    med_id = int(str(med_id_raw).strip())
                except Exception:
                    continue

                med = prescription_service.get_medication(med_id)
                if not med:
                    continue
                used_med_ids.add(med.id)

                dosage = (item_dosages[i] if i < len(item_dosages) else '').strip()
                frequency = (item_frequencies[i] if i < len(item_frequencies) else '').strip()
                duration_days_raw = (item_durations[i] if i < len(item_durations) else '').strip()
                quantity_raw = (item_quantities[i] if i < len(item_quantities) else '').strip()
                instructions = (
                    item_instructions[i] if i < len(item_instructions) else ''
                ).strip() or None
                if not instructions:
                    instructions = (
                        getattr(med, 'standard_instructions', None) or ''
                    ).strip() or None

                if not dosage or not frequency:
                    continue

                try:
                    duration_days = int(duration_days_raw)
                except Exception:
                    duration_days = 0
                if duration_days <= 0:
                    continue

                try:
                    quantity = int(quantity_raw) if quantity_raw else 1
                except Exception:
                    quantity = 1
                if quantity <= 0:
                    quantity = 1

                stored_dosage = f'{dosage} | {frequency}' if frequency else dosage
                items.append(
                    {
                        'medication_id': med.id,
                        'dosage': stored_dosage,
                        'quantity': quantity,
                        'duration_days': duration_days,
                        'instructions': instructions,
                    }
                )

                try:
                    from models.patient import PatientAllergy

                    allergy_records = (
                        db.session.execute(
                            select(PatientAllergy).filter_by(patient_id=visit.patient_id)
                        )
                        .scalars()
                        .all()
                    )
                    med_names = [
                        x
                        for x in [
                            (med.trade_name or '').lower(),
                            (med.generic_name or '').lower(),
                            (med.scientific_name or '').lower(),
                        ]
                        if x
                    ]
                    for ar in allergy_records:
                        allergen = (ar.allergen or '').lower()
                        if not allergen:
                            continue
                        if any(allergen in n or n in allergen for n in med_names):
                            warnings.append(f'تحذير: حساسية مسجلة تجاه {med.trade_name}')
                            break
                except Exception as e:
                    logging.warning(f'Error in {__name__}: {e}')
            warnings.extend(_check_drug_interaction_warnings(used_med_ids))

            # P2-002: Delegate Prescription + PrescriptionItem creation to the service.
            ok, result = prescription_service.create_prescription(
                patient_id=visit.patient_id,
                doctor_id=current_user.id,
                visit_id=visit_id,
                tenant_id=getattr(current_user, 'tenant_id', None),
                items=items,
                notes=notes,
                diagnosis=visit.diagnosis,
                prescription_number=prescription_number,
            )
            if not ok:
                hard_stops = []
                if isinstance(result, str):
                    msg = result
                    if 'HARD STOP' in msg:
                        hard_stops.append(msg)
                from flask import request as _req

                if _req.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return jsonify(
                        {
                            'success': False,
                            'hard_stops': hard_stops,
                            'message': f'تعذر حفظ الوصفة: {result}',
                        }
                    ), 422
                flash(f'تعذر حفظ الوصفة: {result}', 'error')
                return redirect(url_for('doctor.patient_details', visit_id=visit_id))
            prescription = result
            for alert in getattr(prescription, 'safety_warnings', None) or []:
                warnings.append(f'تحذير: {getattr(alert, "message", alert)}')
            warnings.extend(
                _fire_cds_rules(visit.patient_id, visit_id, prescription.id, used_med_ids)
            )
            visit.prescription_issued = True
            # === Financial Gate: Hub-and-Spoke ===
            # The patient owes money for this visit, so the visit moves to reception,
            # where the unpaid-visit worklist (driven by visit.payment_status =
            # PENDING) is what actually collects it.
            #
            # Three things here were wrong and they masked each other:
            #
            #   * The department lookup called Department.get_type unbound. get_type is
            #     a plain Python method that resolves the type from the name, so it
            #     cannot be a SQL predicate — evaluating it raised TypeError before
            #     the query was built, and a bare `except Exception: pass` swallowed
            #     that. The hand-off never ran, for anyone, ever.
            #
            #   * The hand-off then called add_patient_to_queue. That is refused for
            #     any visit that is not PAID — and this patient is being sent to
            #     reception precisely in order to pay. The settlement hand-off asked
            #     the queue for the one thing the queue exists to withhold. Even with
            #     the lookup fixed it could not have succeeded.
            #
            #   * visit.doctor_id was cleared. That was never part of the hand-off:
            #     add_patient_to_queue only reads doctor_id when creating a brand new
            #     visit, and this one already exists. Clearing it destroyed the
            #     visit's clinical owner and made this very route unreachable
            #     afterwards, because the guard selects Visit.doctor_id ==
            #     current_user.id. A prescriber could never amend their own
            #     prescription.
            handed_off = False
            try:
                from models.department import Department

                reception_dept = next(
                    (
                        d
                        for d in db.session.execute(
                            select(Department).filter_by(is_active=True, tenant_id=g.tenant_id)
                        )
                        .scalars()
                        .all()
                        if d.get_type() == 'reception'
                    ),
                    None,
                )
                if reception_dept is None:
                    logging.warning(
                        'Prescription written but no active reception department exists; '
                        'the visit was not routed for settlement'
                    )
                else:
                    visit.department_id = reception_dept.id
                    handed_off = True
            except Exception:
                # This used to swallow the failure silently, which is how a dead
                # hand-off stayed invisible. Log it and leave the flag unset.
                logging.exception('Prescription settlement hand-off failed')

            if handed_off:
                visit.pending_financial_settlement = True

            _notify_pharmacy_non_catalog(non_catalog_medications, visit, current_user)

            save_template = (request.form.get('save_as_template') or '') == 'on'
            template_name = (request.form.get('template_name') or '').strip()
            if save_template and template_name:
                try:
                    import secrets

                    tpl_items = []
                    for it in prescription.items.all():
                        label = ''
                        try:
                            m = it.medication
                            if m:
                                label = f'{m.trade_name}{f" ({m.generic_name})" if m.generic_name else ""} — {m.scientific_name} — {m.strength} {m.dosage_form}'
                        except Exception:
                            label = ''
                        dosage_part = it.dosage or ''
                        freq_part = ''
                        if ' | ' in dosage_part:
                            dosage_part, freq_part = dosage_part.split(' | ', 1)
                        tpl_items.append(
                            {
                                'medication_id': it.medication_id,
                                'medication_label': label,
                                'dosage': (dosage_part or '').strip(),
                                'frequency': (freq_part or '').strip(),
                                'duration_days': it.duration_days,
                                'quantity': it.quantity,
                                'instructions': it.instructions or '',
                            }
                        )
                    new_tpl = {
                        'id': secrets.token_hex(8),
                        'name': template_name,
                        'items': tpl_items,
                    }
                    cfg = (
                        db.session.execute(select(SystemConfig).filter_by(config_key=templates_key))
                        .scalars()
                        .first()
                    )
                    if not cfg:
                        cfg = SystemConfig(
                            config_key=templates_key,
                            config_type='json',
                            config_value='[]',
                            category='general',
                            description='قوالب وصفات الطبيب',
                            is_system=False,
                            is_encrypted=False,
                            created_by=current_user.id,
                            updated_by=current_user.id,
                        )
                        db.session.add(cfg)
                    existing = cfg.get_value() if cfg and cfg.config_type == 'json' else []
                    if not isinstance(existing, list):
                        existing = []
                    existing.append(new_tpl)
                    cfg.set_value(existing)
                    cfg.updated_by = current_user.id
                except Exception as e:
                    logging.warning(f'Error in {__name__}: {e}')
            safe_commit(db.session, error_message='database commit failed', reraise=True)

            for w in warnings:
                flash(w, 'warning')
            try:
                db.session.add(
                    AuditTrail(
                        entity_type='visit',
                        entity_id=visit_id,
                        action='update',
                        user_id=current_user.id,
                        user_ip=request.remote_addr,
                        user_agent=request.headers.get('User-Agent'),
                        description='إضافة وصفة طبية',
                        new_values=json.dumps(
                            {
                                'prescription_id': prescription.id,
                                'items_count': prescription.items.count(),
                            }
                        ),
                    )
                )
                # Roll back at the point of failure, not only in the outer handler.
                # After a failed flush the transaction is aborted, so the next
                # statement - the follow-up read, or the tenant filter re-asserting
                # SET LOCAL - fails too, and the operator is shown a tenant
                # isolation error instead of the uniqueness violation that actually
                # happened. Rolling back here restores a usable session and lets
                # the real cause propagate.
                try:
                    safe_commit(db.session, error_message='database commit failed', reraise=True)
                except Exception:
                    db.session.rollback()
                    raise
            except Exception as e:
                # The audit row is a record of the write, not a precondition for
                # it. If it fails the prescription is still saved, so the failure
                # is logged rather than raised.
                logging.warning(f'Error in {__name__}: {e}')
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify(
                    {
                        'success': True,
                        'warnings': warnings,
                        'redirect': url_for('doctor.patient_details', visit_id=visit_id),
                    }
                )
            flash('تم حفظ الوصفة بنجاح', 'success')
            return redirect(url_for('doctor.patient_details', visit_id=visit_id))

        return render_template(
            'doctor/prescription.html',
            visit=visit,
            medications=medications,
            doctor_templates=doctor_templates,
            visit_prescriptions=visit_prescriptions,
        )
    except Exception:
        # Roll the aborted transaction back before anything else touches the
        # session. After a failed flush the transaction is aborted, so every
        # later statement in the same session fails too - usually the tenant
        # filter re-asserting SET LOCAL, which surfaces as a TenantIsolationError
        # instead of the real cause. One rejected prescription left the session
        # broken for the rest of the request.
        db.session.rollback()
        logging.exception('Error in prescription')
        flash('حدث خطأ في حفظ الوصفة', 'error')
        return redirect(url_for('doctor.patient_queue'))


def _fire_cds_rules(patient_id, visit_id, prescription_id, medication_ids):
    """Evaluate active MEDICATION rules and persist the ones that fire.

    The rule engine existed (models + admin pages) but nothing in the
    prescribing path ever created a ``CDSFiredAlert`` outside tests, so a
    configured rule could never reach a doctor. Matching is by medication id
    in ``trigger_entity_code`` (second code, when set, must also be present).
    Returns human-readable messages for the prescriber.
    """
    messages = []
    try:
        med_ids = {str(m) for m in (medication_ids or []) if m}
        if not med_ids:
            return messages
        from models.cds_alert import CDSAlertRule, CDSFiredAlert

        rules = (
            db.session.execute(
                select(CDSAlertRule).filter(
                    CDSAlertRule.is_active.is_(True),
                    CDSAlertRule.trigger_entity_type == 'MEDICATION',
                )
            )
            .scalars()
            .all()
        )
        for rule in rules:
            code = (rule.trigger_entity_code or '').strip()
            code2 = (rule.trigger_entity_code_2 or '').strip()
            if code and code not in med_ids:
                continue
            if code2 and code2 not in med_ids:
                continue
            message = rule.alert_message_ar or rule.alert_message
            db.session.add(
                CDSFiredAlert(
                    rule_id=rule.id,
                    patient_id=patient_id,
                    visit_id=visit_id,
                    prescription_id=prescription_id,
                    severity=rule.min_severity or 'MODERATE',
                    alert_title=rule.alert_title,
                    alert_message=message,
                    suggested_action=rule.suggested_action,
                )
            )
            messages.append(f'تنبيه سريري: {message}')
    except Exception as e:
        logging.warning(f'CDS rule evaluation failed: {e}')
    return messages


@doctor_bp.route('/print-prescription/<int:prescription_id>')
@login_required
@role_required('doctor', 'admin', 'manager')
def print_prescription(prescription_id):
    """طباعة الوصفة الطبية
    Solo doctors print their own prescriptions without requiring the pharmacy
    module; ownership is enforced so doctors cannot print each other's work.
    """

    try:
        from utils.tenant_query import TenantContextError, get_tenant_record

        try:
            prescription = get_tenant_record(Prescription, prescription_id)
        except TenantContextError:
            prescription = None
        if not prescription:
            flash('الوصفة غير موجودة', 'error')
            return redirect(url_for('doctor.patient_queue'))
        if (
            current_user.role == 'doctor'
            and getattr(prescription, 'doctor_id', None) != current_user.id
        ):
            flash('يمكنك طباعة روشيتا مريضك فقط', 'error')
            return redirect(url_for('doctor.patient_queue'))

        qr_data_uri = generate_qr_data_uri(
            f'RX|{prescription.id}|{prescription.patient_id}|{prescription.created_at.isoformat() if prescription.created_at else ""}'
        )
        return render_template(
            'print/prescription.html', prescription=prescription, qr_data_uri=qr_data_uri
        )
    except Exception:
        logging.exception('Error printing prescription')
        flash('حدث خطأ في طباعة الوصفة', 'error')
        return redirect(url_for('doctor.patient_queue'))


@doctor_bp.route('/download-prescription-pdf/<int:prescription_id>')
@login_required
@role_required('doctor', 'admin', 'manager')
def download_prescription_pdf(prescription_id):
    """Generate a real PDF for the prescription (works even when the in-app
    browser cannot complete window.print()). Ownership is enforced like print.
    """
    from flask import make_response

    from utils.tenant_query import TenantContextError, get_tenant_record

    try:
        try:
            prescription = get_tenant_record(Prescription, prescription_id)
        except TenantContextError:
            prescription = None
        if not prescription:
            flash('الوصفة غير موجودة', 'error')
            return redirect(url_for('doctor.patient_queue'))
        if (
            current_user.role == 'doctor'
            and getattr(prescription, 'doctor_id', None) != current_user.id
        ):
            flash('يمكنك تحميل روشيتا مرضاك فقط', 'error')
            return redirect(url_for('doctor.patient_queue'))

        from services.prescription_pdf_service import build_prescription_pdf, make_qr_png

        payload = (
            f'RX|{prescription.id}|{prescription.patient_id}|'
            f'{prescription.created_at.isoformat() if prescription.created_at else ""}'
        )
        org = ''
        try:
            from app.core.tenant.models import Tenant

            tenant = db.session.get(Tenant, g.tenant_id) if getattr(g, 'tenant_id', None) else None
            org = tenant.name if tenant else ''
        except Exception:
            pass
        pdf = build_prescription_pdf(prescription, org, make_qr_png(payload))
        resp = make_response(pdf)
        resp.headers['Content-Type'] = 'application/pdf'
        resp.headers['Content-Disposition'] = (
            f'attachment; filename="prescription-{prescription.prescription_number or prescription.id}.pdf"'
        )
        return resp
    except Exception:
        logging.exception('Error generating prescription PDF')
        flash('حدث خطأ في إنشاء ملف PDF', 'error')
        return redirect(url_for('doctor.patient_queue'))


@doctor_bp.route('/prescriptions')
@login_required
@role_required('doctor', 'admin', 'manager')
def prescriptions():
    """الوصفات الطبية — قائمة الوصفات الخاصة بالطبيب"""
    try:
        from sqlalchemy import func

        from models.medication import Prescription
        from models.visit import Visit

        today = date.today()
        page = request.args.get('page', 1, type=int)
        per_page = 20

        # Base query: prescriptions for this doctor's visits
        query = (
            select(Prescription)
            .join(Visit)
            .filter(
                Visit.doctor_id == current_user.id,
                Prescription.tenant_id == g.tenant_id
                if hasattr(Prescription, 'tenant_id') and g.tenant_id
                else True,
            )
        )

        total = db.session.execute(select(func.count()).select_from(query.subquery())).scalar()
        prescriptions = (
            db.session.execute(query.offset((page - 1) * per_page).limit(per_page)).scalars().all()
        )
        pages = (total + per_page - 1) // per_page if total > 0 else 1

        # Stats
        today_count = db.session.execute(
            select(func.count())
            .select_from(Prescription)
            .join(Visit)
            .filter(Visit.doctor_id == current_user.id, func.date(Prescription.created_at) == today)
        ).scalar()

        week_count = db.session.execute(
            select(func.count())
            .select_from(Prescription)
            .join(Visit)
            .filter(
                Visit.doctor_id == current_user.id,
                Prescription.created_at >= today - timedelta(days=7),
            )
        ).scalar()

        return render_template(
            'doctor/prescriptions.html',
            prescriptions=prescriptions,
            today_count=today_count,
            week_count=week_count,
            total=total,
            page=page,
            pages=pages,
        )
    except Exception:
        logging.exception('Error loading prescriptions')
        flash('حدث خطأ في تحميل الوصفات', 'error')
        return redirect(url_for('doctor.dashboard'))


@doctor_bp.route('/print-invoice/<int:invoice_id>')
@login_required
@role_required('doctor', 'admin', 'manager')
def print_invoice(invoice_id):
    """طباعة الفاتورة للطبيب المنفرد (مريضه فقط، تتطلب billing)."""
    from utils.tenant_query import TenantContextError, get_tenant_record

    if 'billing' not in getattr(g, 'enabled_modules', set()):
        flash('وحدة الفوترة غير مفعلة في باقتك الحالية', 'error')
        return redirect(url_for('main.dashboard'))
    try:
        from models.invoice import Invoice
        from models.visit import Visit

        try:
            invoice = get_tenant_record(Invoice, invoice_id)
        except TenantContextError:
            invoice = None
        if not invoice:
            flash('الفاتورة غير موجودة', 'error')
            return redirect(url_for('doctor.patient_queue'))
        if current_user.role == 'doctor':
            visit = None
            try:
                if invoice.visit_id:
                    visit = get_tenant_record(Visit, invoice.visit_id)
            except TenantContextError:
                visit = None
            if not visit or visit.doctor_id != current_user.id:
                flash('يمكنك طباعة فاتورة مريضك فقط', 'error')
                return redirect(url_for('doctor.patient_queue'))
        qr_data_uri = generate_qr_data_uri(
            f'INV|{invoice.id}|{invoice.visit_id}|{invoice.total_amount}'
        )
        return render_template('print/invoice.html', invoice=invoice, qr_data_uri=qr_data_uri)
    except Exception:
        logging.exception('Error printing invoice (doctor)')
        flash('حدث خطأ في طباعة الفاتورة', 'error')
        return redirect(url_for('doctor.patient_queue'))


@doctor_bp.route('/print-receipt/<int:visit_id>')
@login_required
@role_required('doctor', 'admin', 'manager')
def print_receipt(visit_id):
    """طباعة الإيصال للطبيب المنفرد (مريضه فقط، تتطلب billing)."""
    from utils.tenant_query import TenantContextError, get_tenant_record

    if 'billing' not in getattr(g, 'enabled_modules', set()):
        flash('وحدة الفوترة غير مفعلة في باقتك الحالية', 'error')
        return redirect(url_for('main.dashboard'))
    try:
        from models.visit import Visit

        try:
            visit = get_tenant_record(Visit, visit_id)
        except TenantContextError:
            visit = None
        if not visit:
            flash('الزيارة غير موجودة', 'error')
            return redirect(url_for('doctor.patient_queue'))
        if current_user.role == 'doctor' and visit.doctor_id != current_user.id:
            flash('يمكنك طباعة إيصال مريضك فقط', 'error')
            return redirect(url_for('doctor.patient_queue'))
        qr_data_uri = generate_qr_data_uri(
            f'RCPT|{visit.id}|{visit.patient_id}|{visit.total_amount}'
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
            last_payment=None,
            survey_url=None,
        )
    except Exception:
        logging.exception('Error printing receipt (doctor)')
        flash('حدث خطأ في طباعة الإيصال', 'error')
        return redirect(url_for('doctor.patient_queue'))
