"""Radiology bundle audit.

``standalone_radiology`` ships reception+radiology+billing+appointments+
reporting, so a radiology request requires a visit and reception can transfer
into the radiology department.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from app.core.module.validators import can_activate_module
from app.core.tenant.models import ProductBundle, Tenant, seed_default_bundles
from app.extensions import db
from app.shared.enums import TenantStatus
from tests.tenant_context import activate_tenant_modules, ensure_test_user, tenant_test_context


def _seed_bundles_if_empty():
    if db.session.execute(select(func.count()).select_from(ProductBundle)).scalar() == 0:
        seed_default_bundles()


def _tenant_with_bundle(bundle_slug, app):
    _seed_bundles_if_empty()
    bundle = db.session.execute(select(ProductBundle).filter_by(slug=bundle_slug)).scalars().first()
    if not bundle:
        pytest.skip(f'Bundle {bundle_slug} not seeded')
    t = Tenant(
        slug=f'rad-{bundle_slug}-{datetime.now(UTC).timestamp()}',
        name=f'Rad {bundle_slug}',
        contact_email='test@local',
        status=TenantStatus.ACTIVE,
        product_profile_code=bundle_slug,
    )
    db.session.add(t)
    db.session.commit()
    activate_tenant_modules(app, t, bundle.get_modules())
    return t


def _make_dept(name, name_ar, tenant_id):
    from models.department import Department

    suf = uuid.uuid4().hex[:6]
    d = Department(
        name=f'{name}-{suf}', name_ar=f'{name_ar}-{suf}', is_active=True, tenant_id=tenant_id
    )
    db.session.add(d)
    db.session.commit()
    return d


class TestRadiologyBundleContents:
    def test_standalone_radiology_modules(self, app, rollback_db):
        _seed_bundles_if_empty()
        with app.app_context():
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_radiology'))
                .scalars()
                .first()
            )
            assert bundle is not None
            assert bundle.get_modules() == [
                'reception',
                'radiology',
                'billing',
                'appointments',
                'reporting',
            ]
            assert float(bundle.monthly_price) == 899.0
            assert float(bundle.yearly_price) == 8999.0
            assert float(bundle.setup_fee) == 500.0


class TestRadiologyBundleActivation:
    def test_radiology_and_reception_allowed(self, app, rollback_db):
        t = _tenant_with_bundle('standalone_radiology', app)
        with tenant_test_context(app, t):
            for mod in ('radiology', 'reception', 'appointments', 'reporting', 'billing'):
                ok, err = can_activate_module(t.id, mod)
                assert ok is True, f'{mod} should be allowed in standalone_radiology: {err}'

    def test_pharmacy_blocked(self, app, rollback_db):
        t = _tenant_with_bundle('standalone_radiology', app)
        with tenant_test_context(app, t):
            ok, err = can_activate_module(t.id, 'pharmacy')
            assert ok is False
            assert 'not included' in (err or '').lower()


class TestRadiologyBundleFlows:
    def test_radiology_request_requires_visit(self, app, rollback_db):
        t = _tenant_with_bundle('standalone_radiology', app)
        with tenant_test_context(app, t):
            tech = ensure_test_user(db, t, username=f'radreq_{t.id}', role='radiology')
            from models.patient import Patient

            p = Patient(tenant_id=t.id, first_name='Rad', last_name='Req')
            db.session.add(p)
            db.session.commit()
            from services.radiology_service import radiology_service

            ok, result = radiology_service.create_request(
                visit_id=None,
                requested_by=tech.id,
                modality='XRay',
                body_part='Chest',
                tenant_id=t.id,
                patient_id=p.id,
            )
            assert ok is False
            assert 'visit_id is required' in str(result.get('error', ''))

    def test_reception_to_radiology_transfer_allowed(self, app, rollback_db):
        from services.queue_management_service import QueueManagementService

        t = _tenant_with_bundle('standalone_radiology', app)
        with tenant_test_context(app, t):
            from models.patient import Patient
            from models.visit import Visit

            recep_dept = _make_dept('ReceptionRad', 'استقبال أشعة', t.id)
            rad_dept = _make_dept('RadDept', 'أشعة قسم', t.id)
            p = Patient(tenant_id=t.id, first_name='Rad', last_name='Flow')
            db.session.add(p)
            db.session.commit()
            v = Visit(tenant_id=t.id, patient_id=p.id, department_id=recep_dept.id, status='OPEN')
            db.session.add(v)
            db.session.commit()
            recep = ensure_test_user(db, t, username=f'radflow_recep_{t.id}', role='reception')
            svc = QueueManagementService()
            ok, msg = svc.transfer_visit(
                v.id, rad_dept.id, transferred_by=recep.id, source='reception'
            )
            assert ok is True, f'reception->radiology should be allowed: {msg}'

    def test_radiology_dashboard_routing(self, app, rollback_db):
        t = _tenant_with_bundle('standalone_radiology', app)
        with tenant_test_context(app, t):
            bundle = (
                db.session.execute(select(ProductBundle).filter_by(slug='standalone_radiology'))
                .scalars()
                .first()
            )
            with app.test_request_context():
                from flask import g

                from services.dashboard_routing import resolve_dashboard_for_user

                g.enabled_modules = set(bundle.get_modules())
                tech = ensure_test_user(db, t, username=f'raddash_{t.id}', role='radiology')
                assert resolve_dashboard_for_user(tech) == 'radiology.dashboard'
