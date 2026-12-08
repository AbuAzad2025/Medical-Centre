"""Package 6 (`standalone_pharmacy`) integration tests.

Validates:
  1. Direct/OTC dispensing and inventory stock deduction without reception/doctor.
  2. Pharmacy sale billing and payment recording.
  3. Navigation, dashboard access for admin/pharmacist/accountant.
  4. Per-role seat cap of 2 users per role with add-on overrides.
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
from models.medication import Medication, PharmacySale
from models.payment import PaymentMethod
from models.user import User
from services.payment_service import PaymentService
from services.pharmacy_sale_service import PharmacySaleService
from tests.tenant_context import ensure_test_user, login_test_client, tenant_test_context


@pytest.fixture
def sa_client(app, client, db, test_tenant, rollback_db):
    """Logged-in super-admin client for this test module."""
    from tests.tenant_context import ensure_test_user

    user = ensure_test_user(db, test_tenant, username='p6_super_admin', role='super_admin')
    login_test_client(client, user, test_tenant, 'ValidPass123!')
    return client


def _p6_tenant(app) -> Tenant:
    """Create a standalone_pharmacy tenant with all its modules active."""
    from app.core.tenant.models import seed_default_bundles

    seed_default_bundles()
    slug = f'p6-{uuid.uuid4().hex[:8]}'
    bundle = (
        db.session.execute(select(ProductBundle).filter_by(slug='standalone_pharmacy'))
        .scalars()
        .first()
    )
    if not bundle:
        pytest.skip('standalone_pharmacy bundle not seeded')

    t = Tenant(
        slug=slug,
        name=f'P6 {slug}',
        contact_email=f'{slug}@test.local',
        status='ACTIVE',
        product_profile_code='standalone_pharmacy',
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


# ═══════════════════════════ Pharmacist Direct OTC Flow ═══════════════════════════


class TestPharmacyDirectOTCDispensing:
    """Verify walk-in/OTC dispensing and inventory stock updates without reception/doctor."""

    def test_standalone_pharmacy_bundle_modules(self, app, rollback_db):
        """standalone_pharmacy has exactly pharmacy, inventory, billing."""
        from app.core.tenant.models import seed_default_bundles

        seed_default_bundles()
        bundle = (
            db.session.execute(select(ProductBundle).filter_by(slug='standalone_pharmacy'))
            .scalars()
            .first()
        )
        assert bundle is not None
        assert bundle.get_modules() == ['pharmacy', 'inventory', 'billing']

    def test_pharmacy_direct_sale_without_prescription(self, app, rollback_db):
        """Direct OTC POS sale works without prescription in standalone_pharmacy."""
        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            med = Medication(
                tenant_id=tenant.id,
                scientific_name='Ibuprofen',
                trade_name='OTC Painkiller',
                generic_name='Ibuprofen',
                dosage_form='tablet',
                strength='200mg',
                category='analgesic',
                price=15.0,
                stock_quantity=100,
                minimum_stock=10,
                is_active=True,
            )
            db.session.add(med)
            db.session.commit()

            pharm = ensure_test_user(
                db, tenant, username=f'p6_pharm_{tenant.id}', role='pharmacist'
            )

            ok, result = PharmacySaleService.create_direct_sale(
                patient_id=None,
                dispensed_by=pharm.id,
                items=[
                    {
                        'medication_id': med.id,
                        'quantity': 3,
                    }
                ],
                tenant_id=tenant.id,
            )
            assert ok is True, f'Direct sale failed: {result}'

            db.session.refresh(med)
            assert med.stock_quantity == 97, f'Expected stock 97, got {med.stock_quantity}'
            assert result['total_amount'] == 45.00

    def test_no_prescription_model_used_in_direct_sale(self, app, rollback_db):
        """Sale without prescription sets patient_id to None."""
        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            med = Medication(
                tenant_id=tenant.id,
                scientific_name='Paracetamol',
                trade_name='OTC Paracetamol',
                generic_name='Paracetamol',
                dosage_form='tablet',
                strength='500mg',
                category='analgesic',
                price=8.0,
                stock_quantity=200,
                minimum_stock=20,
                is_active=True,
            )
            db.session.add(med)
            db.session.commit()

            pharm = ensure_test_user(
                db, tenant, username=f'p6_pharm_direct_{tenant.id}', role='pharmacist'
            )

            ok, result = PharmacySaleService.create_direct_sale(
                patient_id=None,
                dispensed_by=pharm.id,
                items=[
                    {
                        'medication_id': med.id,
                        'quantity': 1,
                    }
                ],
                tenant_id=tenant.id,
            )
            assert ok is True
            assert result['sale_id'] is not None
            assert result['total_amount'] == 8.0

            sale = db.session.get(PharmacySale, result['sale_id'])
            assert sale is not None
            assert sale.patient_id is None

    def test_pos_sell_decrements_stock(self, app, client, rollback_db):
        """POS sell decrements medication stock."""
        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            med = Medication(
                tenant_id=tenant.id,
                scientific_name='TestCompound',
                trade_name='Stock Test Med',
                generic_name='Test',
                dosage_form='tablet',
                strength='100mg',
                category='test',
                price=10.0,
                stock_quantity=50,
                minimum_stock=5,
                is_active=True,
            )
            db.session.add(med)
            db.session.commit()
            med_id = med.id
            initial = med.stock_quantity

        # Login as pharmacist
        pharm = ensure_test_user(
            db, tenant, username=f'p6_pharm_stock_{tenant.id}', role='pharmacist'
        )
        login_test_client(client, pharm, tenant, 'ValidPass123!')

        resp = client.post(
            '/medication/pos/sell',
            json={'items': [{'medication_id': med_id, 'quantity': 3}]},
        )
        assert resp.status_code == 200

        with tenant_test_context(app, tenant):
            med2 = db.session.get(Medication, med_id)
            assert med2.stock_quantity == initial - 3


# ══════════════════════════ Order-to-Cash & Payment Settlement ═══════════════════════════


class TestStandalonePharmacyOrderToCash:
    """Verify pharmacy sale billing and payment recording."""

    def test_pharmacy_direct_sale_creates_sale_with_total(self, app, rollback_db):
        """Pharmacy direct sale creates a sale with correct total amount."""
        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            med = Medication(
                tenant_id=tenant.id,
                scientific_name='Antibiotic',
                trade_name='Amoxicillin',
                generic_name='Amoxicillin',
                dosage_form='capsule',
                strength='500mg',
                category='antibiotic',
                price=50.00,
                stock_quantity=50,
                minimum_stock=5,
                is_active=True,
            )
            db.session.add(med)
            db.session.commit()

            pharm = ensure_test_user(
                db, tenant, username=f'p6_recep2_{tenant.id}', role='pharmacist'
            )

            ok, result = PharmacySaleService.create_direct_sale(
                patient_id=None,
                dispensed_by=pharm.id,
                items=[
                    {
                        'medication_id': med.id,
                        'quantity': 2,
                    }
                ],
                tenant_id=tenant.id,
            )
            assert ok is True, f'Direct sale failed: {result}'

            sale = db.session.get(PharmacySale, result['sale_id'])
            assert sale is not None
            assert sale.total_amount == 100.00
            assert sale.payment_method.upper() == PaymentMethod.CASH.value
            assert sale.status == 'completed'

    def test_payment_service_works_without_visit(self, app, rollback_db):
        """PaymentService.create_payment works without visit in standalone_pharmacy."""
        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            pharm = ensure_test_user(
                db, tenant, username=f'p6_recep3_{tenant.id}', role='pharmacist'
            )

            ok, payment = PaymentService.create_payment(
                tenant_id=tenant.id,
                operation_type='payment',
                idempotency_key='p6-pharmacy-pay-test',
                patient_id=None,
                visit_id=None,
                amount=Decimal('75.00'),
                currency='ILS',
                method=PaymentMethod.CASH,
                received_by=pharm.id,
            )
            assert ok is True, f'Payment creation failed: {payment}'
            assert payment.amount == Decimal('75.00')
            assert payment.method == PaymentMethod.CASH

    def test_pharmacy_pos_sell_records_payment_method(self, app, client, rollback_db):
        """POS sell records payment method on the sale."""
        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            med = Medication(
                tenant_id=tenant.id,
                scientific_name='Painkiller',
                trade_name='Pain Relief',
                generic_name='Ibuprofen',
                dosage_form='tablet',
                strength='200mg',
                category='analgesic',
                price=75.00,
                stock_quantity=50,
                minimum_stock=5,
                is_active=True,
            )
            db.session.add(med)
            db.session.commit()
            med_id = med.id

        pharm = ensure_test_user(db, tenant, username=f'p6_recep4_{tenant.id}', role='pharmacist')
        login_test_client(client, pharm, tenant, 'ValidPass123!')

        resp = client.post(
            '/medication/pos/sell',
            json={
                'items': [{'medication_id': med_id, 'quantity': 1}],
                'payment_method': 'cash',
            },
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data['success'] is True
        assert data['total'] == 75.00

        with tenant_test_context(app, tenant):
            sale = db.session.get(PharmacySale, data['sale_id'])
            assert sale is not None
            assert sale.total_amount == 75.00
            assert sale.payment_method.upper() == PaymentMethod.CASH.value


# ══════════════════════════ Navigation, Dashboard & Reporting ═══════════════════════════


class TestNavigationDashboardReporting:
    """Verify navigation, dashboard, and reporting access in standalone_pharmacy."""

    def test_admin_nav_includes_pharmacy(self, app, rollback_db):
        """Admin navigation includes pharmacy in standalone_pharmacy."""
        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            admin = ensure_test_user(db, tenant, username=f'p6_admin_{tenant.id}', role='admin')
            sections = resolve_nav_for_user(admin)
            all_items = []
            for section in sections:
                all_items.extend(section.items)

            modules = [item.module for item in all_items if item.module]
            assert 'pharmacy' in modules, f'pharmacy should be in admin nav: {modules}'
            assert 'doctor' not in modules, f'doctor should NOT be in admin nav: {modules}'
            assert 'lab' not in modules, f'lab should NOT be in admin nav: {modules}'
            assert 'reception' not in modules, f'reception should NOT be in admin nav: {modules}'

    def test_pharmacist_dashboard_resolves(self, app, rollback_db):
        """Pharmacist dashboard resolves to medication.dashboard in standalone_pharmacy."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_pharmacy'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                pharm = ensure_test_user(
                    db, tenant, username=f'p6_phardash_{tenant.id}', role='pharmacist'
                )
                assert resolve_dashboard_for_user(pharm) == 'medication.dashboard'

    def test_admin_dashboard_resolves_to_pharmacy(self, app, rollback_db):
        """Admin dashboard resolves to medication.dashboard in standalone_pharmacy (no doctor module)."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_pharmacy'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                admin = ensure_test_user(
                    db, tenant, username=f'p6_admindash_{tenant.id}', role='admin'
                )
                endpoint = resolve_dashboard_for_user(admin)
                assert endpoint == 'medication.dashboard', (
                    f'Expected medication.dashboard for admin in standalone_pharmacy, got {endpoint}'
                )

    def test_accountant_dashboard_resolves(self, app, rollback_db):
        """Accountant dashboard resolves to accountant.dashboard in standalone_pharmacy."""
        from services.dashboard_routing import resolve_dashboard_for_user

        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_pharmacy'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                g.enabled_modules = set(bundle.get_modules())
                acct = ensure_test_user(
                    db, tenant, username=f'p6_acctdash_{tenant.id}', role='accountant'
                )
                assert resolve_dashboard_for_user(acct) == 'accountant.dashboard'

    def test_pharmacist_widgets_resolve(self, app, rollback_db):
        """Pharmacist widgets resolve without crashing in standalone_pharmacy."""
        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_pharmacy'))
                .scalars()
                .first()
            )
            widgets = resolve_dashboard_widgets('pharmacist', set(bundle.get_modules()))
            assert len(widgets) >= 1, 'pharmacist widgets empty for standalone_pharmacy'

    def test_pharmacist_nav_items(self, app, client, rollback_db):
        """Pharmacist navigation items work in standalone_pharmacy."""
        tenant = _p6_tenant(app)
        pharm = ensure_test_user(db, tenant, username=f'p6_ph_nav_{tenant.id}', role='pharmacist')
        login_test_client(client, pharm, tenant, 'ValidPass123!')
        resp = client.get('/medication/pos')
        assert resp.status_code == 200, 'Pharmacist should have access to POS'


# ══════════════════════════ Seat Cap & Add-Ons ═══════════════════════════


class TestStandalonePharmacySeatCap:
    """Verify 2-per-role seat cap with add-on overrides for standalone_pharmacy."""

    def test_default_cap_two_users_per_role(self, app, rollback_db):
        """Default cap of 2 users per role is enforced for standalone_pharmacy."""
        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            _add_user(app, tenant, f'p6_pharm_user_1_{tenant.id}', 'pharmacist')
            _add_user(app, tenant, f'p6_pharm_user_2_{tenant.id}', 'pharmacist')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'p6_pharm_user_3_{tenant.id}', 'pharmacist')

    def test_role_seat_addons_above_cap_granted_via_settings(self, app, rollback_db):
        """Owner can grant add-on seats above the default cap via tenant settings."""
        from app.shared.role_seat_policy import ADDON_SETTING_KEY, role_seat_addons, role_seat_cap

        tenant = _p6_tenant(app)
        with tenant_test_context(app, tenant):
            row = db.session.get(Tenant, tenant.id)
            row.settings = {**(row.settings or {}), ADDON_SETTING_KEY: {'pharmacist': 2}}
            db.session.commit()

            assert role_seat_addons(row)['pharmacist'] == 2
            assert role_seat_cap(row, 'pharmacist') == 4

            _add_user(app, tenant, f'p6_pharm_user_1_{tenant.id}', 'pharmacist')
            _add_user(app, tenant, f'p6_pharm_user_2_{tenant.id}', 'pharmacist')
            _add_user(app, tenant, f'p6_pharm_user_3_{tenant.id}', 'pharmacist')
            _add_user(app, tenant, f'p6_pharm_user_4_{tenant.id}', 'pharmacist')

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'p6_pharm_user_5_{tenant.id}', 'pharmacist')

            # Remove addon
            row = db.session.get(Tenant, tenant.id)
            settings = dict(row.settings or {})
            settings.pop(ADDON_SETTING_KEY, None)
            row.settings = settings
            db.session.commit()

            assert 'pharmacist' not in role_seat_addons(row)

            with pytest.raises(ValueError, match='الحد الأقصى'):
                _add_user(app, tenant, f'p6_pharm_user_6_{tenant.id}', 'pharmacist')

    def test_seat_cap_ignores_other_packages(self, app, rollback_db, test_tenant):
        """The shared test tenant (not on standalone_pharmacy) must not be capped."""
        for index in range(5):
            _add_user(app, test_tenant, f'p6_shared_user_{index}_{test_tenant.id}', 'pharmacist')
        # Should not raise - test_tenant is not standalone_pharmacy
