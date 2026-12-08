"""Bundle audit: the surviving large/owner bundles content + activation."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from app.core.module.validators import can_activate_module
from app.core.tenant.models import ProductBundle, Tenant, seed_default_bundles
from app.extensions import db
from app.shared.enums import TenantStatus
from tests.tenant_context import activate_tenant_modules

EXPECTED = {
    'polyclinic': [
        'reception',
        'doctor',
        'nursing',
        'billing',
        'appointments',
        'lab',
        'radiology',
        'pharmacy',
        'emergency',
        'reporting',
        'inventory',
        'portal',
    ],
    'hospital': [
        'reception',
        'doctor',
        'nursing',
        'billing',
        'appointments',
        'lab',
        'radiology',
        'pharmacy',
        'emergency',
        'reporting',
        'inventory',
        'portal',
        'ai_imaging',
        'integration',
    ],
    # Embedded Core Layer auto-provisioned (see the bundle catalog).
    'custom': ['billing', 'reporting'],
}


def _seed():
    if db.session.execute(select(func.count()).select_from(ProductBundle)).scalar() == 0:
        seed_default_bundles()


@pytest.mark.parametrize('slug,modules', list(EXPECTED.items()))
def test_bundle_modules(app, slug, modules):
    _seed()
    with app.app_context():
        b = db.session.execute(select(ProductBundle).filter_by(slug=slug)).scalars().first()
        assert b is not None, f'bundle {slug} missing'
        assert b.get_modules() == modules, f'{slug} modules mismatch'


def test_all_remaining_coexist(app):
    _seed()
    with app.app_context():
        slugs = set(db.session.execute(select(ProductBundle.slug)).scalars().all())
        for slug in EXPECTED:
            assert slug in slugs, f'{slug} not seeded'


def test_custom_is_owner_only(app):
    _seed()
    with app.app_context():
        b = db.session.execute(select(ProductBundle).filter_by(slug='custom')).scalars().first()
        assert b.is_public is False
        assert b.is_active is True
        assert b.max_users is None
        assert b.max_patients is None


@pytest.mark.parametrize('slug', ['polyclinic', 'hospital'])
def test_bundle_activation_sample(app, slug):
    _seed()
    with app.app_context():
        mods = EXPECTED[slug]
        t = Tenant(
            slug=f'audit-{slug}-{int(datetime.now(UTC).timestamp())}',
            name=f'Audit {slug}',
            contact_email='a@t.local',
            status=TenantStatus.ACTIVE,
            product_profile_code=slug,
        )
        db.session.add(t)
        db.session.commit()
        activate_tenant_modules(app, t, mods)
        for m in mods:
            ok, _ = can_activate_module(t.id, m)
            assert ok is True, f'{m} should be allowed in {slug}'
