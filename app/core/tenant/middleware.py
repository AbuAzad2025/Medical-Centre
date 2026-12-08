"""
Tenant Resolution Middleware
Resolves tenant from subdomain, path (/t/<slug>/), or dedicated domain.
Provides TenantPathWSGIMiddleware to rewrite /t/<slug>/... → /...
and set_tenant_context() as the Flask before_request handler.
"""

import logging
from contextlib import contextmanager

from flask import current_app, g, request
from sqlalchemy import func, select
from werkzeug.exceptions import HTTPException

from app.core.tenant.models import Tenant
from app.extensions import db

logger = logging.getLogger(__name__)


class TenantPathWSGIMiddleware:
    """WSGI middleware: rewrites /t/<slug>/<path> → /<path> before Flask routing.

    Stores the resolved slug in environ['tenant.slug'] for later use by
    set_tenant_context().
    """

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        path = environ.get('PATH_INFO', '').strip()
        if path.startswith('/t/'):
            parts = path.split('/')
            if len(parts) >= 3 and parts[2]:
                environ['tenant.slug'] = parts[2]
                environ['PATH_INFO'] = '/' + '/'.join(parts[3:])
                environ['RAW_URI'] = environ.get('RAW_URI', path).replace(f'/t/{parts[2]}', '', 1)
        return self.app(environ, start_response)


class TenantResolutionError(Exception):
    pass


class PlatformTenantMissingError(TenantResolutionError):
    """No platform tenant exists, so a platform-level write cannot be attributed."""


def _get_tenant_by_slug(slug: str) -> Tenant | None:
    """Return login-eligible tenant by slug (active, trial, or pending payment)."""
    from app.shared.enums import TenantStatus

    return (
        db.session.execute(
            select(Tenant).filter(
                Tenant.slug == slug,
                Tenant.status.in_((TenantStatus.ACTIVE, TenantStatus.TRIAL, TenantStatus.PENDING)),
            )
        )
        .scalars()
        .first()
    )


_PENDING_ALLOWED_PREFIXES = (
    '/auth/',
    '/api/billing/',
    '/saas/',
    '/static/',
    '/favicon.ico',
)


def _auto_create_default_tenant() -> Tenant | None:
    """Auto-create a default tenant if TENANT_AUTO_CREATE is enabled and none exist."""
    cfg = current_app.config
    if not cfg.get('TENANT_AUTO_CREATE', False):
        return None
    existing = db.session.execute(select(func.count()).select_from(Tenant)).scalar()
    if existing > 0:
        return db.session.execute(select(Tenant).filter_by(status='ACTIVE')).scalars().first()
    slug = cfg.get('TENANT_DEFAULT_SLUG', 'default')
    name = slug.replace('-', ' ').title()
    contact_email = cfg.get('DEFAULT_ADMIN_EMAIL') or 'admin@localhost'
    tenant = Tenant(
        slug=slug,
        name=name,
        contact_email=contact_email,
        status='ACTIVE',
    )
    db.session.add(tenant)
    db.session.flush()
    return tenant


def _single_install_default_tenant() -> Tenant | None:
    """Return the implicit tenant for a single-install (non-SaaS) deployment.

    In ``single_install`` mode the platform hosts exactly one organisation, so
    there is no slug to resolve from the URL. Without this, ``/auth/*`` is
    tenant-exempt, so no tenant is ever bound, the RLS policy evaluates with an
    empty ``app.tenant_id``, and *every* user lookup returns zero rows — making
    login impossible on a correctly provisioned (non-BYPASSRLS) database.

    Deliberately does nothing in SaaS mode, where an unresolvable tenant must
    stay a 403 rather than silently defaulting to one organisation's data.
    """
    cfg = current_app.config
    if cfg.get('ENABLE_SAAS_MODE', False):
        return None

    # Best-effort by design. This runs on every non-SaaS request, including the
    # unauthenticated health probes, so it must never be the thing that breaks
    # the app: before the first migration there is no `tenants` table at all, and
    # an unmigrated database still has to answer /__health. Mirrors the
    # fail-closed-but-not-fatal handling used elsewhere in this module.
    try:
        slug = cfg.get('TENANT_DEFAULT_SLUG') or 'default'
        tenant = _get_tenant_by_slug(slug)
        if tenant:
            return tenant

        # TENANT_DEFAULT_SLUG did not resolve. Fall back to the first active
        # tenant that is not the SaaS control-plane tenant.
        #
        # Only `tenants` is queried here on purpose: it carries no RLS policy,
        # so it is readable before any tenant is bound. Selecting on `users`
        # instead would deadlock — RLS hides every user row until a tenant is
        # already set, so the lookup could never inform the binding it needs.
        platform_slug = (cfg.get('PLATFORM_TENANT_SLUG') or 'platform').strip().lower()
        return _first_non_platform_tenant(platform_slug)
    except Exception:
        db.session.rollback()
        return None


def _first_non_platform_tenant(platform_slug: str) -> Tenant | None:
    tenants = db.session.execute(select(Tenant).order_by(Tenant.id)).scalars().all()
    for t in tenants:
        if (t.slug or '').strip().lower() == platform_slug:
            continue
        if (t.status or '').strip().lower() != 'active':
            continue
        return t
    return tenants[0] if tenants else None


def resolve_tenant() -> Tenant | None:
    """Resolve current tenant from request context.

    Resolution order (first match wins):
      1. WSGI environ 'tenant.slug' (set by TenantPathWSGIMiddleware for /t/<slug>/ paths)
      2. Subdomain: <slug>.TENANT_BASE_DOMAIN
      3. Dedicated domain: Host header exactly matches tenant.domain
      4. Fallback: auto-create / first-active default when permitted
    """
    cfg = current_app.config
    saas = cfg.get('ENABLE_SAAS_MODE', False)

    # 1. Path-based: /t/<slug>/ (handled by WSGI middleware)
    slug = request.environ.get('tenant.slug')
    if slug:
        tenant = _get_tenant_by_slug(slug)
        if tenant:
            return tenant
        if not saas:
            return None
        raise TenantResolutionError(f'Unknown or inactive tenant slug: {slug}')

    # Non-SaaS mode: only path-based resolution applies
    if not saas:
        return None

    modes = {
        item.strip().lower()
        for item in str(cfg.get('TENANT_RESOLUTION_MODE', 'path')).split(',')
        if item.strip()
    }
    if 'all' in modes:
        modes = {'path', 'subdomain', 'domain'}

    host = (request.headers.get('Host', '') or '').split(':', 1)[0].lower()

    # 2. Subdomain: tenant.example.com
    base_domain = cfg.get('TENANT_BASE_DOMAIN')
    if 'subdomain' in modes and base_domain and host.endswith(f'.{base_domain}'):
        slug = host.replace(f'.{base_domain}', '')
        tenant = (
            db.session.execute(select(Tenant).filter_by(subdomain=slug, status='ACTIVE'))
            .scalars()
            .first()
        )
        if tenant:
            return tenant

    # 3. Dedicated domain
    if 'domain' in modes and host:
        tenant = (
            db.session.execute(select(Tenant).filter_by(domain=host, status='ACTIVE'))
            .scalars()
            .first()
        )
        if tenant:
            return tenant

    # 4. Fallback for SaaS: auto-create default or return first active
    tenant = _auto_create_default_tenant()
    if tenant:
        return tenant

    raise TenantResolutionError('No tenant could be resolved for this request.')


def _tenant_from_authenticated_user() -> Tenant | None:
    """Resolve tenant from session or the logged-in user's ``tenant_id``."""
    try:
        from flask import g, session

        from models.user import User

        tid = session.get('tenant_id')
        if tid:
            return db.session.get(Tenant, int(tid))

        slug = session.get('tenant_slug')
        if slug:
            tenant = _get_tenant_by_slug(slug)
            if tenant:
                return tenant

        user_id = session.get('_user_id')
        if not user_id:
            try:
                from flask_login import current_user

                if current_user.is_authenticated:
                    user_id = current_user.id
                    tid = getattr(current_user, 'tenant_id', None)
                    if tid:
                        return db.session.get(Tenant, tid)
            except Exception:
                pass
        if not user_id:
            return None

        prev_bypass = g.get('_tenant_filter_bypass', False)
        g._tenant_filter_bypass = True
        try:
            user = db.session.get(User, int(user_id))
        finally:
            if prev_bypass:
                g._tenant_filter_bypass = True
            else:
                g.pop('_tenant_filter_bypass', None)

        if user and user.tenant_id:
            return db.session.get(Tenant, user.tenant_id)
    except Exception:
        return None
    return None


def bind_tenant_from_session() -> None:
    """Bind tenant from session keys before Flask-Login user_loader runs.

    The session is authoritative and is applied unconditionally. The early
    return on an already-set ``g.tenant_id`` used to come first, which meant an
    inherited ``g`` — the request reuses the app context under test, so ``g``
    survives from whatever ran before — silently outranked the session. The
    request then ran against the wrong tenant for part of its life: a stale id
    makes bind_tenant_from_session do nothing, and anything read before the
    correct binding is in place is read under the wrong tenant. In production
    ``g`` is fresh per request, so this reordering changes nothing for real
    traffic; it only stops state leaking in.
    """
    from flask import g, session

    tid = session.get('tenant_id')
    if tid:
        tenant = db.session.get(Tenant, int(tid))
        if tenant:
            bind_g_tenant(tenant)
            return

    if g.get('tenant_id'):
        return

    slug = session.get('tenant_slug')
    if slug:
        tenant = _get_tenant_by_slug(slug)
        if tenant:
            bind_g_tenant(tenant)


def bind_g_tenant(tenant: Tenant | None) -> None:
    """Set ``g.tenant_id`` and PostgreSQL RLS session var for a resolved tenant."""
    g.current_tenant = tenant
    g.tenant_id = tenant.id if tenant else None
    g.tenant_slug = tenant.slug if tenant else None
    if not tenant:
        return
    try:
        from sqlalchemy import text

        tid = int(tenant.id)
        db.session.execute(
            text("SELECT set_config('app.tenant_id', :tid, true)"), {'tid': str(tid)}
        )
        db.session.info['_tenant_id'] = tid
    except Exception:
        pass


@contextmanager
def bound_tenant_scope(tenant: Tenant | None):
    """Temporarily bind *tenant* as the RLS subject, restoring the previous one.

    A platform owner is authenticated without a tenant bound, so any write to a
    tenant-scoped table on another tenant's behalf is rejected by the table's
    WITH CHECK policy. The policy is correct; the caller has to name the tenant
    it is acting for.
    """
    prev_g = {k: getattr(g, k, None) for k in ('tenant_id', 'current_tenant', 'tenant_slug')}
    prev_info = db.session.info.get('_tenant_id')
    try:
        bind_g_tenant(tenant)
        yield
    finally:
        from contextlib import suppress

        for k, v in prev_g.items():
            if v is None:
                with suppress(AttributeError):
                    delattr(g, k)
            else:
                setattr(g, k, v)
        if prev_info is None:
            db.session.info.pop('_tenant_id', None)
        else:
            db.session.info['_tenant_id'] = prev_info


@contextmanager
def platform_tenant_scope():
    """Bind the platform tenant for the duration of a platform-level write.

    Resolves the platform tenant by its slug (``PLATFORM_TENANT_SLUG``,
    defaulting to ``platform``) rather than a hard-coded id, and binds it with
    ``bound_tenant_scope`` so ``g``, ``session.info['_tenant_id']`` and the
    connection GUC all move together.

    Binding all three matters. Issuing a bare ``SET app.tenant_id = ...`` is not
    enough: ``tenant_filter`` installs a ``reassert_set_local`` hook that
    re-issues the GUC from ``session.info``/``g`` before every ORM statement, so
    a raw SET is stomped back before the INSERT is evaluated and the WITH CHECK
    clause rejects the row with InsufficientPrivilege. Measured, both directions:

        raw SET app.tenant_id='1'  -> flush FAILED (row rejected)
        bound_tenant_scope(tenant) -> flush OK

    Raises ``PlatformTenantMissingError`` when no platform tenant exists. It
    deliberately does not create one - silently provisioning a tenant from an
    audit write would hide a broken deployment behind a side effect.
    """
    from sqlalchemy import select

    from app.core.tenant.models import Tenant

    try:
        cfg = current_app.config
    except RuntimeError:
        cfg = {}
    slug = (cfg.get('PLATFORM_TENANT_SLUG') or 'platform').strip().lower()

    # `tenants` is a global reference table, so this read is not tenant-scoped.
    tenant = db.session.execute(select(Tenant).filter(Tenant.slug == slug)).scalars().first()
    if tenant is None:
        raise PlatformTenantMissingError(
            f'no tenant with slug {slug!r}; platform-level writes cannot be '
            f'attributed. Seed the platform tenant or set PLATFORM_TENANT_SLUG.'
        )
    with bound_tenant_scope(tenant):
        yield tenant


def set_tenant_context():
    """Flask before_request handler — injects full tenant context into g.

    In non-SaaS mode:
      - Path-based resolution (/t/<slug>/...) still works.
      - Without a tenant slug, all context values are None/empty.
    In SaaS mode:
      - Tenant MUST be resolved (raises 403 otherwise).
      - Module guards will later enforce module-level access.
    Exceptions: owner/super_admin API routes, auth routes bypass tenant requirement.
    """
    cfg = current_app.config
    saas = cfg.get('ENABLE_SAAS_MODE', False)

    # Paths that don't require tenant context
    # Owner routes (/owner/...) are exempt so super_admin can manage the platform
    # Super-admin routes (/super-admin/...) are exempt for cross-tenant administration
    # Auth routes (/auth/...) are exempt so users can login without tenant context
    # Static assets are exempt
    exempt_paths = [
        '/auth/',
        '/static/',
        '/favicon.ico',
        '/robots.txt',
        '/owner/',
        '/super-admin/',
        '/api/saas/',
        '/api/tenants/',
        '/saas/',
        '/api/billing/stripe/',
        '/__health',
        '/health',
        '/metrics',
        '/kiosk/',
        '/pwa/',
        '/privacy-policy',
        '/terms-of-use',
        '/technical-support',
        '/about-system',
        '/_ghost_whoami',
        '/medication/sales/',
        '/medication/print/',
        '/test/',
        '/booking/clinics',
    ]

    is_exempt = request.path in ('/', '/support-platform') or any(
        request.path.startswith(path) for path in exempt_paths
    )

    # MC-005: an explicit tenant in the URL outranks the session. The session
    # binding used to run first and short-circuit this, with two consequences:
    # /t/<slug>/... was served with whatever tenant the session was minted for
    # (so a platform user could never act inside a tenant, and a URL naming
    # tenant B could be answered from tenant A's rows), and a slug that named no
    # tenant was never validated at all. A path that names a tenant is a
    # deliberate choice; the session is the fallback for everything else.
    tenant = None
    if request.environ.get('tenant.slug'):
        try:
            tenant = resolve_tenant()
        except TenantResolutionError as exc:
            if saas:
                from flask import abort

                abort(403, description=str(exc))
        if tenant is not None:
            bind_g_tenant(tenant)

    if tenant is None:
        bind_tenant_from_session()
        tenant = g.get('current_tenant')

    # Check if tenant was bound via fixture (db.session.info['_tenant_id'])
    if tenant is None:
        fixture_tid = db.session.info.get('_tenant_id')
        if fixture_tid:
            tenant = db.session.get(Tenant, fixture_tid)
            if tenant:
                bind_g_tenant(tenant)

    if tenant is None and not is_exempt:
        # Capture request info for use in exception handler
        req_path = request.path
        req_full_path = request.full_path
        req_accept = request.headers.get('Accept', '')
        has_api_key = bool(request.headers.get('X-API-Key'))
        # Skip tenant check for API key requests - let api_middleware handle auth
        if has_api_key:
            return None
        try:
            tenant = resolve_tenant()
        except TenantResolutionError:
            if saas and not g.get('tenant_id'):
                from flask import abort, redirect, url_for

                # For HTML requests, redirect to login instead of 403
                # Check if request wants JSON (API)
                is_api = (
                    req_path.startswith('/api/')
                    or req_path.endswith('/api')
                    or '/api/' in req_path
                    or (req_accept or '').lower().startswith('application/json')
                    or request.is_json
                )
                if is_api:
                    # For API requests without tenant, return 401 (unauthenticated)
                    # instead of 403 (forbidden) since the issue is missing auth
                    abort(401, description='Authentication required')
                # Redirect to login with next parameter for HTML requests
                return redirect(url_for('auth.login', next=req_full_path))

            tenant = None

    if tenant is None:
        tenant = _tenant_from_authenticated_user()

    if tenant is None and not saas:
        # Single-install: one implicit tenant for the whole deployment. This must
        # also run for tenant-exempt paths (/auth/*) or login can never see a user.
        tenant = _single_install_default_tenant()
        if tenant:
            bind_g_tenant(tenant)

    # Module guard paths - let module guards handle access control instead of aborting here
    MODULE_GUARD_PREFIXES = (
        '/lab/',
        '/radiology/',
        '/nurse/',
        '/reception/',
        '/medication/',
        '/finance/',
        '/accountant/',
        '/booking/',
        '/manager/',
        '/barcode/',
        '/patient-education/',
        '/telemedicine/',
        '/clinical-coding/',
        '/specialty-forms/',
        '/referral/',
        '/vaccination/',
        '/pathway/',
        '/cds/',
        '/emar/',
        '/bed/',
        '/or/',
        '/nursing-assessment/',
        '/backup/',
        '/backup-restore/',
        '/ai-imaging/',
        '/dicom/',
        '/fhir/',
        '/sso/',
        '/api/search/',
        '/api/user/',
        '/api/dashboard/',
        '/population-health/',
        '/data-warehouse/',
        '/report-builder/',
        '/quality/',
        '/what-if/',
        '/monitoring/',
        '/security/',
        '/mfa/',
        '/biometric/',
        '/custom-report/',
        '/kiosk/',
        '/doctor/',
        '/emergency/',
    )

    if saas and not is_exempt and tenant is None:
        # Check if this is a module guard path - if so, let the module guard handle access control
        is_module_guard_path = any(request.path.startswith(p) for p in MODULE_GUARD_PREFIXES)
        if is_module_guard_path:
            # Don't abort here - let the module guard handle access control
            pass
        else:
            try:
                from flask_login import current_user

                if not current_user.is_authenticated:
                    g.current_tenant = None
                    g.tenant_id = None
                    g.tenant_slug = None
                    g.enabled_modules = set()
                    g.product_profile = None
                    g.feature_flags = {}
                    return None
            except Exception:
                pass
            from flask import abort

            abort(403, description='No tenant could be resolved for this request.')

    g.enabled_modules = set()
    g.product_profile = None
    g.feature_flags = {}

    if tenant:
        bind_g_tenant(tenant)
        request.environ['tenant.slug'] = tenant.slug

        # R4: Redirect bare tenant-scoped requests to /t/<slug>/ prefix
        # If the user has tenant context but accessed the resource without
        # the /t/<slug>/ path prefix (i.e., the WSGI middleware didn't
        # extract the slug), redirect them to the canonical URL.
        # Only redirect if user is authenticated (login_required will handle unauth).
        # IMPORTANT: Only redirect if the module is active for this tenant.
        # If the module is disabled, let the module guard return 403 instead of redirecting.
        # IMPORTANT: Check for cross-tenant access - if the request path has a different
        # tenant slug than the user's tenant, skip redirect and let cross-tenant check handle it.
        if (
            not request.environ.get('tenant.slug')
            and not is_exempt
            and request.method in ('GET', 'HEAD')
        ):
            try:
                from flask_login import current_user

                if current_user.is_authenticated:
                    # Check if the request path has a different tenant slug (cross-tenant access)
                    # Skip R4 redirect for cross-tenant paths - let enforce_tenant_access handle it
                    path_parts = request.path.strip('/').split('/')
                    if len(path_parts) >= 2 and path_parts[0] == 't':
                        path_tenant_slug = path_parts[1]
                        if path_tenant_slug != (tenant.slug or ''):
                            # Cross-tenant path - skip R4 redirect, let enforce_tenant_access handle
                            pass
                        else:
                            # Same tenant - proceed with module check and redirect
                            # Check if the module for this path is active for this tenant
                            module_name = None
                            for prefix in MODULE_GUARD_PREFIXES:
                                if request.path.startswith(prefix):
                                    module_name = prefix.strip('/').split('/')[0]
                                    break

                            if module_name:
                                try:
                                    from app.core.module.validators import (
                                        get_active_modules_for_tenant,
                                    )

                                    active_modules = get_active_modules_for_tenant(tenant.id)
                                    if module_name not in active_modules:
                                        # Module is disabled - don't redirect, let module guard return 403
                                        pass
                                    else:
                                        from flask import redirect

                                        query = (
                                            request.query_string.decode()
                                            if request.query_string
                                            else ''
                                        )
                                        target = f'/t/{tenant.slug}{request.path}'
                                        if query:
                                            target += f'?{query}'
                                        return redirect(target)
                                except Exception:
                                    pass
                            else:
                                from flask import redirect

                                query = (
                                    request.query_string.decode() if request.query_string else ''
                                )
                                target = f'/t/{tenant.slug}{request.path}'
                                if query:
                                    target += f'?{query}'
                                return redirect(target)
            except Exception:
                pass
    else:
        g.current_tenant = None
        g.tenant_id = None
        g.tenant_slug = None

    if not tenant:
        return None

    # MC-005: enforce tenant-access for authenticated users
    if not is_exempt:
        actor = getattr(g, 'current_user', None)
        if actor is None:
            try:
                from flask_login import current_user

                if current_user.is_authenticated:
                    actor = current_user
            except Exception:
                actor = None
        actor_role = getattr(actor, 'role', None) if actor else None
        # Only the Ghost Mode master (platform_owner) is exempt from pre-enforcement;
        # the ghost middleware re-resolves the impersonated context afterwards.
        # super_admin/owner cross-tenant access is still gated by
        # enforce_tenant_access() via the explicit assumption mechanism.
        if actor_role != 'platform_owner':
            from app.core.tenant.assumption_service import PlatformAssumptionService

            try:
                PlatformAssumptionService.enforce_tenant_access()
            except HTTPException:
                # A real denial. enforce_tenant_access aborts with 403; let that
                # 403 through instead of re-issuing a generic one.
                raise
            except Exception:
                # NOT a denial. This used to be a bare `except Exception`, so a
                # database or ORM failure while reading the current user — an
                # ObjectDeletedError from an expired instance, most often — was
                # reported to the caller as "Cross-tenant access denied". That is
                # a lie with two costs: the real fault never surfaces, and a
                # failure that is not a policy decision gets logged as one.
                # Re-raise it so the error handler and the logs see what
                # actually happened.
                logger.exception(
                    'tenant access enforcement failed for role=%s tenant=%s',
                    actor_role,
                    getattr(tenant, 'id', None),
                )
                raise

    from app.shared.enums import TenantStatus

    if tenant.status == TenantStatus.PENDING:
        if not any(request.path.startswith(p) for p in _PENDING_ALLOWED_PREFIXES):
            from app.shared.http_errors import SubscriptionRequired

            raise SubscriptionRequired('يتطلب الوصول تفعيل الاشتراك قبل استخدام هذه الخدمة.')

    # A suspended or cancelled subscription must not keep working through an
    # already-minted session: the status was only checked at login, so a tenant
    # suspended afterwards kept full access until its users logged out. Billing,
    # support and platform-management paths stay reachable (an owner has to be
    # able to reactivate the tenant).
    if not is_exempt and tenant.status in (TenantStatus.SUSPENDED, TenantStatus.CANCELLED):
        if not any(request.path.startswith(p) for p in _PENDING_ALLOWED_PREFIXES):
            from app.shared.http_errors import SubscriptionRequired

            raise SubscriptionRequired('الاشتراك موقوف أو منتهٍ. تواصل مع إدارة المنصة.')

    # Inject module/feature/profile context
    try:
        from app.core.module.validators import get_active_modules_for_tenant

        g.enabled_modules = get_active_modules_for_tenant(tenant.id)
    except Exception:
        g.enabled_modules = set() if saas else g.enabled_modules

    g.product_profile = tenant.product_profile_code

    try:
        from app.core.tenant.models import TenantFeatureFlag

        flags = (
            db.session.execute(
                select(TenantFeatureFlag).filter_by(tenant_id=tenant.id, is_enabled=True)
            )
            .scalars()
            .all()
        )
        g.feature_flags = {f.feature_key: True for f in flags}
    except Exception:
        g.feature_flags = {}
