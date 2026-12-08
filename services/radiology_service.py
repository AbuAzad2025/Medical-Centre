"""
Radiology Service - Business logic for radiology operations.
Extracted from routes/radiology/ to centralize validation, creation, and workflow.
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import UTC, date, datetime
from typing import Any

from flask import g
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload
from werkzeug.utils import secure_filename

from app.extensions import db
from services.feature_gate_service import require_module
from utils.db_safety import safe_commit, safe_rollback


class RadiologyService:
    """Centralized radiology business logic"""

    # ==================== REQUEST CREATION ====================

    @staticmethod
    @require_module('radiology')
    def create_request(
        visit_id: int | None = None,
        *,
        requested_by: int | None = None,
        modality: str | None = None,
        body_part: str | None = None,
        notes: str | None = None,
        tenant_id: int | None = None,
        patient_id: int | None = None,
    ) -> tuple[bool, dict]:
        """Create a structured RadiologyRequest from a clinician order.

        P2-003: Canonical path for ordering radiology studies. Free-text notes
        are still preserved in the linked Visit record (P2-000 contract).

        Dynamic bundle isolation: ``visit_id`` is optional for standalone-
        radiology bundles (no ``doctor`` / ``reception`` module). When those
        modules are active a visit is required; otherwise a walk-in request
        with an explicit ``patient_id`` is accepted.
        """
        from models.radiology_request import RadiologyRequest
        from models.visit import Visit

        tid = tenant_id or getattr(g, 'tenant_id', None)

        from services.feature_gate_service import FeatureGateService

        doctor_or_reception_active = False
        if tid:
            doctor_or_reception_active = FeatureGateService.module_enabled(
                tid, 'doctor'
            ) or FeatureGateService.module_enabled(tid, 'reception')

        visit = None
        if visit_id is not None:
            visit = (
                db.session.execute(
                    select(Visit).filter(Visit.id == visit_id, Visit.tenant_id == tid)
                )
                .scalars()
                .first()
            )
            if not visit:
                return False, {'error': 'Visit not found'}
            tenant_id = tenant_id or visit.tenant_id
        elif doctor_or_reception_active:
            return False, {
                'error': 'visit_id is required when the doctor or reception module is enabled'
            }

        resolved_patient_id = None
        if visit is not None:
            resolved_patient_id = visit.patient_id
        elif patient_id is not None:
            from models.patient import Patient

            patient = (
                db.session.execute(
                    select(Patient).filter(Patient.id == patient_id, Patient.tenant_id == tid)
                )
                .scalars()
                .first()
            )
            if not patient:
                return False, {'error': 'Patient not found'}
            resolved_patient_id = patient.id
            tenant_id = tenant_id or patient.tenant_id
        else:
            return False, {'error': 'patient_id is required for standalone radiology walk-in'}

        tenant_id = tenant_id or tid

        from services.feature_gate_service import FeatureGateService

        if requested_by is None and FeatureGateService.module_enabled(tenant_id, 'doctor'):
            return False, {
                'error': 'Prescriber (requested_by) is required when the doctor module is enabled'
            }

        from app.core.module.models import TenantModule

        if (
            not db.session.execute(
                select(TenantModule).filter_by(
                    tenant_id=tenant_id, module_name='radiology', is_active=True
                )
            )
            .scalars()
            .first()
        ):
            raise PermissionError('Radiology module is not enabled for this tenant')
        now = datetime.now(UTC)
        request_number = f'RAD-{visit.id if visit else 0}-{int(now.timestamp())}'

        rad_request = RadiologyRequest(
            tenant_id=tenant_id,
            visit_id=visit.id if visit else None,
            patient_id=resolved_patient_id,
            requested_by=requested_by,
            request_number=request_number,
            status='REQUESTED',
            modality=(modality or '').upper() or None,
            body_part=(body_part or '').strip() or None,
            notes=notes or '',
            created_at=now,
            updated_at=now,
        )
        db.session.add(rad_request)
        db.session.flush()

        # Order-to-cash: attach a collectable charge on the visit/invoice when a
        # visit is linked, resolving pricing through ServicePrice / PricingCatalog
        # (no new table or migration). Unpaid charges keep payment_status PENDING.
        if visit is not None and tenant_id:
            try:
                from decimal import Decimal

                from models.invoice import Invoice, InvoiceService
                from models.pricing import PricingCatalog, ServicePrice

                # Resolve price: prefer ServicePrice (radiology_scan), then
                # PricingCatalog (radiology), then 0.
                resolved_price = Decimal('0')
                service_name = f'{modality or ""} {body_part or ""}'.strip() or 'Radiology scan'
                try:
                    sp = (
                        db.session.execute(
                            select(ServicePrice).filter_by(
                                tenant_id=tenant_id,
                                service_type='radiology_scan',
                                is_active=True,
                            )
                        )
                        .scalars()
                        .first()
                    )
                    if sp:
                        resolved_price = Decimal(str(sp.get_price('cash')))
                        service_name = sp.service_name or service_name
                except Exception:
                    pass
                if resolved_price <= 0:
                    try:
                        pc = (
                            db.session.execute(
                                select(PricingCatalog).filter_by(
                                    tenant_id=tenant_id,
                                    service_type='radiology',
                                    is_active=True,
                                )
                            )
                            .scalars()
                            .first()
                        )
                        if pc:
                            resolved_price = Decimal(str(pc.get_final_price()))
                            service_name = pc.service_name_ar or service_name
                    except Exception:
                        pass

                if resolved_price > 0:
                    invoice = (
                        db.session.execute(
                            select(Invoice)
                            .filter_by(visit_id=visit.id)
                            .order_by(Invoice.created_at.desc())
                        )
                        .scalars()
                        .first()
                    )
                    if not invoice:
                        invoice = Invoice(
                            tenant_id=tenant_id,
                            visit_id=visit.id,
                            invoice_number=f'INV-{visit.id}-{int(now.timestamp())}',
                            status='ISSUED',
                            currency=getattr(visit, 'currency', None) or 'ILS',
                            total_amount=visit.total_amount or 0,
                            paid_amount=visit.paid_amount or 0,
                            created_by=requested_by,
                        )
                        db.session.add(invoice)
                        db.session.flush()

                    line = InvoiceService(
                        tenant_id=tenant_id,
                        invoice_id=invoice.id,
                        visit_id=visit.id,
                        service_code='RAD',
                        service_name=service_name,
                        quantity=1,
                        unit_price=resolved_price,
                        total_price=resolved_price,
                        created_by=requested_by,
                    )
                    db.session.add(line)

                    visit.total_amount = (visit.total_amount or 0) + resolved_price
                    invoice.total_amount = (invoice.total_amount or 0) + resolved_price

                    db.session.flush()

                    remaining = (visit.total_amount or 0) - (visit.paid_amount or 0)
                    if remaining > 0:
                        from app.shared.enums import PaymentStatus

                        visit.payment_status = (
                            PaymentStatus.PARTIAL
                            if (visit.paid_amount or 0) > 0
                            else PaymentStatus.PENDING
                        )
            except Exception:
                logging.exception('Error attaching radiology charges to visit')

        return True, {
            'radiology_request_id': rad_request.id,
            'request_number': request_number,
        }

    # ==================== WORKLIST QUERIES ====================

    @staticmethod
    @require_module('radiology')
    def get_request_counts() -> dict:
        from models.radiology_request import RadiologyRequest

        today = date.today()
        return {
            'requested': db.session.execute(
                select(func.count())
                .select_from(RadiologyRequest)
                .filter(RadiologyRequest.status == 'REQUESTED')
            ).scalar(),
            'in_progress': db.session.execute(
                select(func.count())
                .select_from(RadiologyRequest)
                .filter(RadiologyRequest.status == 'IN_PROGRESS')
            ).scalar(),
            'done_today': db.session.execute(
                select(func.count())
                .select_from(RadiologyRequest)
                .filter(
                    RadiologyRequest.status == 'DONE',
                    db.func.date(RadiologyRequest.updated_at) == today,
                )
            ).scalar(),
        }

    @staticmethod
    @require_module('radiology')
    def get_worklist(status: str = 'REQUESTED') -> list:
        from models.radiology_request import RadiologyRequest

        today = date.today()
        # Both process.html and radiology_requests.html dereference patient and
        # requester per row; bound the list to the same 200 rows lab uses.
        q = RadiologyRequest.query.options(
            joinedload(RadiologyRequest.patient),
            joinedload(RadiologyRequest.requester),
        )
        if status == 'DONE_TODAY':
            q = q.filter(
                RadiologyRequest.status == 'DONE',
                db.func.date(RadiologyRequest.updated_at) == today,
            )
        elif status:
            q = q.filter(RadiologyRequest.status == status)
        return q.order_by(RadiologyRequest.created_at.desc()).limit(200).all()

    @staticmethod
    @require_module('radiology')
    def get_request_by_id(request_id: int) -> Any | None:
        from models.radiology_request import RadiologyRequest

        return (
            db.session.execute(
                select(RadiologyRequest).filter(
                    RadiologyRequest.id == request_id, RadiologyRequest.tenant_id == g.tenant_id
                )
            )
            .scalars()
            .first()
        )

    @staticmethod
    @require_module('radiology')
    def get_results_for_request(request_id: int) -> Any | None:
        from models.radiology_request import RadiologyRequest

        req = (
            db.session.execute(
                select(RadiologyRequest).filter(
                    RadiologyRequest.id == request_id, RadiologyRequest.tenant_id == g.tenant_id
                )
            )
            .scalars()
            .first()
        )
        if req and req.results:
            return req.results[0]
        return None

    @staticmethod
    @require_module('radiology')
    def get_uploads_for_result(result_id: int) -> list:
        from models.file_management import FileUpload

        return (
            db.session.execute(
                select(FileUpload)
                .filter_by(related_entity_type='radiology_result', related_entity_id=result_id)
                .order_by(FileUpload.uploaded_at.desc())
            )
            .scalars()
            .all()
        )

    @staticmethod
    @require_module('radiology')
    def build_visit_map(requests_list: list) -> dict:
        """Build visit_id -> Visit mapping for a list of radiology requests."""
        from models.visit import Visit

        visit_ids = [r.visit_id for r in requests_list if getattr(r, 'visit_id', None)]
        if not visit_ids:
            return {}
        visits = db.session.execute(select(Visit).filter(Visit.id.in_(visit_ids))).scalars().all()
        return {v.id: v for v in visits}

    # ==================== RESULT CREATION ====================

    @staticmethod
    @require_module('radiology')
    def create_or_update_result(
        request_id: int, report_text: str, conclusion: str | None = None, is_critical: bool = False
    ) -> Any | None:
        from models.radiology_request import RadiologyRequest
        from models.radiology_result import RadiologyResult

        try:
            req = (
                db.session.execute(
                    select(RadiologyRequest).filter(
                        RadiologyRequest.id == request_id, RadiologyRequest.tenant_id == g.tenant_id
                    )
                )
                .scalars()
                .first()
            )
            if not req:
                return None
            result = (
                req.results[0]
                if req.results
                else RadiologyResult(
                    request_id=request_id, patient_id=req.patient_id, status='PENDING'
                )
            )
            result.findings = report_text
            if conclusion is not None:
                result.impression = conclusion
            result.is_critical = is_critical
            if not result.id:
                db.session.add(result)
            db.session.flush()
            return result
        except Exception:
            safe_rollback(db.session, error_message='فشل إنشاء نتيجة الأشعة')
            logging.exception('Error creating radiology result')
            return None

    @staticmethod
    @require_module('radiology')
    def finalize_result(request_id: int) -> bool:
        from models.radiology_request import RadiologyRequest

        try:
            req = (
                db.session.execute(
                    select(RadiologyRequest).filter(
                        RadiologyRequest.id == request_id, RadiologyRequest.tenant_id == g.tenant_id
                    )
                )
                .scalars()
                .first()
            )
            if not req:
                return False
            result = req.results[0] if req.results else None
            if result:
                result.status = 'COMPLETED'
                result.completed_at = datetime.now(UTC)
            req.status = 'DONE'
            req.updated_at = datetime.now(UTC)
            safe_commit(db.session, error_message='فشل اعتماد نتيجة الأشعة', reraise=True)
            return True
        except Exception:
            logging.exception('Error finalizing radiology result')
            return False

    @staticmethod
    @require_module('radiology')
    def claim_request(request_id: int, user_id: int) -> bool:
        from models.radiology_request import RadiologyRequest

        try:
            req = (
                db.session.execute(
                    select(RadiologyRequest).filter(
                        RadiologyRequest.id == request_id, RadiologyRequest.tenant_id == g.tenant_id
                    )
                )
                .scalars()
                .first()
            )
            if not req or req.status != 'REQUESTED':
                return False
            req.status = 'IN_PROGRESS'
            safe_commit(db.session, error_message='فشل استلام طلب الأشعة', reraise=True)
            return True
        except Exception:
            logging.exception('Error claiming radiology request')
            return False

    # ==================== STATE MACHINE ====================
    _RAD_TRANSITIONS: dict[str, set[str]] = {
        'REQUESTED': {'IN_PROGRESS', 'CANCELLED'},
        'IN_PROGRESS': {'DONE', 'CANCELLED'},
        'DONE': set(),
        'CANCELLED': set(),
    }
    _RAD_TERMINAL_STATUSES = {'DONE', 'CANCELLED'}

    @staticmethod
    def can_transition_rad(from_status: str, to_status: str) -> bool:
        return to_status in RadiologyService._RAD_TRANSITIONS.get(
            (from_status or '').upper(), set()
        )

    @staticmethod
    @require_module('radiology')
    def transition_request(
        request_id: int, to_status: str, actor_id: int | None = None
    ) -> tuple[bool, dict]:
        from models.radiology_request import RadiologyRequest

        req = (
            db.session.execute(
                select(RadiologyRequest).filter(
                    RadiologyRequest.id == request_id, RadiologyRequest.tenant_id == g.tenant_id
                )
            )
            .scalars()
            .first()
        )
        if not req:
            return False, {'error': 'Radiology request not found'}
        to_status = (to_status or '').upper()
        if not RadiologyService.can_transition_rad(req.status, to_status):
            return False, {'error': f'Invalid transition {req.status} -> {to_status}'}
        now = datetime.now(UTC)
        req.status = to_status
        req.updated_at = now
        RadiologyService.log_action(
            'update', f'transition {req.id} -> {to_status}', user_id=actor_id
        )
        if not safe_commit(db.session, error_message='Error transitioning radiology request'):
            return False, {'error': 'Error transitioning radiology request'}
        return True, {'request_id': req.id, 'status': req.status}

    # ==================== CANCEL & AMEND ====================

    @staticmethod
    @require_module('radiology')
    def cancel_request(
        request_id: int, cancelled_by: int, reason: str | None = None
    ) -> tuple[bool, dict]:
        """Cancel a radiology request. Radiology uses raw status strings.

        Returns ``(ok, payload)``; terminal requests (DONE/CANCELLED) are rejected.
        """
        from models.radiology_request import RadiologyRequest

        try:
            req = (
                db.session.execute(
                    select(RadiologyRequest).filter(
                        RadiologyRequest.id == request_id,
                        RadiologyRequest.tenant_id == g.tenant_id,
                    )
                )
                .scalars()
                .first()
            )
            if not req:
                return False, {'error': 'Radiology request not found'}
            if req.status in RadiologyService._RAD_TERMINAL_STATUSES:
                return False, {'error': f'Cannot cancel a request in status {req.status}'}
            now = datetime.now(UTC)
            req.status = 'CANCELLED'
            req.cancelled_at = now
            req.cancelled_by = cancelled_by
            req.updated_at = now
            if reason:
                prefix = f'{req.notes}\n' if req.notes else ''
                req.notes = f'{prefix}[CANCELLED by {cancelled_by}] {reason}'
            RadiologyService.log_action(
                'update', f'cancelled request {req.id}', user_id=cancelled_by
            )
            if not safe_commit(db.session, error_message='فشل إلغاء طلب الأشعة'):
                return False, {'error': 'Error cancelling radiology request'}
            return True, {'request_id': req.id, 'status': req.status}
        except Exception:
            logging.exception('Error cancelling radiology request')
            return False, {'error': 'Error cancelling radiology request'}

    @staticmethod
    @require_module('radiology')
    def amend_result(
        result_id: int,
        *,
        findings: str | None = None,
        impression: str | None = None,
        is_critical: bool | None = None,
        amended_by: int | None = None,
    ) -> tuple[bool, dict]:
        """Amend a radiology result, recording amendment audit fields + is_critical flag.

        ``is_critical`` is only written when the caller states it: a text-only
        amendment must not clear a critical flag.
        """
        from models.radiology_result import RadiologyResult

        try:
            result = (
                db.session.execute(
                    select(RadiologyResult).filter(
                        RadiologyResult.id == result_id,
                        RadiologyResult.tenant_id == g.tenant_id,
                    )
                )
                .scalars()
                .first()
            )
            if not result:
                return False, {'error': 'Radiology result not found'}
            now = datetime.now(UTC)
            if findings is not None:
                result.findings = findings
            if impression is not None:
                result.impression = impression
            if is_critical is not None:
                result.is_critical = bool(is_critical)
            result.amended_by = amended_by
            result.amended_at = now
            result.updated_at = now
            RadiologyService.log_action('update', f'amended result {result.id}', user_id=amended_by)
            if not safe_commit(db.session, error_message='فشل تعديل نتيجة الأشعة'):
                return False, {'error': 'Error amending radiology result'}
            return True, {'result_id': result.id, 'is_critical': result.is_critical}
        except Exception:
            logging.exception('Error amending radiology result')
            return False, {'error': 'Error amending radiology result'}

    # ==================== FILE UPLOADS ====================

    @staticmethod
    @require_module('radiology')
    def save_uploaded_files(files: list, result_id: int, payload: dict | None = None) -> list:
        from flask import current_app

        from models.file_management import FileUpload

        saved = []
        upload_root = current_app.config.get('UPLOAD_FOLDER') or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), '..', 'static', 'uploads'
        )
        target_dir = os.path.join(upload_root, 'radiology', str(result_id))
        os.makedirs(target_dir, exist_ok=True)
        for f in files:
            if not f or not getattr(f, 'filename', None):
                continue
            original_name = f.filename
            safe_name = secure_filename(original_name) or f'file_{secrets.token_hex(4)}'
            _, ext = os.path.splitext(safe_name)
            stored_name = (
                f'{datetime.now(UTC).strftime("%Y%m%d%H%M%S")}_{secrets.token_hex(8)}{ext.lower()}'
            )
            file_path = os.path.join(target_dir, stored_name)
            f.save(file_path)
            size = 0
            try:
                size = os.path.getsize(file_path)
            except Exception:
                size = 0
            fu = FileUpload(
                filename=stored_name,
                original_filename=original_name,
                file_path=file_path,
                file_size=(size or 1),
                file_type=(getattr(f, 'mimetype', None) or 'application/octet-stream'),
                file_extension=(ext.lower().lstrip('.') or 'bin'),
                description=(payload.get('file_description') if payload else None),
                related_entity_type='radiology_result',
                related_entity_id=result_id,
                uploaded_by=0,
            )
            db.session.add(fu)
            saved.append(fu)
        return saved

    # ==================== NOTIFICATION ====================

    @staticmethod
    @require_module('radiology')
    def notify_complete(req: Any, is_critical: bool = False) -> None:
        try:
            from services.notification_service import NotificationService

            doctor_id = req.requester.id if getattr(req, 'requester', None) else None
            if doctor_id:
                NotificationService.send_notification(
                    recipient_id=doctor_id,
                    title='نتيجة الأشعة جاهزة',
                    message=f'تم اعتماد تقرير الأشعة لطلب #{req.id}'
                    + (' (حرج)' if is_critical else ''),
                    notification_type=('warning' if is_critical else 'info'),
                    is_urgent=is_critical,
                )
                if is_critical:
                    NotificationService.send_notification(
                        recipient_role='reception',
                        title='نتيجة أشعة حرجة',
                        message=f'يوجد تقرير أشعة حرج لطلب #{req.id} للمريض #{req.patient_id}',
                        notification_type='warning',
                        is_urgent=True,
                    )
        except Exception:
            pass

    # ==================== AUDIT ====================

    @staticmethod
    @require_module('radiology')
    def log_action(action: str, details: str, user_id: int | None = None) -> None:
        from models.audit_trail import AuditTrail

        _allowed = {'create', 'update', 'delete', 'view', 'export', 'import', 'security'}
        try:
            log = AuditTrail(
                entity_type='radiology_test',
                entity_id=0,
                action=action if action in _allowed else 'update',
                description=f'[radiology] {action}: {details}'
                if details
                else f'[radiology] {action}',
                user_id=user_id,
                created_at=datetime.now(UTC),
            )
            db.session.add(log)
            safe_commit(db.session, error_message='فشل تسجيل إجراء الأشعة')
        except Exception:
            logging.exception('Error logging radiology action')

    # ==================== DASHBOARD ====================

    @staticmethod
    @require_module('radiology')
    def get_dashboard_stats() -> dict:
        from models.radiology_request import RadiologyRequest

        today = date.today()
        return {
            'today_requests': db.session.execute(
                select(func.count())
                .select_from(RadiologyRequest)
                .filter(db.func.date(RadiologyRequest.created_at) == today)
            ).scalar(),
            'pending': db.session.execute(
                select(func.count())
                .select_from(RadiologyRequest)
                .filter(RadiologyRequest.status.in_(['REQUESTED', 'IN_PROGRESS']))
            ).scalar(),
            'completed_today': db.session.execute(
                select(func.count())
                .select_from(RadiologyRequest)
                .filter(
                    RadiologyRequest.status == 'DONE',
                    db.func.date(RadiologyRequest.updated_at) == today,
                )
            ).scalar(),
        }


# Singleton
radiology_service = RadiologyService()
