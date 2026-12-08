"""
Dashboard Routing Service — Strict Role + Bundle Scoped Routing
Maps user role to dashboard endpoint ONLY if the required module is active in tenant.
"""

from flask import current_app, g

from app.core.module.registry import MODULE_REGISTRY

ROLE_TO_MODULE_MAP = {
    'doctor': 'doctor',
    'er_doctor': 'emergency',
    'pharmacist': 'pharmacy',
    'reception': 'reception',
    'receptionist': 'reception',
    'lab': 'lab',
    'lab_tech': 'lab',
    'radiology': 'radiology',
    'emergency': 'emergency',
    'nurse': 'nursing',
    'accountant': 'billing',
    'manager': 'reporting',
    'owner': 'owner',
    'super_admin': 'owner',
    'platform_owner': 'owner',
    'patient': 'portal',
    'technician': 'lab',
    'tenant_admin': 'billing',
}

MODULE_TO_DASHBOARD_ENDPOINT = {
    'reception': 'reception.dashboard',
    'doctor': 'doctor.dashboard',
    'pharmacy': 'medication.dashboard',
    'lab': 'lab.dashboard',
    'radiology': 'radiology.dashboard',
    'emergency': 'emergency.dashboard',
    'nursing': 'nurse.dashboard',
    'billing': 'accountant.dashboard',
    'reporting': 'manager.dashboard',
    'owner': 'owner.owner_dashboard',
    'portal': 'portal.dashboard',
    'appointments': 'booking.dashboard',
}


def get_active_modules_for_current_tenant() -> set:
    """Get active modules for current tenant from g context or session."""
    # First try g context (set by middleware)
    enabled = getattr(g, 'enabled_modules', None)
    if enabled:
        return enabled

    # Fallback: try to get from session (useful during login before middleware runs)
    try:
        from flask import session

        tenant_id = session.get('tenant_id')
        if tenant_id:
            from app.core.module.validators import get_active_modules_for_tenant

            return get_active_modules_for_tenant(int(tenant_id))
    except Exception:
        pass

    return set()


def resolve_dashboard_for_user(user, tenant_id: int | None = None) -> str:
    """
    Resolve the correct dashboard endpoint for a user based on:
    1. User's role
    2. Tenant's active modules (from g.enabled_modules)

    Accepts either a user object (with .role attribute) or a role string.
    Returns the Flask endpoint name (e.g., 'doctor.dashboard')
    If role doesn't match active modules, returns 'main.package_restricted'
    """
    # Extract role from user object or use string directly
    if hasattr(user, 'role'):
        user_role = user.role
        if tenant_id is None:
            tenant_id = getattr(user, 'tenant_id', None)
    else:
        user_role = user

    if not user_role:
        return 'auth.login'

    # Platform owners (super_admin, owner, platform_owner) always go to owner dashboard
    if user_role in ('super_admin', 'owner', 'platform_owner'):
        return 'owner.owner_dashboard'

    # Patients use the portal when their package includes it. Solo clinics
    # without a portal module still have the appointment dashboard, so send
    # them there instead of dropping them on an entitled 403 page.
    if user_role == 'patient':
        tid = tenant_id or getattr(g, 'tenant_id', None)
        try:
            from services.feature_gate_service import FeatureGateService

            if tid and FeatureGateService.module_enabled(int(tid), 'portal'):
                return 'portal.dashboard'
        except Exception:
            pass
        return 'booking.dashboard_portal'

    # Tenant admin / manager: route to bundle's primary dashboard (strict bundle isolation)
    if user_role in ('admin', 'manager', 'tenant_admin'):
        try:
            tid = tenant_id or getattr(g, 'tenant_id', None)
            if tid:
                from app.core.tenant.models import Tenant, get_bundle_for_profile
                from app.extensions import db as _db

                t = _db.session.get(Tenant, int(tid)) if str(tid).isdigit() else None
                if t and t.product_profile_code:
                    bundle = get_bundle_for_profile(t.product_profile_code)
                    if bundle:
                        mods = bundle.get_modules()
                        # A center without a doctor module (standalone lab or
                        # radiology) has reception as its front desk, not its
                        # clinical core: land on the diagnostic worklist
                        # instead of the reception dashboard.
                        if 'doctor' not in mods:
                            mods = [
                                m
                                for m in mods
                                if m not in ('reception', 'appointments', 'billing', 'reporting')
                            ] or bundle.get_modules()
                        # Map bundle's first clinical module to dashboard
                        for mod in mods:
                            ep = MODULE_TO_DASHBOARD_ENDPOINT.get(mod)
                            if ep:
                                return ep
                        # Fallback to first module's dashboard
                        if mods:
                            ep = MODULE_TO_DASHBOARD_ENDPOINT.get(mods[0])
                            if ep:
                                return ep
                        # For custom bundle (billing + reporting): go to finance dashboard
                        if 'billing' in mods:
                            return 'accountant.dashboard'
        except Exception:
            pass

    # Get required module for this role
    required_module = ROLE_TO_MODULE_MAP.get(user_role)
    if not required_module:
        current_app.logger.warning(f"Unknown role '{user_role}'")
        return 'main.package_restricted'

    # Check if required module is active in tenant
    active_modules = get_active_modules_for_current_tenant()

    if required_module in active_modules:
        endpoint = MODULE_TO_DASHBOARD_ENDPOINT.get(required_module)
        if endpoint:
            return endpoint

    # Role's required module is not active - access denied
    current_app.logger.info(
        f'Access denied: role={user_role} requires module={required_module} '
        f'but active_modules={active_modules}'
    )
    return 'main.package_restricted'


def get_package_restricted_context(user) -> dict:
    """Build context for package_restricted template."""
    role = getattr(user, 'role', 'unknown') if user else 'unknown'
    active_modules = get_active_modules_for_current_tenant()
    required_module = ROLE_TO_MODULE_MAP.get(role)

    required_module_ar = None
    if required_module:
        meta = MODULE_REGISTRY.get(required_module)
        if meta:
            required_module_ar = meta.name_ar

    return {
        'user_role': role,
        'active_modules': sorted(active_modules) if active_modules else [],
        'required_module': required_module,
        'required_module_ar': required_module_ar,
    }
