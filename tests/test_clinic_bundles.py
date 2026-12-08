"""Doctor clinic bundle audit after catalog consolidation.

- doctor_clinic_full: reception+doctor+lab+radiology+pharmacy+inventory+billing
  +appointments+reporting
- clinic_with_lab_radiology: reception+doctor+lab+radiology+billing+appointments
"""

from sqlalchemy import func, select

from app.core.module.validators import can_activate_module
from app.core.tenant.models import ProductBundle, seed_default_bundles
from app.extensions import db


def _seed_bundles_if_empty():
    if db.session.execute(select(func.count()).select_from(ProductBundle)).scalar() == 0:
        seed_default_bundles()


class TestClinicBundleContents:
    def test_doctor_clinic_full(self, app):
        _seed_bundles_if_empty()
        with app.app_context():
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
            assert float(bundle.monthly_price) == 1499.0
            assert float(bundle.yearly_price) == 14999.0
            assert float(bundle.setup_fee) == 1000.0

    def test_clinic_with_lab_radiology(self, app):
        _seed_bundles_if_empty()
        with app.app_context():
            bundle = (
                db.session.execute(
                    select(ProductBundle).filter_by(slug='clinic_with_lab_radiology')
                )
                .scalars()
                .first()
            )
            assert bundle is not None
            assert bundle.get_modules() == [
                'reception',
                'doctor',
                'lab',
                'radiology',
                'billing',
                'appointments',
            ]
            assert float(bundle.monthly_price) == 1199.0
            assert float(bundle.yearly_price) == 11999.0
            assert float(bundle.setup_fee) == 600.0

    def test_all_clinic_bundles_include_billing(self, app):
        _seed_bundles_if_empty()
        with app.app_context():
            for slug in ('doctor_clinic_full', 'clinic_with_lab_radiology'):
                bundle = (
                    db.session.execute(select(ProductBundle).filter_by(slug=slug)).scalars().first()
                )
                assert bundle is not None, f'{slug} not seeded'
                assert 'billing' in bundle.get_modules(), f'{slug} missing billing'


class TestClinicBundleActivation:
    def test_modules_allowed(self, app):
        _seed_bundles_if_empty()
        for slug in ('doctor_clinic_full', 'clinic_with_lab_radiology'):
            t_seed = (
                db.session.execute(select(ProductBundle).filter_by(slug=slug)).scalars().first()
            )
            if not t_seed:
                continue
            from app.core.tenant.models import Tenant
            from app.shared.enums import TenantStatus

            t = Tenant(
                slug=f'clinic-{slug}',
                name=f'Clinic {slug}',
                contact_email='test@local',
                status=TenantStatus.ACTIVE,
                product_profile_code=slug,
            )
            db.session.add(t)
            db.session.commit()
            from tests.tenant_context import activate_tenant_modules, tenant_test_context

            activate_tenant_modules(app, t, t_seed.get_modules())

            with tenant_test_context(app, t):
                for mod in t_seed.get_modules():
                    ok, _ = can_activate_module(t.id, mod)
                    assert ok is True, f'{slug} should allow {mod}'
            # The tenant is deliberately left behind. Deleting it cascades into
            # phi_audit_logs, which is append-only by design: s2_003_phi_audit_log
            # REVOKEs UPDATE and DELETE from the application role, so the
            # cascade fails with "permission denied for table phi_audit_logs"
            # no matter which tenant is bound. The schema is rebuilt per test
            # session, so the row costs nothing.
