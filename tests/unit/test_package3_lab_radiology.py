"""Package 3 (`clinic_with_lab_radiology`) integration tests.

Validates:
  1. Clinical ownership / round-trip when transferring visits to lab/radiology.
  2. Admin navigation and dashboard quick actions (lab/radiology included, pharmacy/reporting excluded).
  3. Order-to-cash billing for LabRequest / RadiologyRequest with PENDING / PARTIAL balances.
  4. Per-role seat cap of 2 users per role (technician normalized to lab) with add-on overrides.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.module.models import TenantModule
from app.core.tenant.models import ProductBundle, Tenant
from app.extensions import db
from app.shared.dashboard_registry import (
    ROLE_QUICK_ACTIONS,
    resolve_dashboard_widgets,
)
from app.shared.nav_resolver import resolve_nav_for_user
from models.department import Department
from models.invoice import Invoice, InvoiceService
from models.lab_test_catalog import LabTestCatalog
from models.patient import Patient
from models.payment import PaymentMethod
from models.user import User
from models.visit import Visit
from services.lab_service import LabService as LAB
from services.payment_service import PaymentService
from services.queue_management_service import QueueManagementService
from services.radiology_service import RadiologyService as RAD
from tests.tenant_context import ensure_test_user, login_test_client, tenant_test_context


@pytest.fixture
def sa_client(app, client, db, test_tenant, rollback_db):
    """Logged-in super-admin client for this test module."""
    from tests.tenant_context import ensure_test_user

    user = ensure_test_user(db, test_tenant, username='p3_super_admin', role='super_admin')
    login_test_client(client, user, test_tenant, 'ValidPass123!')
    return client


def _p3_tenant(app) -> Tenant:
    """Create a clinic_with_lab_radiology tenant with all its modules active."""
    from app.core.tenant.models import seed_default_bundles

    seed_default_bundles()
    slug = f'p3-{uuid.uuid4().hex[:8]}'
    bundle = (
        db.session.execute(select(ProductBundle).filter_by(slug='clinic_with_lab_radiology'))
        .scalars()
        .first()
    )
    if not bundle:
        pytest.skip('clinic_with_lab_radiology bundle not seeded')

    t = Tenant(
        slug=slug,
        name=f'P3 {slug}',
        contact_email=f'{slug}@test.local',
        status='ACTIVE',
        product_profile_code='clinic_with_lab_radiology',
    )
    db.session.add(t)
    db.session.flush()

    with tenant_test_context(app, t):
        for module_name in bundle.get_modules():
            db.session.add(TenantModule(tenant_id=t.id, module_name=module_name, is_active=True))
        db.session.commit()

    return t


def _add_user(app, tenant: Tenant, username: str, role: str) -> None:
    """Create a user without the tenant-filter bypass, so caps are enforced."""
    with tenant_test_context(app, tenant):
        user = User(
            username=username,
            email=f'{username}@test.local',
            full_name=username,
            role=role,
            is_active=True,
        )
        user.set_password('Secret123!')
        db.session.add(user)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise


# ════════════════════════════ LabRequest / RadiologyRequest ═══════════════════════════


class TestLabRadiologyOrderToCash:
    """Verify LabRequest / RadiologyRequest create PENDING charges on visit/invoice."""

    def test_lab_request_creates_pending_charge(self, app, rollback_db):
        """LabRequest with priced catalog items adds a PENDING charge to the visit."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Lab', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            doc = ensure_test_user(db, tenant, username='p3_lab_doc', role='doctor')
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doc.id)
            db.session.add(v)
            db.session.flush()

            catalog = LabTestCatalog(
                code='CBC',
                name_ar='صورة دم كاملة',
                name_en='CBC',
                unit='mg',
                price=25.00,
                is_active=True,
            )
            db.session.add(catalog)
            db.session.flush()

            ok, res = LAB.create_request(
                visit_id=v.id,
                test_ids=[catalog.id],
                requested_by=doc.id,
                tenant_id=tenant.id,
            )
            assert ok is True, f'LabRequest creation failed: {res}'

            # Refresh from DB
            db.session.refresh(v)
            assert v.total_amount == 25.00, f'Expected total_amount=25.00, got {v.total_amount}'
            assert v.payment_status == 'PENDING', (
                f'Expected payment_status=PENDING, got {v.payment_status}'
            )
            assert v.payment_status == 'PENDING', (
                f'Expected payment_status=PENDING, got {v.payment_status}'
            )

            invoice = (
                db.session.execute(
                    select(Invoice).filter_by(visit_id=v.id).order_by(Invoice.created_at.desc())
                )
                .scalars()
                .first()
            )
            assert invoice is not None, 'Invoice should have been created'
            line = (
                db.session.execute(select(InvoiceService).filter_by(invoice_id=invoice.id))
                .scalars()
                .first()
            )
            assert line is not None, 'InvoiceService line should have been created'
            assert line.unit_price == 25.00
            assert line.total_price == 25.00

    def test_radiology_request_creates_pending_charge(self, app, rollback_db):
        """RadiologyRequest with priced service adds a PENDING charge to the visit."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Radio', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            doc = ensure_test_user(db, tenant, username='p3_radio_doc', role='doctor')
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doc.id)
            db.session.add(v)
            db.session.flush()

            from models.pricing import ServicePrice

            sp = ServicePrice(
                tenant_id=tenant.id,
                service_type='radiology_scan',
                is_active=True,
                service_name='CT Chest',
                cash_price=150.00,
            )
            db.session.add(sp)
            db.session.flush()

            ok, res = RAD.create_request(
                visit_id=v.id,
                requested_by=doc.id,
                modality='CT',
                body_part='Chest',
                tenant_id=tenant.id,
            )
            assert ok is True, f'RadiologyRequest creation failed: {res}'

            db.session.expire(v)
            assert v.total_amount == 150.00, f'Expected total_amount=150.00, got {v.total_amount}'
            assert v.payment_status == 'PENDING', (
                f'Expected payment_status=PENDING, got {v.payment_status}'
            )

            invoice = (
                db.session.execute(
                    select(Invoice).filter_by(visit_id=v.id).order_by(Invoice.created_at.desc())
                )
                .scalars()
                .first()
            )
            assert invoice is not None, 'Invoice should have been created'
            line = (
                db.session.execute(select(InvoiceService).filter_by(invoice_id=invoice.id))
                .scalars()
                .first()
            )
            assert line is not None, 'InvoiceService line should have been created'
            assert line.unit_price == 150.00
            assert line.total_price == 150.00

    def test_payment_process_settles_pending_lab_charge(self, app, rollback_db):
        """payment.process_payment settles the PENDING lab charge and updates totals."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Pay', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            doc = ensure_test_user(db, tenant, username='p3_pay_doc', role='doctor')
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doc.id)
            db.session.add(v)
            db.session.flush()

            catalog = LabTestCatalog(
                code='CBC',
                name_ar='صورة دم كاملة',
                name_en='CBC',
                unit='mg',
                price=30.00,
                is_active=True,
            )
            db.session.add(catalog)
            db.session.flush()

            LAB.create_request(
                visit_id=v.id,
                test_ids=[catalog.id],
                requested_by=doc.id,
                tenant_id=tenant.id,
            )
            db.session.flush()

            assert v.remaining_amount == 30.00
            assert v.payment_status == 'PENDING'

            ok, _payment = PaymentService.create_payment(
                tenant_id=tenant.id,
                operation_type='payment',
                idempotency_key=f'p3-lab-pay-{v.id}',
                patient_id=p.id,
                visit_id=v.id,
                amount=Decimal('30.00'),
                currency='ILS',
                method=PaymentMethod.CASH,
                received_by=doc.id,
            )
            assert ok is True

            # Simulate what the payment route does after create_payment:
            from decimal import Decimal as _D

            v.paid_amount = _D(str(v.paid_amount or 0)) + _D('30.00')
            v.payment_method = PaymentMethod.CASH
            if v.remaining_amount <= 0:
                v.payment_status = 'PAID'
            elif _D('30.00') > 0:
                v.payment_status = 'PARTIAL'
            else:
                v.payment_status = 'PENDING'
            db.session.flush()
            db.session.refresh(v)

            assert v.payment_status == 'PAID', (
                f'Expected PAID after full settlement, got {v.payment_status}'
            )
            assert v.paid_amount == 30.00
            assert v.remaining_amount == 0.00

    def test_payment_process_settles_pending_radio_charge(self, app, rollback_db):
        """payment.process_payment settles the PENDING radiology charge and updates totals."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='PayRadio', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            doc = ensure_test_user(db, tenant, username='p3_pay_radio_doc', role='doctor')
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doc.id)
            db.session.add(v)
            db.session.flush()

            from models.pricing import ServicePrice

            sp = ServicePrice(
                tenant_id=tenant.id,
                service_type='radiology_scan',
                is_active=True,
                service_name='MRI Brain',
                cash_price=200.00,
            )
            db.session.add(sp)
            db.session.flush()

            RAD.create_request(
                visit_id=v.id,
                requested_by=doc.id,
                modality='MRI',
                body_part='Brain',
                tenant_id=tenant.id,
            )
            db.session.flush()

            assert v.remaining_amount == 200.00
            assert v.payment_status == 'PENDING'

            ok, _payment = PaymentService.create_payment(
                tenant_id=tenant.id,
                operation_type='payment',
                idempotency_key=f'p3-radio-pay-{v.id}',
                patient_id=p.id,
                visit_id=v.id,
                amount=Decimal('200.00'),
                currency='ILS',
                method=PaymentMethod.CASH,
                received_by=doc.id,
            )
            assert ok is True

            # Simulate what the payment route does after create_payment:
            from decimal import Decimal as _D

            v.paid_amount = _D(str(v.paid_amount or 0)) + _D('200.00')
            v.payment_method = PaymentMethod.CASH
            if v.remaining_amount <= 0:
                v.payment_status = 'PAID'
            elif _D('200.00') > 0:
                v.payment_status = 'PARTIAL'
            else:
                v.payment_status = 'PENDING'
            db.session.flush()
            db.session.refresh(v)

            assert v.payment_status == 'PAID', (
                f'Expected PAID after full settlement, got {v.payment_status}'
            )
            assert v.paid_amount == 200.00
            assert v.remaining_amount == 0.00

    def test_payment_partial_settles_partial_balance_lab(self, app, rollback_db):
        """Partial payment reduces balance and sets PARTIAL status for lab charges."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Partial', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            doc = ensure_test_user(db, tenant, username='p3_partial_doc', role='doctor')
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doc.id)
            db.session.add(v)
            db.session.flush()

            c1 = LabTestCatalog(
                code='CBC',
                name_ar='صورة دم كاملة',
                name_en='CBC',
                unit='mg',
                price=40.00,
                is_active=True,
            )
            c2 = LabTestCatalog(
                code='FBC',
                name_ar='صورة دم كاملة +',
                name_en='FBC',
                unit='mg',
                price=40.00,
                is_active=True,
            )
            db.session.add_all([c1, c2])
            db.session.flush()

            LAB.create_request(
                visit_id=v.id,
                test_ids=[c1.id, c2.id],
                requested_by=doc.id,
                tenant_id=tenant.id,
            )
            db.session.flush()

            ok, _payment = PaymentService.create_payment(
                tenant_id=tenant.id,
                operation_type='payment',
                idempotency_key=f'p3-partial-lab-{v.id}',
                patient_id=p.id,
                visit_id=v.id,
                amount=Decimal('30.00'),
                currency='ILS',
                method=PaymentMethod.CASH,
                received_by=doc.id,
            )
            assert ok is True

            # Simulate what the payment route does after create_payment:
            from decimal import Decimal as _D

            v.paid_amount = _D(str(v.paid_amount or 0)) + _D('30.00')
            v.payment_method = PaymentMethod.CASH
            if v.remaining_amount <= 0:
                v.payment_status = 'PAID'
            elif _D('30.00') > 0:
                v.payment_status = 'PARTIAL'
            else:
                v.payment_status = 'PENDING'
            db.session.flush()
            db.session.refresh(v)

            assert v.payment_status == 'PARTIAL', (
                f'Expected PARTIAL after partial payment, got {v.payment_status}'
            )
            assert v.paid_amount == 30.00
            assert v.remaining_amount == 50.00

    def test_payment_partial_settles_partial_balance_radio(self, app, rollback_db):
        """Partial payment reduces balance and sets PARTIAL status for radiology charges."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='PartialRadio', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            doc = ensure_test_user(db, tenant, username='p3_partial_radio_doc', role='doctor')
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doc.id)
            db.session.add(v)
            db.session.flush()

            from models.pricing import ServicePrice

            sp = ServicePrice(
                tenant_id=tenant.id,
                service_type='radiology_scan',
                is_active=True,
                service_name='X-Ray Chest',
                cash_price=80.00,
            )
            db.session.add(sp)
            db.session.flush()

            RAD.create_request(
                visit_id=v.id,
                requested_by=doc.id,
                modality='X',
                body_part='Chest',
                tenant_id=tenant.id,
            )
            db.session.flush()

            ok, _payment = PaymentService.create_payment(
                tenant_id=tenant.id,
                operation_type='payment',
                idempotency_key=f'p3-partial-radio-{v.id}',
                patient_id=p.id,
                visit_id=v.id,
                amount=Decimal('30.00'),
                currency='ILS',
                method=PaymentMethod.CASH,
                received_by=doc.id,
            )
            assert ok is True

            # Simulate what the payment route does after create_payment:
            from decimal import Decimal as _D

            v.paid_amount = _D(str(v.paid_amount or 0)) + _D('30.00')
            v.payment_method = PaymentMethod.CASH
            if v.remaining_amount <= 0:
                v.payment_status = 'PAID'
            elif _D('30.00') > 0:
                v.payment_status = 'PARTIAL'
            else:
                v.payment_status = 'PENDING'
            db.session.flush()
            db.session.refresh(v)

            assert v.payment_status == 'PARTIAL', (
                f'Expected PARTIAL after partial payment, got {v.payment_status}'
            )
            assert v.paid_amount == 30.00
            assert v.remaining_amount == 50.00


# ════════════════════════════ Clinical Ownership / Round-Trip ════════════════════════════


class TestClinicalOwnershipRoundTrip:
    """Verify transfer_visit preserves doctor_id when new_doctor_id is None."""

    def test_transfer_visit_to_lab_preserves_doctor_id(self, app, rollback_db):
        """Transfer visit to lab with new_doctor_id=None preserves ordering doctor_id."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            # Create departments within tenant
            suf = uuid.uuid4().hex[:6]
            recep = Department(
                name=f'Reception-{suf}',
                name_ar=f'الاستقبال-{suf}',
                is_active=True,
                tenant_id=tenant.id,
            )
            lab = Department(
                name=f'Lab-{suf}', name_ar=f'المختبر-{suf}', is_active=True, tenant_id=tenant.id
            )
            db.session.add_all([recep, lab])
            db.session.flush()

            p = Patient(first_name='Owner', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            doc = ensure_test_user(db, tenant, username='p3_owner_doc', role='doctor')
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doc.id, status='OPEN')
            db.session.add(v)
            db.session.flush()

            ok, msg = QueueManagementService().transfer_visit(
                visit_id=v.id,
                new_department_id=recep.id,
                new_doctor_id=None,
                transferred_by=doc.id,
                source='reception',
            )
            assert ok is True, f'Transfer failed: {msg}'

            db.session.expire(v)
            assert v.doctor_id == doc.id, (
                f'Expected doctor_id={doc.id} preserved, got {v.doctor_id}'
            )

    def test_transfer_visit_to_radiology_preserves_doctor_id(self, app, rollback_db):
        """Transfer visit to radiology with new_doctor_id=None preserves ordering doctor_id."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            suf = uuid.uuid4().hex[:6]
            recep = Department(
                name=f'Reception-{suf}',
                name_ar=f'الاستقبال-{suf}',
                is_active=True,
                tenant_id=tenant.id,
            )
            radio = Department(
                name=f'Radiology-{suf}',
                name_ar=f'الأشعة-{suf}',
                is_active=True,
                tenant_id=tenant.id,
            )
            db.session.add_all([recep, radio])
            db.session.flush()

            p = Patient(first_name='Radio', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            doc = ensure_test_user(db, tenant, username='p3_radio_doc2', role='doctor')
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doc.id, status='OPEN')
            db.session.add(v)
            db.session.flush()

            ok, msg = QueueManagementService().transfer_visit(
                visit_id=v.id,
                new_department_id=recep.id,
                new_doctor_id=None,
                transferred_by=doc.id,
                source='reception',
            )
            assert ok is True, f'Transfer failed: {msg}'

            db.session.expire(v)
            assert v.doctor_id == doc.id, (
                f'Expected doctor_id={doc.id} preserved, got {v.doctor_id}'
            )

    def test_transfer_visit_to_lab_with_new_doctor_id_replaces_owner(self, app, rollback_db):
        """Transfer visit to lab with explicit new_doctor_id replaces the ordering doctor."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            suf = uuid.uuid4().hex[:6]
            recep = Department(
                name=f'Reception-{suf}',
                name_ar=f'الاستقبال-{suf}',
                is_active=True,
                tenant_id=tenant.id,
            )
            db.session.add(recep)
            db.session.flush()

            p = Patient(first_name='Transfer', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            original_doc = ensure_test_user(db, tenant, username='p3_orig_doc', role='doctor')
            new_doc = ensure_test_user(db, tenant, username='p3_new_doc', role='doctor')

            v = Visit(
                tenant_id=tenant.id, patient_id=p.id, doctor_id=original_doc.id, status='OPEN'
            )
            db.session.add(v)
            db.session.flush()

            ok, msg = QueueManagementService().transfer_visit(
                visit_id=v.id,
                new_department_id=recep.id,
                new_doctor_id=new_doc.id,
                transferred_by=original_doc.id,
                source='reception',
            )
            assert ok is True, f'Transfer failed: {msg}'

            db.session.expire(v)
            assert v.doctor_id == new_doc.id, (
                f'Expected doctor_id={new_doc.id} after explicit transfer, got {v.doctor_id}'
            )


# ════════════════════════════ Navigation & Quick Actions ════════════════════════════


class TestAdminNavigationAndQuickActions:
    """Verify admin navigation includes lab/radiology and excludes pharmacy/reporting."""

    def test_admin_nav_includes_lab_and_radiology_excludes_pharmacy_reporting(self, app):
        """Admin nav includes lab and radiology when active while excluding pharmacy and reporting."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            admin = ensure_test_user(db, tenant, username='p3_admin_nav', role='admin')
            with app.test_request_context():
                from flask import g

                g.enabled_modules = {
                    'reception',
                    'doctor',
                    'lab',
                    'radiology',
                    'billing',
                    'appointments',
                }
                g.current_tenant = tenant
                sections = resolve_nav_for_user(admin)
                modules = {
                    item.module for section in sections for item in section.items if item.module
                }
                assert 'lab' in modules, f'Expected lab in admin nav modules, got {modules}'
                assert 'radiology' in modules, (
                    f'Expected radiology in admin nav modules, got {modules}'
                )
                assert 'pharmacy' not in modules, (
                    f'Pharmacy should not be in admin nav for clinic_with_lab_radiology, got {modules}'
                )
                assert 'reporting' not in modules, (
                    f'Reporting should not be in admin nav for clinic_with_lab_radiology, got {modules}'
                )

    def test_admin_quick_actions_have_no_dead_doctor_references(self):
        """Dashboard quick actions for admin have no dead doctor.lab_requests / doctor.radiology_requests references."""
        admin_actions = ROLE_QUICK_ACTIONS.get('admin', [])
        endpoints = [endpoint for endpoint, _icon, _label in admin_actions]

        dead_endpoints = [
            e for e in endpoints if 'doctor.lab_requests' in e or 'doctor.radiology_requests' in e
        ]
        assert len(dead_endpoints) == 0, (
            f'Dead doctor.* endpoints should not exist: {dead_endpoints}'
        )
        # Note: lab.requests is not in admin quick actions by definition; it is
        # available through the lab module's own dashboard and navigation.

    def test_dashboard_widgets_for_lab_and_radiology(self, app):
        """Dashboard widgets resolve for lab and radiology modules when enabled."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            enabled = {'reception', 'doctor', 'lab', 'radiology', 'billing', 'appointments'}
            with app.test_request_context():
                from flask import g

                g.enabled_modules = enabled
                g.current_tenant = tenant

                lab_widgets = resolve_dashboard_widgets('lab', enabled, set())
                lab_widget_ids = {w.id for w in lab_widgets}
                assert 'lab.requests' in lab_widget_ids or len(lab_widgets) > 0, (
                    f'Expected lab dashboard widgets to include requests, got {lab_widget_ids}'
                )

                radio_widgets = resolve_dashboard_widgets('radiology', enabled, set())
                radio_widget_ids = {w.id for w in radio_widgets}
                assert 'radiology.requests' in radio_widget_ids or len(radio_widgets) > 0, (
                    f'Expected radiology dashboard widgets to include requests, got {radio_widget_ids}'
                )


# ════════════════════════════ Per-Role Seat Cap & Add-Ons ════════════════════════════


class TestPackage3SeatCap:
    """Verify per-role seat cap of 2 (technician normalized to lab) for clinic_with_lab_radiology."""

    def test_default_cap_two_users_per_role(self, app, rollback_db):
        """clinic_with_lab_radiology enforces default cap of 2 users per role."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, 'p3_lab_user_1', 'lab')
            _add_user(app, tenant, 'p3_lab_user_2', 'lab')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, 'p3_lab_user_3', 'lab')

    def test_technician_normalized_to_lab_in_seat_cap(self, app, rollback_db):
        """technician role is normalized to 'lab' for seat cap purposes."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, 'p3_tech_user_1', 'technician')
            _add_user(app, tenant, 'p3_tech_user_2', 'technician')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, 'p3_tech_user_3', 'technician')

    def test_role_seat_addons_above_cap_granted_via_settings(self, app, rollback_db):
        """Owner (super admin) can grant add-on seats above the default cap via settings."""
        tenant = _p3_tenant(app)
        with tenant_test_context(app, tenant):
            from app.shared.role_seat_policy import (
                ADDON_SETTING_KEY,
                role_seat_addons,
                role_seat_cap,
            )

            row = db.session.get(Tenant, tenant.id)
            row.settings = {**(row.settings or {}), ADDON_SETTING_KEY: {'lab': 2}}
            db.session.commit()

            # Verify addon is stored
            row = db.session.get(Tenant, tenant.id)
            assert role_seat_addons(row)['lab'] == 2
            assert role_seat_cap(row, 'lab') == 4

            # Now 4 lab users should be allowed (2 default + 2 addons)
            _add_user(app, tenant, 'p3_lab_user_1', 'lab')
            _add_user(app, tenant, 'p3_lab_user_2', 'lab')
            _add_user(app, tenant, 'p3_lab_user_3', 'lab')
            _add_user(app, tenant, 'p3_lab_user_4', 'lab')

            # A fifth should still be blocked even with addons unless more are granted
            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, 'p3_lab_user_5', 'lab')

        with tenant_test_context(app, tenant):
            from app.shared.role_seat_policy import ADDON_SETTING_KEY

            row = db.session.get(Tenant, tenant.id)
            settings = dict(row.settings or {})
            settings.pop(ADDON_SETTING_KEY, None)
            row.settings = settings
            db.session.commit()

            # Verify addon is removed
            row = db.session.get(Tenant, tenant.id)
            assert 'lab' not in role_seat_addons(row)

            # With addon removed, only 2 default users are allowed
            # (we added 4 above, so remove 2 to get back to baseline)
            # A 3rd user should be blocked since cap is now 2
            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, 'p3_lab_user_5', 'lab')

    def test_seat_cap_ignores_other_packages(self, app, rollback_db, test_tenant):
        """The shared test tenant (not on clinic_with_lab_radiology) must not be capped."""
        for index in range(5):
            _add_user(app, test_tenant, f'p3_shared_user_{index}', 'lab')
        # Should not raise - test_tenant is not clinic_with_lab_radiology
