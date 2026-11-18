"""Production baseline seeder.

Seeds the canonical module registry into ``module_definitions`` and creates
the master ``platform_owner`` account. Idempotent — safe to run repeatedly.
"""

from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import insert, select, text
from sqlalchemy.exc import IntegrityError

from app.core.module.models import ModuleDefinition
from app.core.module.registry import MODULE_REGISTRY
from app.core.tenant.models import Tenant
from app.extensions import db
from models.pricing import ServicePrice
from models.user import User

from . import tenant_bypass

# 14 application modules (everything except the internal 'owner' entry).
APPLICATION_MODULES = [name for name in MODULE_REGISTRY if name != 'owner']

from utils.seed_manifest import resolve_admin_password  # noqa: E402

MASTER_USERNAME = 'azad'

PLATFORM_TENANT_SLUG = 'platform'
PLATFORM_TENANT_NAME = 'Platform'


def _bind_seed_tenant(tenant) -> None:
    """Bind *tenant* as the active context for the current transaction.

    Seeding runs outside a request, so nothing has set ``g.tenant_id``. The ORM
    tenant filter re-asserts ``app.tenant_id`` before every statement from
    ``g``/``session.info``; with both empty it asserts the empty string, and the
    ``users``/``permissions``/``roles`` RLS policies then reject the very rows
    this seeder is inserting. Binding makes the insert admissible and keeps the
    fail-closed guarantee intact (rows still cannot cross tenants).
    """
    from flask import g

    g.tenant_id = tenant.id
    g.current_tenant = tenant
    g.tenant_slug = tenant.slug
    db.session.info['_tenant_id'] = tenant.id
    db.session.execute(
        text("SELECT set_config('app.tenant_id', :tid, false)"),
        {'tid': str(tenant.id)},
    )


@contextmanager
def platform_tenant_scope():
    """Bind the platform tenant for the duration of a seed operation, then restore.

    Writing a row into an RLS-protected table requires the session GUC to equal
    that row's ``tenant_id``, so seeding must bind a tenant. It must NOT leave
    that binding behind: ``g.tenant_id`` / ``session.info['_tenant_id']`` drive
    the ORM tenant filter for the rest of the process, and a caller that already
    had a tenant bound (a test fixture, a request, a tenant-provisioning flow)
    would silently have it replaced by the platform tenant. That regression
    made every other tenant's rows invisible and broke duplicate-patient
    detection.

    Usage::

        with platform_tenant_scope() as tenant:
            ...  # writes here are attributed to the platform tenant
        # previous tenant context is fully restored here
    """
    from flask import g

    had_g = 'tenant_id' in g
    prev_g_id = g.get('tenant_id')
    prev_current = g.get('current_tenant')
    prev_slug = g.get('tenant_slug')
    prev_info = db.session.info.get('_tenant_id')

    tenant = _resolve_platform_tenant()
    _bind_seed_tenant(tenant)
    try:
        yield tenant
    finally:
        if had_g:
            g.tenant_id = prev_g_id
        else:
            g.pop('tenant_id', None)
        g.current_tenant = prev_current
        g.tenant_slug = prev_slug
        if prev_info is None:
            db.session.info.pop('_tenant_id', None)
        else:
            db.session.info['_tenant_id'] = prev_info
        # Re-assert the restored tenant (or clear it) so the next statement
        # evaluates the policies against the right tenant.
        try:
            if prev_info is None:
                db.session.execute(text('RESET app.tenant_id'))
            else:
                db.session.execute(
                    text("SELECT set_config('app.tenant_id', :tid, false)"),
                    {'tid': str(prev_info)},
                )
        except Exception:
            db.session.rollback()


def platform_tenant_row():
    """Return the platform tenant row, resolved deterministically.

    The ``platform`` slug if it exists, else the lowest-id tenant — which is
    what ``_resolve_platform_tenant`` lands on for a database that predates the
    slug, and on a fresh install where ``platform`` is the first tenant created.

    Deliberately unlike ``_resolve_platform_tenant``, which prefers whatever
    tenant happens to be bound. A caller that needs "the platform tenant" (the
    user loader resolving a super_admin, a test binding a platform fixture) must
    not get an arbitrary tenant that happens to be in context, so the bound
    tenant is not consulted here.

    Returns ``None`` on a database with no tenants at all; it never creates one.
    """
    session = db.session
    tenant = session.execute(select(Tenant).filter_by(slug=PLATFORM_TENANT_SLUG)).scalars().first()
    if tenant is not None:
        return tenant
    return session.execute(select(Tenant).order_by(Tenant.id)).scalars().first()


def _resolve_platform_tenant():
    """Return the tenant that owns the master platform account.

    Prefers the currently-bound tenant context, then the first existing tenant,
    and finally creates a dedicated ``platform`` tenant on a fresh database —
    so the master account always satisfies the NOT NULL ``tenant_id`` contract.
    The resolved tenant is bound into the session (see ``_bind_seed_tenant``).
    """
    from flask import g

    tid = g.get('tenant_id') or db.session.info.get('_tenant_id')
    if tid is not None:
        tenant = db.session.execute(select(Tenant).filter_by(id=tid)).scalars().first()
        if tenant is not None:
            _bind_seed_tenant(tenant)
            return tenant
    tenant = db.session.execute(select(Tenant).order_by(Tenant.id)).scalars().first()
    if tenant is not None:
        _bind_seed_tenant(tenant)
        return tenant
    tenant = Tenant(
        slug=PLATFORM_TENANT_SLUG,
        name=PLATFORM_TENANT_NAME,
        contact_email='platform@medical.system',
        status='ACTIVE',
        product_profile_code='multi_department_center',
    )
    db.session.add(tenant)
    db.session.flush()
    _bind_seed_tenant(tenant)
    return tenant


def seed_module_definitions(session=None):
    """Upsert every application module into ``module_definitions``."""
    session = session or db.session
    with tenant_bypass():
        created = 0
        for name, meta in MODULE_REGISTRY.items():
            if name == 'owner':
                continue
            if db.session.execute(select(ModuleDefinition).filter_by(name=name)).scalars().first():
                continue
            session.add(
                ModuleDefinition(
                    name=meta.name,
                    name_ar=meta.name_ar,
                    category=meta.category,
                    description=getattr(meta, 'description_ar', None),
                    is_active=True,
                )
            )
            created += 1
        session.commit()
    return created


def seed_bed_rates(session=None, tenant=None, *, tenant_id=None, connection=None):
    """Seed the per-bed-type nightly rate card for *tenant* (idempotent).

    Nothing priced a bed. ``Bed`` carries a descriptive ``bed_type`` and no
    money, and ``ServicePrice`` covered services and doctors only, so an ICU bed
    and a standard bed in the same ward billed identically - a ward had no way to
    charge for acuity at all.

    ``service_prices`` is tenant-scoped and its RLS policy admits only rows
    naming the bound tenant, so these rates are per-tenant by necessity, not by
    preference: a ``tenant_id IS NULL`` row is rejected with
    InsufficientPrivilege, and the platform scope cannot write them either.

    Pass *connection* (with ``app.tenant_id`` already set on it) to seed outside
    the request session. The test harness needs that: ``rollback_db`` binds the
    shared session to a connection it rolls back on teardown, so a session commit
    is discarded and the seeder reports ``created=7`` over an empty table.
    """
    if tenant_id is None:
        if tenant is None:
            raise ValueError(
                'seed_bed_rates requires tenant or tenant_id; service_prices is '
                'RLS-scoped and admits no global rows'
            )
        tenant_id = getattr(tenant, 'id', tenant)

    # service_code -> (name, price). Kept as data rather than code so the card
    # can be reviewed by whoever owns the tariff.
    RATES = {
        'BED': ('أسرّة عامة', '100.00'),
        'BED_STANDARD': ('سرير عادي', '150.00'),
        'BED_PRIVATE': ('سرير خاص', '300.00'),
        'BED_ICU': ('سرير عناية مكثفة', '800.00'),
        'BED_NICU': ('سرير عناية حديثي ولداين', '700.00'),
        'BED_ISOLATION': ('سرير عزل', '450.00'),
        'BED_EMERGENCY': ('سرير طوارئ', '200.00'),
    }

    if connection is not None:
        present = {
            row[0]
            for row in connection.execute(
                select(ServicePrice.service_code).where(
                    ServicePrice.tenant_id == tenant_id,
                    ServicePrice.service_code.in_(list(RATES)),
                )
            )
        }
        now = datetime.now(UTC)
        for code, (name_ar, price) in RATES.items():
            if code in present:
                continue
            connection.execute(
                insert(ServicePrice.__table__).values(
                    tenant_id=tenant_id,
                    service_name=name_ar,
                    # service_type carries a CHECK constraint; a bed night is not
                    # one of consultation/lab_test/radiology_scan/medication/
                    # procedure/emergency, so it is 'other'.
                    service_type='other',
                    service_code=code,
                    base_price=price,
                    cash_price=price,
                    description=f'Nightly bed rate for {code}',
                    requires_doctor=False,
                    requires_department=False,
                    is_active=True,
                    effective_from=now,
                    created_at=now,
                    updated_at=now,
                )
            )
        return len(RATES) - len(present)

    session = session or db.session
    created = 0
    for code, (name_ar, price) in RATES.items():
        existing = (
            session.execute(select(ServicePrice).filter_by(tenant_id=tenant_id, service_code=code))
            .scalars()
            .first()
        )
        if existing:
            continue
        session.add(
            ServicePrice(
                tenant_id=tenant_id,
                service_name=name_ar,
                # service_type carries a CHECK constraint; a bed night is not
                # one of consultation/lab_test/radiology_scan/medication/
                # procedure/emergency, so it is 'other'.
                service_type='other',
                service_code=code,
                base_price=price,
                cash_price=price,
                description=f'Nightly bed rate for {code}',
                requires_doctor=False,
                requires_department=False,
                is_active=True,
            )
        )
        created += 1
    # Commit on the engine, not the scoped session. ``rollback_db`` binds the
    # shared session to a connection it rolls back on teardown, so a session
    # commit can be discarded afterwards - the seeder reports ``created=7`` and
    # the table stays empty. A separate connection commits for real.
    session.commit()
    return created


def seed_master_account(session=None):
    """Ensure the platform-owner master account exists (idempotent).

    The password is derived from the current date in the format
    ``a per-process generated value``. An explicit ``PLATFORM_ADMIN_PASSWORD`` is
    honoured so an operator can drive a deployment from a secret store.
    On every run, the password is updated to the date-derived value.
    """
    session = session or db.session
    with tenant_bypass():
        existing = (
            db.session.execute(select(User).filter_by(username=MASTER_USERNAME)).scalars().first()
        )
        if existing:
            # Update role, active flags, AND password on every deployment.
            changed = False
            if existing.role != 'platform_owner':
                existing.role = 'platform_owner'
                changed = True
            if not existing.is_active:
                existing.is_active = True
                changed = True
            # Always update the password to the date-derived value on every run.
            new_password = resolve_admin_password()
            existing.set_password(new_password)
            changed = True
            if changed:
                session.commit()
            return existing

        master = User(
            username=MASTER_USERNAME,
            email='azad@medical.system',
            full_name='Platform Owner (Azad)',
            role='platform_owner',
            tenant_id=_resolve_platform_tenant().id,
            is_active=True,
        )
        master.set_password(resolve_admin_password())
        session.add(master)
        try:
            session.commit()
        except IntegrityError:
            # ``users`` enforces UNIQUE (tenant_id, username). The pre-check
            # above runs through the tenant-filtered ORM, so it can miss a row
            # that already exists for this tenant when the platform bootstrap
            # and this seeder run in the same process. Re-read and converge
            # instead of aborting the whole first-run.
            session.rollback()
            existing = (
                db.session.execute(select(User).filter_by(username=MASTER_USERNAME))
                .scalars()
                .first()
            )
            if existing is None:
                raise
            return existing
        return master


def run(app=None):
    """Standalone entry point: ``python -m seeds.production_baseline``."""
    if app is None:
        from app_factory import create_app

        app = create_app()
    with app.app_context():
        seed_module_definitions()
        master = seed_master_account()
        # service_prices is RLS-scoped, so nightly bed rates can only be
        # written for a bound tenant. Seed the card once per tenant on a
        # dedicated connection (the shared session may be rolled back by a
        # caller such as the test harness). Calling seed_bed_rates() with no
        # tenant raised ValueError and made this entry point unusable.
        tenant_ids = [row[0] for row in db.session.execute(select(Tenant.id)).all()]
        for tid in tenant_ids:
            with db.engine.begin() as conn:
                conn.execute(
                    text("SELECT set_config('app.tenant_id', :tid, false)"),
                    {'tid': str(tid)},
                )
                seed_bed_rates(tenant_id=tid, connection=conn)
        return master


if __name__ == '__main__':
    run()
