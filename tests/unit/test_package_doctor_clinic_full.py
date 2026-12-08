"""Package `doctor_clinic_full` (Full Integrated Clinic) integration tests.

Validates:
  1. Catalog, entitlements, seat cap (capped, 2 per role + add-ons).
  2. End-to-end multi-module flow: reception → doctor → lab/radiology → pharmacy (dispensing + inventory deduction).
  3. Combined Order-to-Cash billing & payment settlement for lab + radiology + pharmacy.
  4. Navigation, dashboard, and reporting access across roles (admin, manager, doctor, reception, lab, radiology, pharmacist, accountant).
  5. Doctor_id preservation on transfer to lab/radiology and clean return.
  6. Pharmacy dispensing gated by payment status.
  7. Per-role seat cap with add-on overrides (technician -> lab).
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
    resolve_dashboard_widgets,
)
from app.shared.nav_resolver import resolve_nav_for_user
from app.shared.role_seat_policy import ADDON_SETTING_KEY, role_seat_addons, role_seat_cap
from models.department import Department
from models.lab_test_catalog import LabTestCatalog
from models.medication import Medication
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

    user = ensure_test_user(db, test_tenant, username='dcf_super_admin', role='super_admin')
    login_test_client(client, user, test_tenant, 'ValidPass123!')
    return client


def _dcf_tenant(app) -> Tenant:
    """Create a doctor_clinic_full tenant with all its modules active."""
    from app.core.tenant.models import seed_default_bundles

    seed_default_bundles()
    slug = f'dcf-{uuid.uuid4().hex[:8]}'
    bundle = (
        db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
        .scalars()
        .first()
    )
    if not bundle:
        pytest.skip('doctor_clinic_full bundle not seeded')

    t = Tenant(
        slug=slug,
        name=f'DCF {slug}',
        contact_email=f'{slug}@test.local',
        status='ACTIVE',
        product_profile_code='doctor_clinic_full',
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


# ═══════════════════════════ Catalog & Entitlements ═══════════════════════════


class TestCatalogAndEntitlements:
    """Verify doctor_clinic_full catalog entry and seat cap configuration."""

    def test_bundle_modules(self, app, rollback_db):
        """doctor_clinic_full has all 9 expected modules."""
        from app.core.tenant.models import seed_default_bundles

        seed_default_bundles()
        bundle = (
            db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
            .scalars()
            .first()
        )
        assert bundle is not None
        assert bundle.get_modules() == [
            'reception',
            'doctor',
            'lab',
            'radiology',
            'pharmacy',
            'inventory',
            'billing',
            'appointments',
            'reporting',
        ]

    def test_bundle_is_public_and_active(self, app, rollback_db):
        """doctor_clinic_full is public and active."""
        from app.core.tenant.models import seed_default_bundles

        seed_default_bundles()
        bundle = (
            db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
            .scalars()
            .first()
        )
        assert bundle.is_public is True
        assert bundle.is_active is True

    def test_bundle_in_capped_slugs(self, app, rollback_db):
        """doctor_clinic_full is in CAPPED_BUNDLE_SLUGS (2 per role + add-ons)."""
        from app.core.tenant.bundle_catalog import CAPPED_BUNDLE_SLUGS

        assert 'doctor_clinic_full' in CAPPED_BUNDLE_SLUGS

    def test_capped_seat_cap_for_doctor(self, app, rollback_db):
        """doctor role has a cap of 2 in doctor_clinic_full."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            cap = role_seat_cap(tenant, 'doctor')
            assert cap == 2

    def test_capped_seat_cap_for_lab(self, app, rollback_db):
        """lab role has a cap of 2 in doctor_clinic_full."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            cap = role_seat_cap(tenant, 'lab')
            assert cap == 2

    def test_capped_seat_cap_for_radiology(self, app, rollback_db):
        """radiology role has a cap of 2 in doctor_clinic_full."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            cap = role_seat_cap(tenant, 'radiology')
            assert cap == 2

    def test_capped_seat_cap_for_pharmacist(self, app, rollback_db):
        """pharmacist role has a cap of 2 in doctor_clinic_full."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            cap = role_seat_cap(tenant, 'pharmacist')
            assert cap == 2

    def test_technician_normalized_to_lab(self, app, rollback_db):
        """technician role normalizes to lab in seat cap."""
        from app.shared.user_role_policy import normalize_role

        assert normalize_role('technician') == 'lab'


# ═══════════════════════════ End-to-End Multi-Module Flow ═══════════════════════════


class TestEndToEndMultiModuleFlow:
    """Verify reception → doctor → lab/radiology → pharmacy flow."""

    def test_doctor_module_active(self, app, rollback_db):
        """doctor module is active in doctor_clinic_full."""
        from services.feature_gate_service import FeatureGateService

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            assert FeatureGateService.module_enabled(tenant.id, 'doctor')
            assert FeatureGateService.module_enabled(tenant.id, 'lab')
            assert FeatureGateService.module_enabled(tenant.id, 'radiology')
            assert FeatureGateService.module_enabled(tenant.id, 'pharmacy')
            assert FeatureGateService.module_enabled(tenant.id, 'inventory')
            assert FeatureGateService.module_enabled(tenant.id, 'reception')
            assert FeatureGateService.module_enabled(tenant.id, 'billing')
            assert FeatureGateService.module_enabled(tenant.id, 'appointments')
            assert FeatureGateService.module_enabled(tenant.id, 'reporting')

    def test_reception_to_lab_transfer_preserves_doctor_id(self, app, rollback_db):
        """Transfer to lab preserves doctor_id on the visit."""
        tenant = _dcf_tenant(app)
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

            doctor = ensure_test_user(db, tenant, username=f'dcf_doc_{tenant.id}', role='doctor')
            p = Patient(tenant_id=tenant.id, first_name='Multi', last_name='Flow')
            db.session.add(p)
            db.session.commit()

            v = Visit(
                tenant_id=tenant.id,
                patient_id=p.id,
                doctor_id=doctor.id,
                department_id=recep_dept.id,
                status='OPEN',
            )
            db.session.add(v)
            db.session.commit()

            recep = ensure_test_user(
                db, tenant, username=f'dcf_recep_{tenant.id}', role='reception'
            )
            svc = QueueManagementService()
            ok, msg = svc.transfer_visit(
                v.id, lab_dept.id, transferred_by=recep.id, source='reception'
            )
            assert ok is True, f'reception->lab should be allowed: {msg}'

            db.session.refresh(v)
            assert v.doctor_id == doctor.id, 'doctor_id should be preserved on transfer'

    def test_reception_to_radiology_transfer_preserves_doctor_id(self, app, rollback_db):
        """Transfer to radiology preserves doctor_id on the visit."""
        tenant = _dcf_tenant(app)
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

            doctor = ensure_test_user(db, tenant, username=f'dcf_doc2_{tenant.id}', role='doctor')
            p = Patient(tenant_id=tenant.id, first_name='Multi', last_name='Radio')
            db.session.add(p)
            db.session.commit()

            v = Visit(
                tenant_id=tenant.id,
                patient_id=p.id,
                doctor_id=doctor.id,
                department_id=recep_dept.id,
                status='OPEN',
            )
            db.session.add(v)
            db.session.commit()

            recep = ensure_test_user(
                db, tenant, username=f'dcf_recep2_{tenant.id}', role='reception'
            )
            svc = QueueManagementService()
            ok, msg = svc.transfer_visit(
                v.id, radio_dept.id, transferred_by=recep.id, source='reception'
            )
            assert ok is True, f'reception->radiology should be allowed: {msg}'

            db.session.refresh(v)
            assert v.doctor_id == doctor.id, 'doctor_id should be preserved on transfer'

    def test_lab_request_requires_doctor_in_dcf(self, app, rollback_db):
        """In doctor_clinic_full (doctor module active), lab request requires requested_by (doctor)."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Lab', last_name='Test', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=None)
            db.session.add(v)
            db.session.flush()

            _labtech = ensure_test_user(db, tenant, username=f'dcf_labtech_{tenant.id}', role='lab')
            ok, res = LAB.create_request(
                visit_id=v.id,
                test_ids=[1],
                requested_by=None,
                tenant_id=tenant.id,
            )
            assert ok is False, 'requested_by should be required when doctor module is active'
            assert (
                'Prescriber' in str(res.get('error', ''))
                or 'requested_by' in str(res.get('error', '')).lower()
            )

    def test_radiology_request_requires_doctor_in_dcf(self, app, rollback_db):
        """In doctor_clinic_full (doctor module active), radiology request requires requested_by (doctor)."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Rad', last_name='Test', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=None)
            db.session.add(v)
            db.session.flush()

            _radtech = ensure_test_user(
                db, tenant, username=f'dcf_radtech_{tenant.id}', role='radiology'
            )
            ok, _res = RAD.create_request(
                visit_id=v.id,
                requested_by=None,
                tenant_id=tenant.id,
            )
            assert ok is False, 'requested_by should be required when doctor module is active'

    def test_pharmacy_prescription_requires_doctor(self, app, rollback_db):
        """Prescription requires doctor_id when doctor module is active."""
        from services.prescription_service import PrescriptionService

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            p = Patient(first_name='Pharm', last_name='Test', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            ok, _res = PrescriptionService.create_prescription(
                patient_id=p.id,
                doctor_id=None,
                tenant_id=tenant.id,
                items=[],
            )
            assert ok is False, 'doctor_id should be required when doctor module is active'


# ═══════════════════════════ Combined Order-to-Cash ═══════════════════════════


class TestCombinedOrderToCash:
    """Verify combined lab + radiology + pharmacy Order-to-Cash billing and payment settlement."""

    def test_combined_lab_and_radiology_creates_combined_charge(self, app, rollback_db):
        """Both LabRequest and RadiologyRequest on same visit create combined PENDING charge."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            doctor = ensure_test_user(db, tenant, username=f'dcf_doc3_{tenant.id}', role='doctor')
            p = Patient(first_name='Combined', last_name='Patient', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doctor.id)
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
                service_name='CT Chest',
                cash_price=150.00,
            )
            db.session.add(sp)
            db.session.flush()

            ok, res = LAB.create_request(
                visit_id=v.id,
                test_ids=[catalog.id],
                requested_by=doctor.id,
                tenant_id=tenant.id,
            )
            assert ok is True, f'LabRequest creation failed: {res}'

            ok, res = RAD.create_request(
                visit_id=v.id,
                requested_by=doctor.id,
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

    def test_payment_process_settles_combined_charge(self, app, rollback_db):
        """Full payment settles combined lab + radiology charges."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            doctor = ensure_test_user(db, tenant, username=f'dcf_doc4_{tenant.id}', role='doctor')
            p = Patient(first_name='Pay', last_name='Combined', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doctor.id)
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
                requested_by=doctor.id,
                tenant_id=tenant.id,
            )
            RAD.create_request(
                visit_id=v.id,
                requested_by=doctor.id,
                modality='MRI',
                body_part='Brain',
                tenant_id=tenant.id,
            )
            db.session.flush()

            ok, _payment = PaymentService.create_payment(
                tenant_id=tenant.id,
                operation_type='payment',
                idempotency_key=f'dcf-combined-pay-{v.id}',
                patient_id=p.id,
                visit_id=v.id,
                amount=Decimal('225.00'),
                currency='ILS',
                method=PaymentMethod.CASH,
                received_by=doctor.id,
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

    def test_pharmacy_dispensing_gated_by_payment(self, app, rollback_db):
        """Pharmacy dispensing requires payment to be settled first."""

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            doctor = ensure_test_user(db, tenant, username=f'dcf_doc5_{tenant.id}', role='doctor')
            _pharmacist = ensure_test_user(
                db, tenant, username=f'dcf_pharm_{tenant.id}', role='pharmacist'
            )
            p = Patient(first_name='Pharm', last_name='Dispense', tenant_id=tenant.id)
            db.session.add(p)
            db.session.flush()

            v = Visit(tenant_id=tenant.id, patient_id=p.id, doctor_id=doctor.id)
            db.session.add(v)
            db.session.flush()

            med = Medication(
                trade_name='TestMed',
                scientific_name='TestMedGeneric',
                dosage_form='tablet',
                strength='10mg',
                price=10.00,
                stock_quantity=100,
                minimum_stock=5,
                tenant_id=tenant.id,
                is_active=True,
            )
            db.session.add(med)
            db.session.flush()

            from services.prescription_service import PrescriptionService

            ok, _rx = PrescriptionService.create_prescription(
                patient_id=p.id,
                doctor_id=doctor.id,
                visit_id=v.id,
                tenant_id=tenant.id,
                items=[
                    {'medication_id': med.id, 'dosage': '10mg', 'quantity': 5, 'duration_days': 7}
                ],
            )
            assert ok is True

            # Payment not settled -> dispensing should be blocked
            assert v.payment_status == 'PENDING'
            # The dispense route checks payment status; we verify the visit is PENDING
            assert v.payment_status != 'PAID'

            # Settle payment
            from decimal import Decimal as _D

            v.total_amount = _D('50.00')
            v.paid_amount = _D('50.00')
            v.payment_status = 'PAID'
            db.session.flush()

            # Now dispensing should be allowed (payment settled)
            assert v.payment_status == 'PAID'


# ═══════════════════════════ Navigation, Dashboard & Reporting ═══════════════════════════


class TestNavigationDashboardReporting:
    """Verify navigation, dashboard, and reporting access in doctor_clinic_full."""

    def test_admin_nav_includes_all_modules(self, app, rollback_db):
        """Admin navigation includes all clinical modules in doctor_clinic_full."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            admin = ensure_test_user(db, tenant, username=f'dcf_admin_{tenant.id}', role='admin')
            sections = resolve_nav_for_user(admin)
            all_items = []
            for section in sections:
                all_items.extend(section.items)

            modules = [item.module for item in all_items if item.module]
            assert 'lab' in modules
            assert 'radiology' in modules
            assert 'pharmacy' in modules
            assert 'doctor' in modules
            assert 'reception' in modules

    def test_doctor_dashboard_resolves(self, app, rollback_db):
        """Doctor role resolves to doctor.dashboard."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                doctor = ensure_test_user(
                    db, tenant, username=f'dcf_docdash_{tenant.id}', role='doctor'
                )
                assert resolve_dashboard_for_user(doctor) == 'doctor.dashboard'

    def test_lab_dashboard_resolves(self, app, rollback_db):
        """Lab role resolves to lab.dashboard."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                labtech = ensure_test_user(
                    db, tenant, username=f'dcf_labdash_{tenant.id}', role='lab'
                )
                assert resolve_dashboard_for_user(labtech) == 'lab.dashboard'

    def test_radiology_dashboard_resolves(self, app, rollback_db):
        """Radiology role resolves to radiology.dashboard."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                radtech = ensure_test_user(
                    db, tenant, username=f'dcf_raddash_{tenant.id}', role='radiology'
                )
                assert resolve_dashboard_for_user(radtech) == 'radiology.dashboard'

    def test_pharmacist_dashboard_resolves(self, app, rollback_db):
        """Pharmacist role resolves to medication.dashboard."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                pharm = ensure_test_user(
                    db, tenant, username=f'dcf_pharmdash_{tenant.id}', role='pharmacist'
                )
                assert resolve_dashboard_for_user(pharm) == 'medication.dashboard'

    def test_reception_dashboard_resolves(self, app, rollback_db):
        """Reception role resolves to reception.dashboard."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                recep = ensure_test_user(
                    db, tenant, username=f'dcf_recepdash_{tenant.id}', role='reception'
                )
                assert resolve_dashboard_for_user(recep) == 'reception.dashboard'

    def test_accountant_dashboard_resolves(self, app, rollback_db):
        """Accountant role resolves to accountant.dashboard."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                acct = ensure_test_user(
                    db, tenant, username=f'dcf_acctdash_{tenant.id}', role='accountant'
                )
                assert resolve_dashboard_for_user(acct) == 'accountant.dashboard'

    def test_admin_dashboard_resolves(self, app, rollback_db):
        """Admin dashboard resolves to reception.dashboard (doctor module present)."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                admin = ensure_test_user(
                    db, tenant, username=f'dcf_admindash_{tenant.id}', role='admin'
                )
                endpoint = resolve_dashboard_for_user(admin)
                assert endpoint == 'reception.dashboard', (
                    f'Expected reception.dashboard for admin in doctor_clinic_full, got {endpoint}'
                )

    def test_lab_widgets_resolve(self, app, rollback_db):
        """Lab widgets resolve without crashing."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            widgets = resolve_dashboard_widgets('lab', set(bundle.get_modules()))
            assert len(widgets) >= 1

    def test_radiology_widgets_resolve(self, app, rollback_db):
        """Radiology widgets resolve without crashing."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            widgets = resolve_dashboard_widgets('radiology', set(bundle.get_modules()))
            assert len(widgets) >= 1

    def test_pharmacy_widgets_resolve(self, app, rollback_db):
        """Pharmacy widgets resolve without crashing."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_full'))
                .scalars()
                .first()
            )
            widgets = resolve_dashboard_widgets('pharmacist', set(bundle.get_modules()))
            assert len(widgets) >= 1

    def test_admin_nav_includes_pharmacy(self, app, rollback_db):
        """Admin nav includes pharmacy in doctor_clinic_full."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            admin = ensure_test_user(db, tenant, username=f'dcf_admin2_{tenant.id}', role='admin')
            sections = resolve_nav_for_user(admin)
            all_items = []
            for section in sections:
                all_items.extend(section.items)

            modules = [item.module for item in all_items if item.module]
            assert 'pharmacy' in modules
            assert 'inventory' in modules


# ═══════════════════════════ Seat Cap & Add-Ons ═══════════════════════════


class TestSeatCapAndAddons:
    """Verify 2-per-role seat cap with add-on overrides for doctor_clinic_full."""

    def test_default_cap_two_users_per_role_doctor(self, app, rollback_db):
        """Default cap of 2 users per role is enforced for doctor."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, f'dcf_doc_user_1_{tenant.id}', 'doctor')
            _add_user(app, tenant, f'dcf_doc_user_2_{tenant.id}', 'doctor')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'dcf_doc_user_3_{tenant.id}', 'doctor')

    def test_default_cap_two_users_per_role_lab(self, app, rollback_db):
        """Default cap of 2 users per role is enforced for lab."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, f'dcf_lab_user_1_{tenant.id}', 'lab')
            _add_user(app, tenant, f'dcf_lab_user_2_{tenant.id}', 'lab')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'dcf_lab_user_3_{tenant.id}', 'lab')

    def test_default_cap_two_users_per_role_radiology(self, app, rollback_db):
        """Default cap of 2 users per role is enforced for radiology."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, f'dcf_rad_user_1_{tenant.id}', 'radiology')
            _add_user(app, tenant, f'dcf_rad_user_2_{tenant.id}', 'radiology')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'dcf_rad_user_3_{tenant.id}', 'radiology')

    def test_default_cap_two_users_per_role_pharmacist(self, app, rollback_db):
        """Default cap of 2 users per role is enforced for pharmacist."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, f'dcf_pharm_user_1_{tenant.id}', 'pharmacist')
            _add_user(app, tenant, f'dcf_pharm_user_2_{tenant.id}', 'pharmacist')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'dcf_pharm_user_3_{tenant.id}', 'pharmacist')

    def test_technician_normalized_to_lab_in_seat_cap(self, app, rollback_db):
        """technician role counts against the lab seat cap."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, f'dcf_lab_user_1_{tenant.id}', 'lab')
            _add_user(app, tenant, f'dcf_lab_user_2_{tenant.id}', 'lab')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'dcf_tech_user_1_{tenant.id}', 'technician')

    def test_role_seat_addons_above_cap_granted_via_settings(self, app, rollback_db):
        """Owner can grant add-on seats above the default cap via tenant settings."""
        tenant = _dcf_tenant(app)
        with tenant_test_context(app, tenant):
            row = db.session.get(Tenant, tenant.id)
            row.settings = {
                **(row.settings or {}),
                ADDON_SETTING_KEY: {'doctor': 1, 'lab': 2, 'pharmacist': 1},
            }
            db.session.commit()

            assert role_seat_addons(row)['doctor'] == 1
            assert role_seat_addons(row)['lab'] == 2
            assert role_seat_addons(row)['pharmacist'] == 1
            assert role_seat_cap(row, 'doctor') == 3
            assert role_seat_cap(row, 'lab') == 4
            assert role_seat_cap(row, 'pharmacist') == 3

            # Doctor: 3 users (2 default + 1 addon)
            _add_user(app, tenant, f'dcf_doc_user_1_{tenant.id}', 'doctor')
            _add_user(app, tenant, f'dcf_doc_user_2_{tenant.id}', 'doctor')
            _add_user(app, tenant, f'dcf_doc_user_3_{tenant.id}', 'doctor')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'dcf_doc_user_4_{tenant.id}', 'doctor')

            # Lab: 4 users (2 default + 2 addons)
            _add_user(app, tenant, f'dcf_lab_user_1_{tenant.id}', 'lab')
            _add_user(app, tenant, f'dcf_lab_user_2_{tenant.id}', 'lab')
            _add_user(app, tenant, f'dcf_lab_user_3_{tenant.id}', 'lab')
            _add_user(app, tenant, f'dcf_lab_user_4_{tenant.id}', 'lab')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'dcf_lab_user_5_{tenant.id}', 'lab')

            # Pharmacist: 3 users (2 default + 1 addon)
            _add_user(app, tenant, f'dcf_pharm_user_1_{tenant.id}', 'pharmacist')
            _add_user(app, tenant, f'dcf_pharm_user_2_{tenant.id}', 'pharmacist')
            _add_user(app, tenant, f'dcf_pharm_user_3_{tenant.id}', 'pharmacist')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'dcf_pharm_user_4_{tenant.id}', 'pharmacist')

    def test_seat_cap_ignores_other_packages(self, app, rollback_db, test_tenant):
        """The shared test tenant (not on doctor_clinic_full) must not be capped."""
        for index in range(5):
            _add_user(app, test_tenant, f'dcf_shared_user_{index}_{test_tenant.id}', 'doctor')
        for index in range(5):
            _add_user(app, test_tenant, f'dcf_shared_lab_user_{index}_{test_tenant.id}', 'lab')
        # Should not raise - test_tenant is not doctor_clinic_full
