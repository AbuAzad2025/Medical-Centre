"""Package 2 (doctor_clinic_reception): seat caps, dashboard and nav wiring."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.module.models import TenantModule
from app.core.tenant.models import ProductBundle, Tenant
from app.extensions import db
from app.shared.dashboard_registry import (
    QUICK_ACTION_MODULES,
    ROLE_QUICK_ACTIONS,
    resolve_dashboard_widgets,
)
from app.shared.nav_resolver import resolve_nav_for_user
from tests.tenant_context import ensure_test_user, tenant_test_context


@pytest.fixture
def sa_client(app, client, db, test_tenant, rollback_db):
    from tests.tenant_context import ensure_test_user, login_test_client

    user = ensure_test_user(db, test_tenant, username='p2_super_admin', role='super_admin')
    login_test_client(client, user, test_tenant, 'ValidPass123!')
    return client


def _p2_tenant(app) -> Tenant:
    from app.core.tenant.models import seed_default_bundles

    seed_default_bundles()
    slug = f'p2-{uuid.uuid4().hex[:8]}'
    tenant = Tenant(
        slug=slug,
        name=f'P2 {slug}',
        contact_email=f'{slug}@test.local',
        status='ACTIVE',
        product_profile_code='doctor_clinic_reception',
    )
    db.session.add(tenant)
    db.session.flush()
    bundle = (
        db.session.execute(select(ProductBundle).filter_by(slug='doctor_clinic_reception'))
        .scalars()
        .first()
    )
    assert bundle is not None
    with tenant_test_context(app, tenant):
        for module_name in bundle.get_modules():
            db.session.add(
                TenantModule(tenant_id=tenant.id, module_name=module_name, is_active=True)
            )
        db.session.commit()
    return tenant


def _add_user(app, tenant: Tenant, username: str, role: str) -> None:
    """Create a user without the tenant-filter bypass, so caps are enforced."""
    from models.user import User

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


class TestRoleSeatCap:
    def test_third_doctor_blocked_until_owner_grants_addon(self, app, rollback_db):
        tenant = _p2_tenant(app)
        _add_user(app, tenant, 'p2_doc_one', 'doctor')
        _add_user(app, tenant, 'p2_doc_two', 'doctor')

        with pytest.raises(ValueError, match='الحد الأقصى'):
            _add_user(app, tenant, 'p2_doc_three', 'doctor')

        with tenant_test_context(app, tenant):
            row = db.session.get(Tenant, tenant.id)
            row.settings = {**(row.settings or {}), 'role_seat_addons': {'doctor': 1}}
            db.session.commit()

        _add_user(app, tenant, 'p2_doc_three', 'doctor')
        with tenant_test_context(app, tenant):
            from models.user import User

            count = (
                db.session.execute(select(User).filter_by(tenant_id=tenant.id, role='doctor'))
                .scalars()
                .all()
            )
            assert len(count) == 3

    def test_role_reassignment_cannot_exceed_cap(self, app, rollback_db):
        from models.user import User

        tenant = _p2_tenant(app)
        _add_user(app, tenant, 'p2_reassign_one', 'doctor')
        _add_user(app, tenant, 'p2_reassign_two', 'doctor')
        _add_user(app, tenant, 'p2_reassign_recp', 'reception')

        with tenant_test_context(app, tenant):
            user = (
                db.session.execute(
                    select(User).filter_by(tenant_id=tenant.id, username='p2_reassign_recp')
                )
                .scalars()
                .first()
            )
            user.role = 'doctor'
            with pytest.raises(ValueError, match='الحد الأقصى'):
                db.session.commit()
            db.session.rollback()

    def test_cap_ignores_other_packages(self, app, rollback_db, test_tenant):
        # The shared clinic is not on the reception package, so the default
        # cap must not leak into it.
        for index in range(3):
            _add_user(app, test_tenant, f'p2_shared_doc_{index}', 'doctor')


class TestRoleAddonControlPanel:
    def test_super_admin_grants_then_clears_addon(self, sa_client, db, test_tenant):
        resp = sa_client.post(
            '/super-admin/system-config',
            json={'role_seat_addons': {'doctor': 2}, 'role_seat_tenant_id': test_tenant.id},
        )
        assert resp.status_code == 200
        db.session.expire_all()
        row = db.session.get(Tenant, test_tenant.id)
        assert row.settings['role_seat_addons']['doctor'] == 2

        resp = sa_client.post(
            '/super-admin/system-config',
            json={'role_seat_addons': {'doctor': 0}, 'role_seat_tenant_id': test_tenant.id},
        )
        assert resp.status_code == 200
        db.session.expire_all()
        row = db.session.get(Tenant, test_tenant.id)
        assert 'doctor' not in (row.settings.get('role_seat_addons') or {})

    def test_invalid_addon_payload_answers_400(self, sa_client, test_tenant):
        resp = sa_client.post(
            '/super-admin/system-config',
            json={
                'role_seat_addons': {'bogus_role': 1},
                'role_seat_tenant_id': test_tenant.id,
            },
        )
        assert resp.status_code == 400
        assert resp.get_json()['success'] is False

        resp = sa_client.post(
            '/super-admin/system-config',
            json={'role_seat_addons': {'doctor': -1}, 'role_seat_tenant_id': test_tenant.id},
        )
        assert resp.status_code == 400


class TestPackage2DashboardWiring:
    def test_reception_cash_summary_is_billing_gated(self, app):
        enabled = {'reception', 'appointments', 'billing'}
        with app.test_request_context():
            from flask import g

            g.enabled_modules = enabled
            ids = {w.id for w in resolve_dashboard_widgets('reception', enabled, set())}
        assert 'cash_summary' in ids

    def test_admin_shortcuts_avoid_reporting_gated_manager_routes(self):
        endpoints = [endpoint for endpoint, _icon, _label in ROLE_QUICK_ACTIONS['admin']]
        assert not any(endpoint.startswith('manager.') for endpoint in endpoints)
        assert QUICK_ACTION_MODULES['accountant.trial_balance'] == 'billing'

    def test_admin_nav_exposes_active_reception_and_doctor(self, app, db, test_tenant):
        admin = ensure_test_user(db, test_tenant, username='p2_admin_nav', role='admin')
        with app.test_request_context():
            from flask import g

            g.enabled_modules = {'reception', 'doctor', 'billing', 'appointments'}
            g.current_tenant = test_tenant
            sections = resolve_nav_for_user(admin)
        modules = {item.module for section in sections for item in section.items if item.module}
        assert {'reception', 'doctor'} <= modules
