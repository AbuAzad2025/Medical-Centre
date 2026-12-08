"""Per-role seat caps for the reception-enabled doctor clinic package.

A ``doctor_clinic_reception`` tenant may hold at most ``DEFAULT_ROLE_SEAT_CAP``
users of any one role. The owner can lift the cap for a role by granting extra
seats from the super-admin control panel; the grant is stored on the tenant's
``settings`` JSON so it is scoped to that tenant only.

Enforcement lives in the tenant persistence guards, so every user-creation and
role-reassignment path is covered rather than just the super-admin form.
"""

from __future__ import annotations

from sqlalchemy import func, select

from app.core.tenant.bundle_catalog import CAPPED_BUNDLE_SLUGS
from app.extensions import db
from app.shared.user_role_policy import normalize_role

DEFAULT_ROLE_SEAT_CAP = 2

# Packages that carry the per-role cap. The bundle is resolved from the active
# subscription line, falling back to the tenant's canonical profile. The list
# lives with the catalog so a new capped bundle is a one-line data change.
CAPPED_PACKAGE_SLUGS = CAPPED_BUNDLE_SLUGS

# Patients are registrations, not staff seats, and platform operators live on
# the platform tenant; neither is limited by a clinic role cap.
EXEMPT_ROLES = frozenset({'patient', 'super_admin', 'owner'})

ADDON_SETTING_KEY = 'role_seat_addons'

ROLE_LABELS_AR = {
    'admin': 'الإدارة',
    'manager': 'مدير المركز',
    'doctor': 'الأطباء',
    'er_doctor': 'أطباء الطوارئ',
    'nurse': 'التمريض',
    'reception': 'الاستقبال',
    'accountant': 'المحاسبة',
    'pharmacist': 'الصيدلية',
    'lab': 'المختبر',
    'radiology': 'الأشعة',
    'emergency': 'الطوارئ',
    'technician': 'الفنيون',
    'user': 'المستخدمون',
}


def package_slug_for_tenant(tenant) -> str | None:
    """Return the tenant's purchased bundle slug, else the canonical profile."""
    try:
        from app.core.saas.legacy_adapter import LegacyEntitlementAdapter

        return LegacyEntitlementAdapter.bundle_slug_for_tenant(tenant)
    except Exception:
        return getattr(tenant, 'product_profile_code', None) or None


def role_seat_addons(tenant) -> dict[str, int]:
    """Extra seats granted per role, read from the tenant's own settings."""
    raw = (getattr(tenant, 'settings', None) or {}).get(ADDON_SETTING_KEY) or {}
    if not isinstance(raw, dict):
        return {}
    addons: dict[str, int] = {}
    for role, seats in raw.items():
        normalized = normalize_role(role)
        try:
            value = int(seats)
        except (TypeError, ValueError):
            continue
        if normalized and value > 0:
            addons[normalized] = value
    return addons


def role_seat_cap(tenant, role: str | None) -> int | None:
    """Effective cap for a role, or None when the package has no role cap."""
    normalized = normalize_role(role)
    if not normalized or normalized in EXEMPT_ROLES:
        return None
    if package_slug_for_tenant(tenant) not in CAPPED_PACKAGE_SLUGS:
        return None
    return DEFAULT_ROLE_SEAT_CAP + role_seat_addons(tenant).get(normalized, 0)


def role_seat_usage(
    tenant_id: int, role: str | None, *, excluding_user_id: int | None = None
) -> int:
    """Count users holding this role (or any alias that normalizes to it) in the tenant."""
    normalized = normalize_role(role)
    if not normalized:
        return 0
    # Collect all raw role values that normalize to the same canonical role
    from app.shared.user_role_policy import _ROLE_ALIASES

    raw_roles = {normalized}
    for raw, canon in _ROLE_ALIASES.items():
        if canon == normalized:
            raw_roles.add(raw)
    from models.user import User

    query = select(func.count(User.id)).where(
        User.tenant_id == tenant_id,
        func.lower(User.role).in_(raw_roles),
    )
    if excluding_user_id is not None:
        query = query.where(User.id != excluding_user_id)
    return int(db.session.execute(query).scalar() or 0)


def enforce_role_seat_cap(
    tenant_id: int, role: str | None, *, excluding_user_id: int | None = None
) -> None:
    """Raise ValueError when one more user of ``role`` would exceed its cap.

    The caller is a persistence guard inside a flush, so the exception reaches
    the route's ``except ValueError`` branch and the admin sees the reason
    instead of a generic failure.
    """
    from app.core.tenant.models import Tenant

    tenant = db.session.get(Tenant, tenant_id)
    if tenant is None:
        return
    cap = role_seat_cap(tenant, role)
    if cap is None:
        return
    used = role_seat_usage(tenant_id, role, excluding_user_id=excluding_user_id)
    if used + 1 <= cap:
        return
    normalized = normalize_role(role) or str(role)
    label = ROLE_LABELS_AR.get(normalized, normalized)
    raise ValueError(
        f'تم بلوغ الحد الأقصى لدور {label}: يُسمح بـ {cap} مستخدمين كحد أقصى. '
        'يمكن للمالك تفعيل مقعد إضافي لهذا الدور من لوحة التحكم.'
    )
