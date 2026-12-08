"""Catalog consolidation verification: public set, entitlements, seat caps."""

from sqlalchemy import func, select

from app.core.saas.models import Package, PackageVersion, PackageVersionEntitlement
from app.core.saas.seed import seed_packages_from_product_bundles
from app.core.tenant.bundle_catalog import BUNDLE_CATALOG, CAPPED_BUNDLE_SLUGS
from app.core.tenant.models import ProductBundle, Tenant, seed_default_bundles
from app.extensions import db
from app.shared.role_seat_policy import DEFAULT_ROLE_SEAT_CAP, role_seat_cap

PUBLIC_SLUGS = {slug for slug, d in BUNDLE_CATALOG.items() if d['is_public']}


class TestCatalogShape:
    def test_exactly_nine_public_bundles_plus_custom(self, app, rollback_db):
        seed_default_bundles()
        with app.app_context():
            public = set(
                db.session.execute(
                    select(ProductBundle.slug).filter_by(is_public=True, is_active=True)
                )
                .scalars()
                .all()
            )
            assert public == PUBLIC_SLUGS
            assert len(public) == 10
            custom = (
                db.session.execute(select(ProductBundle).filter_by(slug='custom')).scalars().first()
            )
            assert custom is not None and custom.is_public is False

    def test_seed_is_idempotent(self, app, rollback_db):
        seed_default_bundles()
        with app.app_context():
            before = db.session.execute(select(func.count()).select_from(ProductBundle)).scalar()
        seed_default_bundles()
        with app.app_context():
            after = db.session.execute(select(func.count()).select_from(ProductBundle)).scalar()
        assert before == after

    def test_profile_seed_matches_bundle_rows(self, app, rollback_db):
        seed_default_bundles()
        with app.app_context():
            for slug, defn in BUNDLE_CATALOG.items():
                bundle = (
                    db.session.execute(select(ProductBundle).filter_by(slug=slug)).scalars().first()
                )
                assert bundle is not None, f'{slug} missing from product_bundles'
                assert bundle.get_modules() == defn['modules']
                assert bundle.name_ar == defn['name_ar']
                assert float(bundle.monthly_price) == defn['monthly_price']


class TestPackageEntitlements:
    def test_entitlements_match_bundle_modules(self, app, rollback_db):
        seed_default_bundles()
        with app.app_context():
            seed_packages_from_product_bundles()
            for slug, defn in BUNDLE_CATALOG.items():
                package = db.session.execute(select(Package).filter_by(slug=slug)).scalars().first()
                assert package is not None, f'package {slug} missing'
                version = (
                    db.session.execute(
                        select(PackageVersion)
                        .filter_by(package_id=package.id)
                        .order_by(PackageVersion.id)
                    )
                    .scalars()
                    .first()
                )
                entitled_modules = set(
                    db.session.execute(
                        select(PackageVersionEntitlement.module_name).filter_by(
                            package_version_id=version.id
                        )
                    )
                    .scalars()
                    .all()
                )
                assert entitled_modules == set(defn['modules']), (
                    f'{slug} entitlements {sorted(entitled_modules)} != {sorted(defn["modules"])}'
                )


class TestSeatCapCoverage:
    def test_capped_bundles_enforce_two_per_role(self):
        for slug in CAPPED_BUNDLE_SLUGS:
            tenant = Tenant(slug=f'cap-{slug}', name='Cap', contact_email='c@t.local')
            tenant.product_profile_code = slug
            assert role_seat_cap(tenant, 'doctor') == DEFAULT_ROLE_SEAT_CAP
            assert role_seat_cap(tenant, 'pharmacist') == DEFAULT_ROLE_SEAT_CAP

    def test_owner_addon_lifts_only_that_role(self):
        tenant = Tenant(slug='cap-addon', name='Cap', contact_email='c@t.local')
        tenant.product_profile_code = 'doctor_clinic_full'
        tenant.settings = {'role_seat_addons': {'lab': 3}}
        assert role_seat_cap(tenant, 'lab') == DEFAULT_ROLE_SEAT_CAP + 3
        assert role_seat_cap(tenant, 'doctor') == DEFAULT_ROLE_SEAT_CAP

    def test_large_centers_are_not_capped(self):
        for slug in ('polyclinic', 'hospital', 'custom'):
            tenant = Tenant(slug=f'nocap-{slug}', name='NoCap', contact_email='c@t.local')
            tenant.product_profile_code = slug
            assert role_seat_cap(tenant, 'doctor') is None
