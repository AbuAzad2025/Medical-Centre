"""
Tenant Models — multi-tenancy foundation
"""

import json
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.core.tenant.bundle_catalog import BUNDLE_CATALOG
from app.extensions import db
from app.shared.enums import StorageMode, SubscriptionType, TenantStatus
from utils.db_safety import safe_commit


class Tenant(db.Model):
    """Every customer/organization is a Tenant."""

    __tablename__ = 'tenants'

    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(80), unique=True, nullable=False, index=True)
    name = db.Column(db.String(200), nullable=False)
    name_ar = db.Column(db.String(200), nullable=True)
    domain = db.Column(db.String(255), nullable=True, index=True)  # dedicated domain
    subdomain = db.Column(db.String(80), nullable=True, unique=True, index=True)  # tenant.azad.com
    contact_email = db.Column(db.String(120), nullable=False)
    contact_phone = db.Column(db.String(20), nullable=True)
    tax_number = db.Column(db.String(50), nullable=True)

    status = db.Column(db.Enum(TenantStatus), default=TenantStatus.PENDING, nullable=False)
    storage_mode = db.Column(db.Enum(StorageMode), default=StorageMode.LOCAL, nullable=False)

    # Product Profile
    # Free-form profile code string: normally the slug of the ProductBundle the
    # tenant was provisioned from. Runtime validation is against
    # _PRODUCT_PROFILE_SEED keys.
    product_profile_code = db.Column(db.String(40), nullable=True, default=None, index=True)

    # Subscription
    subscription_type = db.Column(db.Enum(SubscriptionType), nullable=True)
    subscription_start = db.Column(db.Date, nullable=True)
    subscription_end = db.Column(db.Date, nullable=True)
    grace_period_end = db.Column(db.Date, nullable=True)

    # Plan link (optional, for SaaS billing)
    plan_id = db.Column(
        db.Integer, db.ForeignKey('subscription_plans.id'), nullable=True, index=True
    )

    # Branding
    logo_url = db.Column(db.String(255), nullable=True)
    primary_color = db.Column(db.String(7), default='#0d6efd', nullable=True)

    # Per-tenant settings (JSON)
    settings = db.Column(db.JSON, nullable=True, default=dict)

    # تمكين الحجز العام من الهبوط (يتم تفعيله من قبل المالك لكل حزمة)
    general_booking_enabled = db.Column(db.Boolean, default=False, nullable=False)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Relationships
    modules = db.relationship(
        'TenantModule', back_populates='tenant', cascade='all, delete-orphan', lazy='selectin'
    )
    users = db.relationship('User', back_populates='tenant', lazy='select')

    def is_active_and_paid(self) -> bool:
        if self.status not in (TenantStatus.ACTIVE, TenantStatus.TRIAL):
            return False
        if self.subscription_end:
            from datetime import date

            if date.today() > self.subscription_end:
                return bool(self.grace_period_end and date.today() <= self.grace_period_end)
        return True

    def __repr__(self):
        return f'<Tenant {self.slug}>'


class SubscriptionPlan(db.Model):
    """SaaS / perpetual plan definitions."""

    __tablename__ = 'subscription_plans'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    name_ar = db.Column(db.String(100), nullable=True)
    billing_type = db.Column(db.Enum(SubscriptionType), nullable=False)
    base_price = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), default='SAR', nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    # JSON list of module names included
    modules_included = db.Column(db.Text, nullable=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    tenants = db.relationship('Tenant', backref='plan', lazy='select')


class TenantSubscriptionHistory(db.Model):
    """Audit trail of subscription changes."""

    __tablename__ = 'tenant_subscription_history'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(
        db.Integer, db.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False, index=True
    )
    action = db.Column(
        db.String(50), nullable=False
    )  # ACTIVATE, RENEW, UPGRADE, DOWNGRADE, SUSPEND
    old_plan_id = db.Column(db.Integer, nullable=True)
    new_plan_id = db.Column(db.Integer, nullable=True)
    amount_paid = db.Column(db.Numeric(12, 2), nullable=True)
    performed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)


class SupportTicket(db.Model):
    """Support tickets raised by tenant users / super admins."""

    __tablename__ = 'support_tickets'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(
        db.Integer, db.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=True, index=True
    )
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    assigned_to = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)

    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category = db.Column(
        db.String(50), default='general', nullable=False
    )  # general, billing, technical, feature
    priority = db.Column(
        db.String(20), default='medium', nullable=False
    )  # low, medium, high, critical
    status = db.Column(
        db.String(20), default='open', nullable=False
    )  # open, in_progress, resolved, closed

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )
    resolved_at = db.Column(db.DateTime, nullable=True)

    tenant = db.relationship('Tenant', backref='support_tickets', lazy='select')


class PlatformAuditLog(db.Model):
    """Audit trail for owner / super_admin actions on the platform itself."""

    __tablename__ = 'platform_audit_logs'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    tenant_id = db.Column(
        db.Integer, db.ForeignKey('tenants.id', ondelete='SET NULL'), nullable=True, index=True
    )

    action = db.Column(
        db.String(50), nullable=False
    )  # CREATE_TENANT, SUSPEND, RENEW, UPDATE_PLAN, etc.
    entity_type = db.Column(db.String(50), nullable=False)  # tenant, plan, user, system
    entity_id = db.Column(db.Integer, nullable=True)
    details = db.Column(db.Text, nullable=True)  # JSON / human-readable

    ip_address = db.Column(db.String(45), nullable=True)
    user_agent = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)


class ResourceUsage(db.Model):
    """Per-tenant resource consumption snapshot."""

    __tablename__ = 'resource_usage'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(
        db.Integer, db.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False, index=True
    )
    recorded_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)

    # Core resources
    db_size_mb = db.Column(db.Numeric(12, 2), default=0, nullable=False)
    storage_mb = db.Column(db.Numeric(12, 2), default=0, nullable=False)
    api_calls_24h = db.Column(db.Integer, default=0, nullable=False)
    active_users_24h = db.Column(db.Integer, default=0, nullable=False)

    # Extended resources for bundle limits
    total_users = db.Column(db.Integer, default=0, nullable=False)
    total_patients = db.Column(db.Integer, default=0, nullable=False)
    total_visits = db.Column(db.Integer, default=0, nullable=False)
    total_prescriptions = db.Column(db.Integer, default=0, nullable=False)
    total_lab_requests = db.Column(db.Integer, default=0, nullable=False)
    total_radiology_requests = db.Column(db.Integer, default=0, nullable=False)
    total_appointments = db.Column(db.Integer, default=0, nullable=False)
    total_invoices = db.Column(db.Integer, default=0, nullable=False)

    tenant = db.relationship('Tenant', backref='resource_snapshots', lazy='select')

    def to_dict(self) -> dict:
        return {
            'recorded_at': self.recorded_at.isoformat() if self.recorded_at else None,
            'db_size_mb': float(self.db_size_mb),
            'storage_mb': float(self.storage_mb),
            'api_calls_24h': self.api_calls_24h,
            'active_users_24h': self.active_users_24h,
            'total_users': self.total_users,
            'total_patients': self.total_patients,
            'total_visits': self.total_visits,
            'total_prescriptions': self.total_prescriptions,
            'total_lab_requests': self.total_lab_requests,
            'total_radiology_requests': self.total_radiology_requests,
            'total_appointments': self.total_appointments,
            'total_invoices': self.total_invoices,
        }

    @classmethod
    def record_snapshot(cls, tenant_id: int) -> 'ResourceUsage':
        """Record a new resource usage snapshot for a tenant.

        Captures counts from live DB tables:
          - total_users, total_patients, total_visits, total_prescriptions
          - total_lab_requests, total_radiology_requests
          - total_appointments, total_invoices
          - active_users_24h (users logged in within 24h — approximated from User.updated_at)
          - db_size_mb (estimated from PG catalog when available, else 0)
          - storage_mb (from file_uploads when available, else 0)
          - api_calls_24h (incremented externally via track_api_call())
        """
        from datetime import datetime, timedelta

        from models.invoice import Invoice
        from models.lab_request import LabRequest
        from models.medication import Prescription
        from models.online_booking import OnlineBooking
        from models.patient import Patient
        from models.radiology_request import RadiologyRequest
        from models.user import User
        from models.visit import Visit

        cutoff = datetime.now(UTC) - timedelta(hours=24)

        # DB size estimation from PostgreSQL catalog when available
        db_size_mb = 0
        try:
            result = db.session.execute(
                db.text("""
                    SELECT COALESCE(SUM(pg_total_relation_size(quote_ident(t.tablename))), 0)
                    FROM pg_tables t
                    WHERE t.schemaname = 'public'
                """)
            ).scalar()
            db_size_mb = round(float(result) / (1024 * 1024), 2) if result else 0
        except Exception:
            db_size_mb = 0

        # Storage from file_uploads
        storage_mb = 0
        try:
            from models.file_management import FileUpload

            total_bytes = db.session.execute(
                select(db.func.coalesce(db.func.sum(FileUpload.file_size), 0)).filter(
                    FileUpload.tenant_id == tenant_id
                )
            ).scalar()
            storage_mb = round(float(total_bytes) / (1024 * 1024), 2)
        except Exception:
            storage_mb = 0

        # Active users in last 24h
        active_users = db.session.execute(
            select(func.count())
            .select_from(User)
            .filter(User.tenant_id == tenant_id, User.updated_at >= cutoff)
        ).scalar()

        snapshot = cls(
            tenant_id=tenant_id,
            db_size_mb=db_size_mb,
            storage_mb=storage_mb,
            active_users_24h=active_users,
            total_users=db.session.execute(
                select(func.count()).select_from(User).filter_by(tenant_id=tenant_id)
            ).scalar(),
            total_patients=db.session.execute(
                select(func.count()).select_from(Patient).filter_by(tenant_id=tenant_id)
            ).scalar(),
            total_visits=db.session.execute(
                select(func.count()).select_from(Visit).filter_by(tenant_id=tenant_id)
            ).scalar(),
            total_prescriptions=db.session.execute(
                select(func.count()).select_from(Prescription).filter_by(tenant_id=tenant_id)
            ).scalar(),
            total_lab_requests=db.session.execute(
                select(func.count()).select_from(LabRequest).filter_by(tenant_id=tenant_id)
            ).scalar(),
            total_radiology_requests=db.session.execute(
                select(func.count()).select_from(RadiologyRequest).filter_by(tenant_id=tenant_id)
            ).scalar(),
            total_appointments=db.session.execute(
                select(func.count()).select_from(OnlineBooking).filter_by(tenant_id=tenant_id)
            ).scalar(),
            total_invoices=db.session.execute(
                select(func.count()).select_from(Invoice).filter_by(tenant_id=tenant_id)
            ).scalar(),
        )
        db.session.add(snapshot)
        safe_commit(db.session, error_message='database commit failed', reraise=True)
        return snapshot


class TenantFeatureFlag(db.Model):
    """Per-tenant feature flags for fine-grained control."""

    __tablename__ = 'tenant_feature_flags'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(
        db.Integer, db.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False, index=True
    )
    feature_key = db.Column(db.String(80), nullable=False, index=True)
    is_enabled = db.Column(db.Boolean, default=False, nullable=False)
    module_name = db.Column(db.String(50), nullable=True, index=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    __table_args__ = (db.UniqueConstraint('tenant_id', 'feature_key', name='uq_tenant_feature'),)

    tenant = db.relationship('Tenant', backref='feature_flags', lazy='select')

    def __repr__(self):
        return f'<TenantFeatureFlag {self.tenant_id}:{self.feature_key}={self.is_enabled}>'


class TenantModuleSetting(db.Model):
    """Per-tenant module-level settings (JSON config)."""

    __tablename__ = 'tenant_module_settings'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(
        db.Integer, db.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False, index=True
    )
    module_name = db.Column(db.String(50), nullable=False, index=True)
    settings_json = db.Column(db.Text, nullable=True)  # JSON blob for module config

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'module_name', name='uq_tenant_module_setting'),
    )

    tenant = db.relationship('Tenant', backref='module_settings', lazy='select')


# ═══════════════════════════════════════════════════════════════
# SEED DATA ONLY — used ONLY by seed_default_bundles() below.
# All runtime lookups go through ProductBundle (DB table). The catalog itself
# lives in bundle_catalog.py so this profile seed and the ProductBundle rows
# are derived from the same dict and cannot drift apart.
# ═══════════════════════════════════════════════════════════════
_PRODUCT_PROFILE_SEED: dict[str, dict] = {
    slug: {
        'modules': list(defn['modules']),
        'dashboard_route': defn['dashboard_route'],
        'description_ar': defn['description_ar'],
        'bundle_slug': slug,
        'max_users': defn['max_users'],
        'max_patients': defn['max_patients'],
    }
    for slug, defn in BUNDLE_CATALOG.items()
}


def get_default_modules_for_profile(profile_code: str) -> list[str]:
    """Get default modules from ProductBundle (DB). Falls back to seed data."""
    try:
        bundle = get_bundle_for_profile(profile_code)
        if bundle:
            return bundle.get_modules()
    except Exception:
        pass
    profile = _PRODUCT_PROFILE_SEED.get(profile_code)
    return list(profile['modules']) if profile else []


def get_dashboard_for_profile(profile_code: str) -> str:
    """Get dashboard route from ProductBundle (DB). Falls back to seed data."""
    try:
        bundle = get_bundle_for_profile(profile_code)
        if bundle and bundle.get_modules():
            from app.core.module.registry import get_module_metadata

            meta = get_module_metadata(bundle.get_modules()[0])
            if meta and meta.default_route:
                return meta.default_route
    except Exception:
        pass
    profile = _PRODUCT_PROFILE_SEED.get(profile_code)
    return profile['dashboard_route'] if profile else '/'


class ProductBundle(db.Model):
    """Product bundle — sellable package of modules with pricing and limits."""

    __tablename__ = 'product_bundles'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    name_ar = db.Column(db.String(100), nullable=False)
    slug = db.Column(db.String(50), unique=True, nullable=False, index=True)
    description_ar = db.Column(db.Text, nullable=True)

    # Pricing
    monthly_price = db.Column(db.Numeric(12, 2), default=0, nullable=False)
    yearly_price = db.Column(db.Numeric(12, 2), default=0, nullable=False)
    setup_fee = db.Column(db.Numeric(12, 2), default=0, nullable=False)
    currency = db.Column(db.String(3), default='SAR', nullable=False)

    # Modules included (JSON array of module names from MODULE_REGISTRY)
    modules = db.Column(db.Text, nullable=False)  # JSON array

    # Limits
    max_users = db.Column(db.Integer, nullable=True)  # NULL = unlimited
    max_patients = db.Column(db.Integer, nullable=True)  # NULL = unlimited
    storage_gb = db.Column(db.Integer, nullable=True)  # NULL = unlimited
    api_calls_per_month = db.Column(db.Integer, nullable=True)  # NULL = unlimited

    # Status
    is_public = db.Column(db.Boolean, default=True, nullable=False)  # visible in storefront
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    # Profile linkage (maps to Tenant.product_profile_code)
    profile_code = db.Column(db.String(50), nullable=True, index=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    def get_modules(self) -> list[str]:
        """Return list of module names from JSON."""
        try:
            return json.loads(self.modules) if self.modules else []
        except Exception:
            return []

    def set_modules(self, modules: list[str]):
        """Store module list as JSON."""
        self.modules = json.dumps(modules)

    def get_price(self, billing_type: str) -> Decimal:
        """Return price for billing type (monthly/yearly)."""
        if billing_type == 'yearly':
            return self.yearly_price
        return self.monthly_price

    def is_unlimited(self, resource: str) -> bool:
        """Check if a resource is unlimited."""
        return getattr(self, resource, None) is None

    def __repr__(self):
        return f'<ProductBundle {self.slug}>'


def _apply_bundle_fields(bundle: ProductBundle, slug: str, defn: dict) -> None:
    bundle.name = defn['name']
    bundle.name_ar = defn['name_ar']
    bundle.description_ar = defn['description_ar']
    bundle.monthly_price = defn['monthly_price']
    bundle.yearly_price = defn['yearly_price']
    bundle.setup_fee = defn['setup_fee']
    bundle.currency = 'SAR'
    bundle.max_users = defn['max_users']
    bundle.max_patients = defn['max_patients']
    bundle.storage_gb = defn['storage_gb']
    bundle.api_calls_per_month = defn['api_calls_per_month']
    bundle.is_public = defn['is_public']
    bundle.is_active = True
    bundle.profile_code = slug
    if slug == 'custom':
        # The owner composes this bundle; only an empty row gets the core floor.
        if not bundle.get_modules():
            bundle.set_modules(list(defn['modules']))
    else:
        bundle.set_modules(list(defn['modules']))


def seed_default_bundles() -> None:
    """Upsert the commercial catalog.

    Idempotent: a second run applies the same values.
    """
    for slug, defn in BUNDLE_CATALOG.items():
        existing = db.session.execute(select(ProductBundle).filter_by(slug=slug)).scalars().first()
        if existing is not None:
            _apply_bundle_fields(existing, slug, defn)
            continue
        bundle = ProductBundle(slug=slug)
        _apply_bundle_fields(bundle, slug, defn)
        db.session.add(bundle)

    safe_commit(db.session, error_message='database commit failed', reraise=True)


def get_bundle_for_profile(profile_code: str) -> ProductBundle | None:
    """Get ProductBundle linked to a profile code."""
    return (
        db.session.execute(
            select(ProductBundle).filter_by(profile_code=profile_code, is_active=True)
        )
        .scalars()
        .first()
    )


def check_tenant_limits(tenant_id: int) -> dict[str, bool]:
    """Check if tenant is within package limits via EntitlementResolver."""
    from app.core.saas.resolver import EntitlementResolver

    tenant = db.session.get(Tenant, tenant_id)
    if not tenant:
        return {'users_ok': True, 'patients_ok': True, 'storage_ok': True, 'api_ok': True}

    usage = EntitlementResolver.check_usage_limits(tenant_id)
    return {
        'users_ok': usage['users_ok'],
        'patients_ok': usage['patients_ok'],
        'storage_ok': usage['storage_ok'],
        'api_ok': usage['api_ok'],
    }


class PlatformTenantAssumption(db.Model):
    """Audited tenant assumption by platform users (MC-005).

    A super_admin or owner may explicitly assume a tenant identity for
    cross-tenant support, configuration, or troubleshooting.  Assumptions
    are time-bound, audited, and must be explicitly created via the
    owner API before the user can access tenant-scoped routes.
    """

    __tablename__ = 'platform_tenant_assumptions'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    assumed_tenant_id = db.Column(
        db.Integer, db.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False, index=True
    )
    assumed_by = db.Column(
        db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True
    )
    reason = db.Column(db.String(500), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=True)
    revoked_at = db.Column(db.DateTime, nullable=True)
    revoked_by = db.Column(
        db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True
    )
    revoke_reason = db.Column(db.String(500), nullable=True)

    user = db.relationship('User', foreign_keys=[user_id], lazy='select')
    assumed_tenant = db.relationship('Tenant', foreign_keys=[assumed_tenant_id], lazy='select')
    creator = db.relationship('User', foreign_keys=[assumed_by], lazy='select')
    revoker = db.relationship('User', foreign_keys=[revoked_by], lazy='select')

    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'user_id': self.user_id,
            'assumed_tenant_id': self.assumed_tenant_id,
            'assumed_by': self.assumed_by,
            'reason': self.reason,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'revoked_at': self.revoked_at.isoformat() if self.revoked_at else None,
            'revoked_by': self.revoked_by,
            'revoke_reason': self.revoke_reason,
        }


class NotificationRule(db.Model):
    """Owner-configured notification triggers (email/webhook)."""

    __tablename__ = 'notification_rules'

    id = db.Column(db.Integer, primary_key=True)
    event_type = db.Column(
        db.String(50), nullable=False
    )  # subscription_expiry, trial_ending, high_resource, ticket_new
    channel = db.Column(db.String(20), default='email', nullable=False)  # email, webhook, sms
    target = db.Column(db.String(255), nullable=False)  # email address or webhook URL
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    template_subject = db.Column(db.String(255), nullable=True)
    template_body = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(UTC), nullable=False)
