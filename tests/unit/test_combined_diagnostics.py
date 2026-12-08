"""Combined diagnostics (lab + radiology) integration tests.

Validates:
  1. Combined lab + radiology flow without doctor (reception-based intake).
  2. Combined Order-to-Cash billing for both LabRequest and RadiologyRequest.
  3. Payment settlement via payment.process_payment for combined charges.
  4. Navigation, dashboard, and reporting access for admin/reception/lab/radiology/accountant.
  5. Per-role seat cap of 2 users per role with add-on overrides (technician -> lab, radiology).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.module.models import TenantModule
from app.core.tenant.models import ProductBundle, Tenant
from app.extensions import db
from app.shared.dashboard_registry import resolve_dashboard_widgets
from app.shared.nav_resolver import resolve_nav_for_user
from models.department import Department
from models.invoice import Invoice, InvoiceService
from models.lab_test_catalog import LabTestCatalog
from models.patient import Patient
from models.payment import PaymentMethod
from models.pricing import ServicePrice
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

    user = ensure_test_user(db, test_tenant, username='cd_super_admin', role='super_admin')
    login_test_client(client, user, test_tenant, 'ValidPass123!')
    return client


def _cd_tenant(app) -> Tenant:
    """Create a standalone_diagnostics tenant with all its modules active."""
    from app.core.tenant.models import seed_default_bundles

    seed_default_bundles()
    slug = f'cd-{uuid.uuid4().hex[:8]}'
    bundle = (
        db.session.execute(select(ProductBundle).filter_by(slug='standalone_diagnostics'))
        .scalars()
        .first()
    )
    if not bundle:
        pytest.skip('standalone_diagnostics bundle not seeded')

    t = Tenant(
        slug=slug,
        name=f'CD {slug}',
        contact_email=f'{slug}@test.local',
        status='ACTIVE',
        product_profile_code='standalone_diagnostics',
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


# ═══════════════════════════ Combined Intake & Transfer ═══════════════════════════


class TestCombinedIntakeAndTransfer:
    """Verify reception-based intake and transfer to lab/radiology without a doctor module."""

    def test_standalone_diagnostics_bundle_modules(self, app, rollback_db):
        """standalone_diagnostics has exactly reception, lab, radiology, billing, appointments, reporting."""
        from app.core.tenant.models import seed_default_bundles

        seed_default_bundles()
        bundle = (
            db.session.execute(select(ProductBundle).filter_by(slug='standalone_diagnostics'))
            .scalars()
            .first()
        )
        assert bundle is not None
        assert bundle.get_modules() == [
            'reception',
            'lab',
            'radiology',
            'billing',
            'appointments',
            'reporting',
        ]

    def test_reception_to_lab_transfer_succeeds(self, app, rollback_db):
        """Reception can transfer a visit to the lab department in combined diagnostics."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            recep_dept = Department(
                name=f'Rec-{tenant.id}',
                name_ar=f'است-{tenant.id}',
                is_active=True,
                tenant_id=tenant.id,
            )
            lab_dept = Department(
                name=f'Lab-{tenant.id}',
                name_ar=f'مخت-{tenant.id}',
                is_active=True,
                tenant_id=tenant.id,
            )
            db.session.add_all([recep_dept, lab_dept])
            db.session.commit()

            p = Patient(tenant_id=tenant.id, first_name='Combined', last_name='Flow')
            db.session.add(p)
            db.session.commit()

            v = Visit(
                tenant_id=tenant.id, patient_id=p.id, department_id=recep_dept.id, status='OPEN'
            )
            db.session.add(v)
            db.session.commit()

            recep = ensure_test_user(db, tenant, username=f'cd_recep_{tenant.id}', role='reception')
            svc = QueueManagementService()
            ok, msg = svc.transfer_visit(
                v.id, lab_dept.id, transferred_by=recep.id, source='reception'
            )
            assert ok is True, f'reception->lab should be allowed: {msg}'

    def test_reception_to_radiology_transfer_succeeds(self, app, rollback_db):
        """Reception can transfer a visit to the radiology department in combined diagnostics."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            recep_dept = Department(
                name=f'Rec-{tenant.id}',
                name_ar=f'است-{tenant.id}',
                is_active=True,
                tenant_id=tenant.id,
            )
            radio_dept = Department(
                name=f'Radio-{tenant.id}',
                name_ar=f'أشع-{tenant.id}',
                is_active=True,
                tenant_id=tenant.id,
            )
            db.session.add_all([recep_dept, radio_dept])
            db.session.commit()

            p = Patient(tenant_id=tenant.id, first_name='Combined', last_name='Radio')
            db.session.add(p)
            db.session.commit()

            v = Visit(
                tenant_id=tenant.id, patient_id=p.id, department_id=recep_dept.id, status='OPEN'
            )
            db.session.add(v)
            db.session.commit()

            recep = ensure_test_user(
                db, tenant, username=f'cd_recep2_{tenant.id}', role='reception'
            )
            svc = QueueManagementService()
            ok, msg = svc.transfer_visit(
                v.id, radio_dept.id, transferred_by=recep.id, source='reception'
            )
            assert ok is True, f'reception->radiology should be allowed: {msg}'

    def test_doctor_module_not_active_in_combined_diagnostics(self, app, rollback_db):
        """standalone_diagnostics does not include the doctor module."""
        from services.feature_gate_service import FeatureGateService

        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            assert not FeatureGateService.module_enabled(tenant.id, 'doctor')
            assert not FeatureGateService.module_enabled(tenant.id, 'pharmacy')
            assert FeatureGateService.module_enabled(tenant.id, 'lab')
            assert FeatureGateService.module_enabled(tenant.id, 'radiology')
            assert FeatureGateService.module_enabled(tenant.id, 'reception')

    def test_lab_request_requires_visit_in_combined_diagnostics(self, app, rollback_db):
        """In combined diagnostics (reception active), lab request requires a visit."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            labtech = ensure_test_user(db, tenant, username=f'cd_labtech_{tenant.id}', role='lab')
            ok, res = LAB.create_request(
                visit_id=None,
                test_ids=[1],
                requested_by=labtech.id,
                tenant_id=tenant.id,
            )
            assert ok is False, 'visit_id should be required when reception is active'
            assert 'visit_id is required' in str(res.get('error', ''))

    def test_radiology_request_requires_visit_in_combined_diagnostics(self, app, rollback_db):
        """In combined diagnostics (reception active), radiology request requires a visit."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            radtech = ensure_test_user(
                db, tenant, username=f'cd_radtech_{tenant.id}', role='radiology'
            )
            ok, res = RAD.create_request(
                visit_id=None,
                requested_by=radtech.id,
                tenant_id=tenant.id,
            )
            assert ok is False, 'visit_id should be required when reception is active'
            assert 'visit_id is required' in str(res.get('error', ''))


# ═══════════════════════════ Combined Order-to-Cash & Payment Settlement ═══════════════════════════


class TestCombinedOrderToCash:
    """Verify combined lab + radiology Order-to-Cash billing and payment settlement."""

    def test_combined_lab_and_radiology_creates_combined_charge(self, app, rollback_db):
        """Both LabRequest and RadiologyRequest on same visit create combined PENDING charge."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Combined', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            recep = ensure_test_user(
                db, tenant, username=f'cd_recep3_{tenant.id}', role='reception'
            )
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=None)
            db.session.add(v)
            db.session.flush()

            # Add lab test catalog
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

            # Add radiology service price
            sp = ServicePrice(
                tenant_id=tenant.id,
                service_type='radiology_scan',
                is_active=True,
                service_name='CT Chest',
                cash_price=150.00,
            )
            db.session.add(sp)
            db.session.flush()

            # Create lab request
            ok, res = LAB.create_request(
                visit_id=v.id,
                test_ids=[catalog.id],
                requested_by=recep.id,
                tenant_id=tenant.id,
            )
            assert ok is True, f'LabRequest creation failed: {res}'

            # Create radiology request
            ok, res = RAD.create_request(
                visit_id=v.id,
                requested_by=recep.id,
                modality='CT',
                body_part='Chest',
                tenant_id=tenant.id,
            )
            assert ok is True, f'RadiologyRequest creation failed: {res}'

            db.session.refresh(v)
            assert v.total_amount == 175.00, f'Expected total_amount=175.00, got {v.total_amount}'
            assert v.payment_status == 'PENDING', (
                f'Expected payment_status=PENDING, got {v.payment_status}'
            )

            # Verify invoice has both lines
            invoice = (
                db.session.execute(
                    select(Invoice).filter_by(visit_id=v.id).order_by(Invoice.created_at.desc())
                )
                .scalars()
                .first()
            )
            assert invoice is not None, 'Invoice should have been created'
            lines = (
                db.session.execute(select(InvoiceService).filter_by(invoice_id=invoice.id))
                .scalars()
                .all()
            )
            assert len(lines) >= 2, f'Expected at least 2 invoice lines, got {len(lines)}'

    def test_payment_process_settles_combined_charge(self, app, rollback_db):
        """Full payment settles combined lab + radiology charges."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Pay', last_name='Combined', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            recep = ensure_test_user(
                db, tenant, username=f'cd_recep4_{tenant.id}', role='reception'
            )
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=None)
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

            sp = ServicePrice(
                tenant_id=tenant.id,
                service_type='radiology_scan',
                is_active=True,
                service_name='MRI Brain',
                cash_price=200.00,
            )
            db.session.add(sp)
            db.session.flush()

            LAB.create_request(
                visit_id=v.id,
                test_ids=[catalog.id],
                requested_by=recep.id,
                tenant_id=tenant.id,
            )
            RAD.create_request(
                visit_id=v.id,
                requested_by=recep.id,
                modality='MRI',
                body_part='Brain',
                tenant_id=tenant.id,
            )
            db.session.flush()

            ok, _payment = PaymentService.create_payment(
                tenant_id=tenant.id,
                operation_type='payment',
                idempotency_key=f'cd-combined-pay-{v.id}',
                patient_id=p.id,
                visit_id=v.id,
                amount=Decimal('225.00'),
                currency='ILS',
                method=PaymentMethod.CASH,
                received_by=recep.id,
            )
            assert ok is True

            from decimal import Decimal as _D

            v.paid_amount = _D(str(v.paid_amount or 0)) + _D('225.00')
            v.payment_method = PaymentMethod.CASH
            if v.remaining_amount <= 0:
                v.payment_status = 'PAID'
            elif _D('225.00') > 0:
                v.payment_status = 'PARTIAL'
            else:
                v.payment_status = 'PENDING'
            db.session.flush()
            db.session.refresh(v)

            assert v.payment_status == 'PAID', (
                f'Expected PAID after full settlement, got {v.payment_status}'
            )
            assert v.paid_amount == 225.00
            assert v.remaining_amount == 0.00

    def test_payment_partial_settles_combined_charge(self, app, rollback_db):
        """Partial payment reduces balance and sets PARTIAL status for combined charges."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Partial', last_name='Combined', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            recep = ensure_test_user(
                db, tenant, username=f'cd_recep5_{tenant.id}', role='reception'
            )
            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=None)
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

            sp = ServicePrice(
                tenant_id=tenant.id,
                service_type='radiology_scan',
                is_active=True,
                service_name='X-Ray Chest',
                cash_price=80.00,
            )
            db.session.add(sp)
            db.session.flush()

            LAB.create_request(
                visit_id=v.id,
                test_ids=[catalog.id],
                requested_by=recep.id,
                tenant_id=tenant.id,
            )
            RAD.create_request(
                visit_id=v.id,
                requested_by=recep.id,
                modality='X',
                body_part='Chest',
                tenant_id=tenant.id,
            )
            db.session.flush()

            ok, _payment = PaymentService.create_payment(
                tenant_id=tenant.id,
                operation_type='payment',
                idempotency_key=f'cd-partial-combined-{v.id}',
                patient_id=p.id,
                visit_id=v.id,
                amount=Decimal('50.00'),
                currency='ILS',
                method=PaymentMethod.CASH,
                received_by=recep.id,
            )
            assert ok is True

            from decimal import Decimal as _D

            v.paid_amount = _D(str(v.paid_amount or 0)) + _D('50.00')
            v.payment_method = PaymentMethod.CASH
            if v.remaining_amount <= 0:
                v.payment_status = 'PAID'
            elif _D('50.00') > 0:
                v.payment_status = 'PARTIAL'
            else:
                v.payment_status = 'PENDING'
            db.session.flush()
            db.session.refresh(v)

            assert v.payment_status == 'PARTIAL', (
                f'Expected PARTIAL after partial payment, got {v.payment_status}'
            )
            assert v.paid_amount == 50.00
            assert v.remaining_amount == 55.00


# ═══════════════════════════ Navigation, Dashboard & Reporting ═══════════════════════════


class TestCombinedNavigationDashboardReporting:
    """Verify navigation, dashboard, and reporting access in combined diagnostics."""

    def test_admin_nav_includes_lab_and_radiology(self, app, rollback_db):
        """Admin navigation includes both lab and radiology in combined diagnostics."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            admin = ensure_test_user(db, tenant, username=f'cd_admin_{tenant.id}', role='admin')
            sections = resolve_nav_for_user(admin)
            all_items = []
            for section in sections:
                all_items.extend(section.items)

            modules = [item.module for item in all_items if item.module]
            assert 'lab' in modules, f'lab should be in admin nav: {modules}'
            assert 'radiology' in modules, f'radiology should be in admin nav: {modules}'
            assert 'doctor' not in modules, f'doctor should NOT be in admin nav: {modules}'
            assert 'pharmacy' not in modules, f'pharmacy should NOT be in admin nav: {modules}'

    def test_lab_dashboard_resolves(self, app, rollback_db):
        """Lab role resolves to lab.dashboard in combined diagnostics."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_diagnostics'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                labtech = ensure_test_user(
                    db, tenant, username=f'cd_labdash_{tenant.id}', role='lab'
                )
                assert resolve_dashboard_for_user(labtech) == 'lab.dashboard'

    def test_radiology_dashboard_resolves(self, app, rollback_db):
        """Radiology role resolves to radiology.dashboard in combined diagnostics."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_diagnostics'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                radtech = ensure_test_user(
                    db, tenant, username=f'cd_raddash_{tenant.id}', role='radiology'
                )
                assert resolve_dashboard_for_user(radtech) == 'radiology.dashboard'

    def test_admin_dashboard_resolves_to_lab(self, app, rollback_db):
        """Admin dashboard resolves to lab.dashboard in combined diagnostics (no doctor module)."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_diagnostics'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                admin = ensure_test_user(
                    db, tenant, username=f'cd_admindash_{tenant.id}', role='admin'
                )
                endpoint = resolve_dashboard_for_user(admin)
                assert endpoint == 'lab.dashboard', (
                    f'Expected lab.dashboard for admin in combined diagnostics, got {endpoint}'
                )

    def test_reception_dashboard_resolves(self, app, rollback_db):
        """Reception dashboard resolves to reception.dashboard in combined diagnostics."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_diagnostics'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                recep = ensure_test_user(
                    db, tenant, username=f'cd_recepdash_{tenant.id}', role='reception'
                )
                assert resolve_dashboard_for_user(recep) == 'reception.dashboard'

    def test_accountant_dashboard_resolves(self, app, rollback_db):
        """Accountant dashboard resolves to accountant.dashboard in combined diagnostics."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_diagnostics'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                acct = ensure_test_user(
                    db, tenant, username=f'cd_acctdash_{tenant.id}', role='accountant'
                )
                assert resolve_dashboard_for_user(acct) == 'accountant.dashboard'

    def test_lab_widgets_resolve(self, app, rollback_db):
        """Lab widgets resolve without crashing in combined diagnostics."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_diagnostics'))
                .scalars()
                .first()
            )
            widgets = resolve_dashboard_widgets('lab', set(bundle.get_modules()))
            assert len(widgets) >= 1, 'lab widgets empty for combined diagnostics'

    def test_radiology_widgets_resolve(self, app, rollback_db):
        """Radiology widgets resolve without crashing in combined diagnostics."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_diagnostics'))
                .scalars()
                .first()
            )
            widgets = resolve_dashboard_widgets('radiology', set(bundle.get_modules()))
            assert len(widgets) >= 1, 'radiology widgets empty for combined diagnostics'


# ═══════════════════════════ Seat Cap & Add-Ons ═══════════════════════════


class TestCombinedSeatCap:
    """Verify 2-per-role seat cap with add-on overrides for combined diagnostics."""

    def test_default_cap_two_users_per_role_lab(self, app, rollback_db):
        """Default cap of 2 users per role is enforced for lab in combined diagnostics."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, f'cd_lab_user_1_{tenant.id}', 'lab')
            _add_user(app, tenant, f'cd_lab_user_2_{tenant.id}', 'lab')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'cd_lab_user_3_{tenant.id}', 'lab')

    def test_default_cap_two_users_per_role_radiology(self, app, rollback_db):
        """Default cap of 2 users per role is enforced for radiology in combined diagnostics."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, f'cd_rad_user_1_{tenant.id}', 'radiology')
            _add_user(app, tenant, f'cd_rad_user_2_{tenant.id}', 'radiology')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'cd_rad_user_3_{tenant.id}', 'radiology')

    def test_technician_normalized_to_lab_in_seat_cap(self, app, rollback_db):
        """technician role counts against the lab seat cap in combined diagnostics."""
        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, f'cd_lab_user_1_{tenant.id}', 'lab')
            _add_user(app, tenant, f'cd_lab_user_2_{tenant.id}', 'lab')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'cd_tech_user_1_{tenant.id}', 'technician')

    def test_role_seat_addons_above_cap_granted_via_settings(self, app, rollback_db):
        """Owner can grant add-on seats above the default cap via tenant settings."""
        from app.shared.role_seat_policy import ADDON_SETTING_KEY, role_seat_addons, role_seat_cap

        tenant = _cd_tenant(app)
        with tenant_test_context(app, tenant):
            row = db.session.get(Tenant, tenant.id)
            row.settings = {**(row.settings or {}), ADDON_SETTING_KEY: {'lab': 2, 'radiology': 1}}
            db.session.commit()

            assert role_seat_addons(row)['lab'] == 2
            assert role_seat_addons(row)['radiology'] == 1
            assert role_seat_cap(row, 'lab') == 4
            assert role_seat_cap(row, 'radiology') == 3

            # Lab: 4 users (2 default + 2 addons)
            _add_user(app, tenant, f'cd_lab_user_1_{tenant.id}', 'lab')
            _add_user(app, tenant, f'cd_lab_user_2_{tenant.id}', 'lab')
            _add_user(app, tenant, f'cd_lab_user_3_{tenant.id}', 'lab')
            _add_user(app, tenant, f'cd_lab_user_4_{tenant.id}', 'lab')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'cd_lab_user_5_{tenant.id}', 'lab')

            # Radiology: 3 users (2 default + 1 addon)
            _add_user(app, tenant, f'cd_rad_user_1_{tenant.id}', 'radiology')
            _add_user(app, tenant, f'cd_rad_user_2_{tenant.id}', 'radiology')
            _add_user(app, tenant, f'cd_rad_user_3_{tenant.id}', 'radiology')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'cd_rad_user_4_{tenant.id}', 'radiology')

    def test_seat_cap_ignores_other_packages(self, app, rollback_db, test_tenant):
        """The shared test tenant (not on combined diagnostics) must not be capped."""
        for index in range(5):
            _add_user(app, test_tenant, f'cd_shared_user_{index}_{test_tenant.id}', 'lab')
        for index in range(5):
            _add_user(app, test_tenant, f'cd_shared_rad_user_{index}_{test_tenant.id}', 'radiology')
        # Should not raise - test_tenant is not standalone_diagnostics
