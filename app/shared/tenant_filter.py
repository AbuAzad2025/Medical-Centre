"""
Tenant Data Isolation Layer
Auto-injects tenant_id = g.tenant_id into every query/insert/update/delete.

Three hooks:
  1. before_compile (Query) — auto-filters SELECT queries
  2. before_flush (Session) — auto-assigns tenant_id on INSERT + bundle limit check
  3. before_update_delete (Session) — prevents cross-tenant UPDATE/DELETE

Fail-closed: in SaaS mode, queries on tenant-scoped models MUST have a
tenant_id in context or an explicit bypass flag.  Without one, an
AuthorizationError is raised to prevent data leaks.
"""

import logging
from contextlib import suppress
from typing import Any

from flask import current_app, g
from sqlalchemy import event, false
from sqlalchemy.orm import Query
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.sql.elements import TextClause

from app.extensions import db

logger = logging.getLogger(__name__)


class TenantIsolationError(PermissionError):
    """Raised when a tenant-scoped query executes without tenant context in SaaS mode."""


# ---------------------------------------------------------------------------
# GLOBAL TABLE DETECTION
#
# Two-layer dynamic detection:
# 1. Models WITHOUT a 'tenant_id' column → inherently global, no filtering.
# 2. Models WITH 'tenant_id' but listed in _GLOBAL_TENANT_TABLES →
#    cross-tenant by design (e.g., auth tables, tenant registry).
#
# Adding a new model to the database is automatically handled — no manual
# edits to this file needed for new tenant-scoped or global tables.
# ---------------------------------------------------------------------------

# Tables that DO have a tenant_id column but are genuinely cross-tenant and
# must NOT be tenant-filtered.
#
# SCOPE THIS SET DELIBERATELY. Membership has two consequences — no tenant
# filter on reads, and no tenant_id auto-assign on writes — so a table listed
# here must also be exempt from the database RLS policy. If a table is listed
# here while its ``tenant_isolation_*`` policy is enabled+FORCED, the two layers
# contradict each other and every insert from ORM code lands with
# ``tenant_id = NULL``, which the WITH CHECK clause rejects. That is not
# theoretical: seeding the default nursing protocols into ``system_configs``
# raised InsufficientPrivilege and took ``/nurse/dashboard`` down with it.
#
# Two tables are platform-wide because they are infrastructure for the platform
# itself: ``tenants`` (the registry, which has no RLS policy at all) and
# ``platform_audit_logs`` (the audit trail of platform-owner actions, which is
# cross-tenant by definition).
#
# ``system_configs`` and ``branding_settings`` were REMOVED from this set. They
# are read with no explicit tenant filter in ~15 call sites and rely entirely on
# the database policy for scoping, while being written by ORM code — so with the
# "no auto-assign" behaviour the row landed with ``tenant_id = NULL`` and the
# WITH CHECK clause rejected it. Seeding the default nursing protocols into
# ``system_configs`` raised InsufficientPrivilege and took ``/nurse/dashboard``
# down with it.
#
# The six RBAC definition tables (roles, permissions, role_permissions,
# user_permissions, module_permissions, department_permissions) STAY here:
# their rows are platform-wide *definitions* owned by the platform tenant (see
# ``models.permissions._seed_tenant_id``), and every tenant must be able to
# resolve them. Scoping them per tenant silently empties every tenant's
# permission set, which turns ``has_permission()``/``can()`` into a permanent
# False and locks staff out of gated screens.
#
# KNOWN GAP (needs a deliberate decision, not a drive-by fix): because these six
# are unfiltered at the ORM layer while their RLS policy requires a tenant, any
# *runtime* write that does not set ``tenant_id`` explicitly is rejected by the
# database. Seeding is covered (``_seed_tenant_id``); the super-admin
# permissions CRUD routes should be audited to set the platform tenant too.
#
# NOTE: Keep ``scripts/ci/audit_rls_coverage.py`` and
# ``routes/monitoring_routes.py`` in sync — their copies must match this set.
_GLOBAL_TENANT_TABLES = frozenset(
    {
        'tenants',
        'roles',
        'permissions',
        'role_permissions',
        'user_permissions',
        'module_permissions',
        'department_permissions',
        # NOTE: 'departments' is tenant-scoped (NOT global) - auto-assign must
        # fill its tenant_id. Listing it here made every ORM insert land with
        # tenant_id=NULL, which WITH CHECK / NOT NULL reject.
        'platform_audit_logs',  # has tenant_id column but is cross-tenant audit trail
    }
)


def _skip_table(model_class) -> bool:
    """Determine if a model is global (non-tenant-scoped).

    Uses dynamic detection:
    1. If the model lacks a 'tenant_id' mapped column → inherently global.
       No hardcoded table-name list needed — metadata introspection
       automatically handles all tables without tenant_id.
    2. If the model has 'tenant_id' but is in the ``_GLOBAL_TENANT_TABLES``
       allowlist → cross-tenant by design (tenant registry, auth tables,
       system configs, etc.).
    3. Otherwise → tenant-scoped (subject to tenant filtering).
    """
    mapper = getattr(model_class, '__mapper__', None)
    if mapper is None:
        return False  # Can't determine — treat as tenant-scoped (fail-safe)
    if 'tenant_id' not in mapper.columns:
        return True  # No tenant_id column → inherently global
    name = getattr(model_class, '__tablename__', '')
    return name in _GLOBAL_TENANT_TABLES


# ---------------------------------------------------------------------------
# GLOBAL SESSION.GET() GUARD — catch cross-tenant loads from pk lookups
# ---------------------------------------------------------------------------


@event.listens_for(OrmSession, 'loaded_as_persistent')
def _guard_session_get(target, context):
    """Fail-closed guard for ``db.session.get()`` which bypasses the
    ``before_compile`` tenant filter.

    ``session.get(Model, pk)`` does not go through the Query pipeline,
    so the ``tenant_filter_query`` listener cannot intercept it.  This
    listener fires for *every* object the session loads from the database
    (including eager-loaded relationships, deferred columns, and
    ``session.get()`` lookups) and verifies the object's ``tenant_id``
    matches the current context.

    Explicitly skipped:
    - Objects whose model lacks a ``tenant_id`` column (global tables).
    - Objects whose model is in the ``_skip_table()`` allowlist.
    - Operations under ``_tenant_filter_bypass`` (platform / super-admin).
    """
    if _is_tenant_bypass():
        return

    mapper = getattr(target, '__mapper__', None)
    if mapper is None or 'tenant_id' not in mapper.columns:
        return
    if _skip_table(target.__class__):
        return

    tid = _current_tenant_id()
    if tid is None:
        # In SaaS mode, any load of a tenant-scoped object without a
        # tenant context is suspicious — fail closed.
        if _is_saas_mode():
            raise TenantIsolationError(
                f'Tenant-scoped object {target.__class__.__name__}:{getattr(target, "id", "?")} '
                f'loaded without tenant context'
            )
        return

    instance_tid = getattr(target, 'tenant_id', None)
    if instance_tid is not None and instance_tid != tid:
        raise PermissionError(
            f'Cross-tenant access blocked via session.get(): '
            f'{target.__class__.__name__}:{getattr(target, "id", "?")} '
            f'(tenant={instance_tid}) does not belong to current tenant (tenant={tid})'
        )


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _is_saas_mode() -> bool:
    try:
        return current_app.config.get('ENABLE_SAAS_MODE', False)
    except RuntimeError:
        return False


def _current_tenant_id(session=None):
    """Return tenant_id from session.info or Flask g, or None."""
    if session is not None:
        tid = session.info.get('_tenant_id')
        if tid is not None:
            return tid
    try:
        return g.get('tenant_id')
    except RuntimeError:
        return None


def _is_tenant_bypass() -> bool:
    """Check if the current context explicitly bypasses tenant filtering."""
    try:
        return g.get('_tenant_filter_bypass', False)
    except RuntimeError:
        return False


# ---------------------------------------------------------------------------
# MODULE SCOPE — a table no active module touches is out of the tenant's reach
#
# The route guard (services/feature_gate_service.guard_module) already stops a
# module's own routes when the module is switched off. What it does not stop is
# the same data being reached through another module's route: a doctor reading
# the clinic's lab results after the lab module was switched off, or a report
# counting rows the clinic no longer pays for.
#
# The question is not "which module owns this table" but "is any module that
# touches it switched on". The table lists in the registry are not exclusive -
# the doctor writes the prescriptions the pharmacy dispenses, every clinical
# module writes the visit - so a table is only out of reach when NO active
# module touches it.
# ---------------------------------------------------------------------------

_MODULE_SCOPE_CACHE_KEY = '_module_scope_cache'


def _module_scope(tenant_id: int) -> tuple[bool, frozenset[str]]:
    """(inside a module boundary, the modules that are switched on).

    Cached on the session, because the filter asks on every statement and the
    answer changes only when a module is switched on or off. The cache is
    dropped when the module set changes - see ``invalidate_module_scope``.
    """
    cache = db.session.info.get(_MODULE_SCOPE_CACHE_KEY)
    if cache is not None and cache[0] == tenant_id:
        return cache[1], cache[2]

    from app.core.module.validators import get_module_scope_for_tenant

    restricted, active = get_module_scope_for_tenant(tenant_id)
    db.session.info[_MODULE_SCOPE_CACHE_KEY] = (tenant_id, restricted, active)
    return restricted, active


def invalidate_module_scope() -> None:
    """Forget the cached module scope.

    Called wherever the module set changes - the manager's switch and the
    provisioning lifecycle - so the next statement sees the new set rather
    than the one that was true before the switch.
    """
    with suppress(Exception):
        db.session.info.pop(_MODULE_SCOPE_CACHE_KEY, None)


def _table_out_of_scope(entity, tenant_id: int) -> bool:
    """Is this table out of the tenant's reach?

    A table no module touches at all is a cross-cutting table - the audit
    trail, the notifications, the users - and is never restricted.
    """
    table = getattr(entity, '__tablename__', None)
    if not table:
        return False

    # Cross-cutting infrastructure tables every tenant needs regardless of
    # which modules it bought. Departments in particular are claimed by the
    # 'reception' module in the registry, but the doctor, booking and billing
    # flows all need them — a Private Doctor Clinic bundle (doctor/billing/
    # appointments, no reception) must still see its own departments. Without
    # this the department dropdown is empty and no patient/visit can be created.
    if table in _CROSS_CUTTING_TABLES:
        return False

    from app.core.module.registry import get_modules_for_table

    owners = get_modules_for_table(table)
    if not owners:
        return False

    restricted, active = _module_scope(tenant_id)
    if not restricted:
        # The tenant never opted into the module system. It is the
        # single-install clinic, and it keeps everything it has always had.
        return False
    return not (owners & active)


# ---------------------------------------------------------------------------
# 1a. SOFT-DELETE FILTER — every SELECT gets WHERE deleted_at IS NULL
# ---------------------------------------------------------------------------

# Common soft-delete column names (configurable if needed)
_SOFT_DELETE_COLUMNS = frozenset({'deleted_at', 'is_deleted', 'deleted'})


def _model_has_soft_delete(model_class) -> bool:
    """Check if model has a soft-delete column."""
    mapper = getattr(model_class, '__mapper__', None)
    if mapper is None:
        return False
    return any(col.name in _SOFT_DELETE_COLUMNS for col in mapper.columns)


def _get_soft_delete_column(model_class):
    """Return the soft-delete column if it exists."""
    mapper = getattr(model_class, '__mapper__', None)
    if mapper is None:
        return None
    for col in mapper.columns:
        if col.name in _SOFT_DELETE_COLUMNS:
            return col
    return None


def _model_has_tenant_column(model_class) -> bool:
    """Check if the model class has a 'tenant_id' mapped column."""
    mapper = getattr(model_class, '__mapper__', None)
    return mapper is not None and 'tenant_id' in mapper.columns


# Tables that are infrastructure for every tenant, not owned by any one
# module. They are never hidden by the module-scope filter (but are still
# tenant-scoped and RLS-protected).
_CROSS_CUTTING_TABLES: frozenset[str] = frozenset(
    {'departments', 'users', 'tenants', 'system_configs', 'roles', 'permissions'}
)

# Cache: table name -> mapped class (or sentinel ``...`` for not-found).
_TABLE_NAME_TO_CLASS_CACHE: dict[str, Any] = {}


def _get_mapped_class_for_table(table) -> type | None:
    """Resolve a Table / AnnotatedTable to its mapped ORM class."""
    table_name = getattr(table, 'name', None)
    if not table_name:
        return None
    cached = _TABLE_NAME_TO_CLASS_CACHE.get(table_name)
    if cached is not None:
        return cached if cached is not ... else None
    # Lazy population – by query time all models have been imported.
    for mapper in db.Model.registry.mappers:
        lt = getattr(mapper, 'local_table', None)
        if lt is not None and lt.name == table_name:
            cls = mapper.class_
            _TABLE_NAME_TO_CLASS_CACHE[table_name] = cls
            return cls
    _TABLE_NAME_TO_CLASS_CACHE[table_name] = ...
    return None


def _entities_from_statement(statement) -> list[type]:
    """Return deduplicated mapped entity classes referenced by a SELECT.

    Sources:
      1. ``column_descriptions`` – ORM entity projections.
      2. ``_from_obj`` – FROM clauses (scalar counts, subquery targets, etc.).
    """
    entities: list[type] = []
    seen: set[type] = set()

    for desc in getattr(statement, 'column_descriptions', []):
        entity = desc.get('entity')
        if entity is not None and isinstance(entity, type):
            if entity not in seen:
                seen.add(entity)
                entities.append(entity)

    for clause in getattr(statement, '_from_obj', ()):
        # AliasedClass or mapped class passed directly
        mapper = getattr(clause, 'mapper', None)
        if mapper is not None:
            entity = mapper.class_
            if entity not in seen:
                seen.add(entity)
                entities.append(entity)
            continue
        # Plain Table / AnnotatedTable
        table_name = getattr(clause, 'name', None)
        if table_name:
            entity = _get_mapped_class_for_table(clause)
            if entity is not None and entity not in seen:
                seen.add(entity)
                entities.append(entity)

    return entities


def _statement_explicitly_scopes_tenant(statement, entity) -> bool:
    """Return True if the statement's WHERE already constrains entity.tenant_id.

    Callers that explicitly pass ``tenant_id`` in the query are already
    scoped to one tenant, so the fail-closed guard (no tenant context) must
    not reject them.  Works for both ``Select`` statements and legacy
    ``Query`` objects.
    """
    mapper = getattr(entity, '__mapper__', None)
    if mapper is None:
        return False
    if 'tenant_id' not in mapper.columns:
        return True
    table_name = getattr(getattr(mapper, 'local_table', None), 'name', None)
    where = getattr(statement, 'whereclause', None)
    if where is None:
        criteria = getattr(statement, '_where_criteria', None)
        if criteria:
            from sqlalchemy import and_

            where = and_(*criteria)
    if where is None:
        return False

    from sqlalchemy.sql import visitors

    for node in visitors.iterate(where):
        if getattr(node, 'name', None) != 'tenant_id':
            continue
        node_table = getattr(node, 'table', None)
        if node_table is not None:
            if getattr(node_table, 'name', None) == table_name:
                return True
        else:
            return True
    return False


def _check_bundle_limits_on_create(instance, tenant_id):
    """Enforce package max_users / max_patients via EntitlementResolver."""
    from app.core.saas.resolver import EntitlementResolver

    table = instance.__tablename__
    if table == 'users':
        current_count = (
            db.session.execute(
                db.text('SELECT COUNT(*) FROM users WHERE tenant_id = :tid'),
                {'tid': tenant_id},
            ).scalar()
            or 0
        )
        ok, _ = EntitlementResolver.check_limit(tenant_id, 'max_users', current_count, increment=1)
        if not ok:
            cap = EntitlementResolver.get_limit(tenant_id, 'max_users')
            raise ValueError(f'تم تجاوز الحد الأقصى للحزمة: يُسمح بـ {cap} مستخدم كحد أقصى')
    elif table == 'patients':
        current_count = (
            db.session.execute(
                db.text('SELECT COUNT(*) FROM patients WHERE tenant_id = :tid'),
                {'tid': tenant_id},
            ).scalar()
            or 0
        )
        ok, _ = EntitlementResolver.check_limit(
            tenant_id, 'max_patients', current_count, increment=1
        )
        if not ok:
            cap = EntitlementResolver.get_limit(tenant_id, 'max_patients')
            raise ValueError(f'تم تجاوز الحد الأقصى للحزمة: يُسمح بـ {cap} مريض كحد أقصى')


def _check_role_seat_cap_on_create(instance, tenant_id: int) -> None:
    """Enforce the per-role seat cap for capped packages.

    Kept out of ``_check_bundle_limits_on_create`` because the test harness
    neutralises package limits wholesale; the role cap is a product rule, not
    a package-usage check, and must stay live.
    """
    if instance.__tablename__ != 'users':
        return
    from app.shared.role_seat_policy import enforce_role_seat_cap

    enforce_role_seat_cap(tenant_id, getattr(instance, 'role', None))


def _check_role_seat_cap_on_update(instance, tenant_id: int) -> None:
    """Enforce the per-role seat cap when a user's role is reassigned."""
    if instance.__tablename__ != 'users':
        return
    from sqlalchemy import inspect as sa_inspect

    from app.shared.role_seat_policy import enforce_role_seat_cap

    if not sa_inspect(instance).attrs.role.history.has_changes():
        return
    enforce_role_seat_cap(tenant_id, getattr(instance, 'role', None), excluding_user_id=instance.id)


def _assert_table_writable(instance, tenant_id: int) -> None:
    """Refuse a write to a table no active module touches.

    A read of an out-of-scope table answers with no rows, so that a dashboard
    counting a module the clinic does not have answers zero. A write cannot be
    made to answer that way - silently dropping the row would lose the write -
    so it is refused, and the refusal says which table and which modules.
    """
    if not _table_out_of_scope(instance.__class__, tenant_id):
        return

    from app.core.module.registry import get_modules_for_table
    from utils.exceptions import ModuleNotEnabledError

    table = getattr(instance, '__tablename__', '?')
    owners = ', '.join(sorted(get_modules_for_table(table))) or table
    raise ModuleNotEnabledError(
        owners,
        f'لا يمكن الكتابة في جدول [{table}]: لا توجد وحدة مفعلة تتعامل معه',
    )


# ---------------------------------------------------------------------------
# 1. AUTO-FILTER — every SELECT gets WHERE tenant_id = :tenant_id
# ---------------------------------------------------------------------------


@event.listens_for(Query, 'before_compile', retval=True)
def tenant_filter_query(query):
    """Automatically append tenant_id filter to all multi-tenant queries."""
    session = getattr(query, 'session', None)
    tid = _current_tenant_id(session=session)
    if tid is None:
        if _is_saas_mode() and not _is_tenant_bypass():
            for desc in query.column_descriptions:
                entity = desc.get('entity')
                if entity is None or not isinstance(entity, type):
                    continue
                if _skip_table(entity):
                    continue
                if _model_has_tenant_column(entity):
                    # Explicit tenant_id predicates (e.g. filter_by(tenant_id=5))
                    # are already scoped — allow them without a request context.
                    if _statement_explicitly_scopes_tenant(query, entity):
                        continue
                    raise TenantIsolationError(
                        f'Fail-closed: query on tenant-scoped model '
                        f'{entity.__name__} without tenant context in SaaS mode'
                    )
        return query

    # SQLAlchemy disallows adding filters after LIMIT/OFFSET have been applied.
    # Capture and temporarily remove them, inject tenant filters, then restore.
    limit_clause = getattr(query, '_limit_clause', None)
    offset_clause = getattr(query, '_offset_clause', None)
    if limit_clause is not None or offset_clause is not None:
        query = query.limit(None).offset(None)

    out_of_scope = False
    for desc in query.column_descriptions:
        entity = desc.get('entity')
        if entity is None or not isinstance(entity, type):
            continue
        if _skip_table(entity):
            continue
        if _table_out_of_scope(entity, tid):
            # The rows are not the tenant's to read: no active module touches
            # this table. The statement answers with no rows rather than an
            # error, so a dashboard that counts a module the clinic does not
            # have answers zero instead of taking the page down.
            out_of_scope = True
            break
        if _model_has_tenant_column(entity):
            query = query.filter(entity.tenant_id == tid)
        # Soft-delete filter: exclude soft-deleted records
        if _model_has_soft_delete(entity):
            soft_col = _get_soft_delete_column(entity)
            if soft_col is not None:
                # For datetime columns: deleted_at IS NULL
                # For boolean columns: is_deleted = False
                col_type = str(soft_col.type).lower()
                if 'datetime' in col_type or 'timestamp' in col_type or 'date' in col_type:
                    query = query.filter(soft_col.is_(None))
                elif 'boolean' in col_type or 'bool' in col_type:
                    query = query.filter(not soft_col)
                else:
                    query = query.filter(soft_col.is_(None))

    if out_of_scope:
        query = query.filter(false())

    if limit_clause is not None:
        query = query.limit(limit_clause)
    if offset_clause is not None:
        query = query.offset(offset_clause)

    return query


# ---------------------------------------------------------------------------
# 1b. RLS CONTEXT — re-assert SET LOCAL before every ORM statement
#     A prior commit in the same session clears the transaction-scoped
#     SET LOCAL app.tenant_id variable.  Without re-assertion, subsequent
#     lazy-loads, column-refreshes, and ORM-level INSERT/UPDATE/DELETE
#     would fail the RLS USING / WITH CHECK because
#     current_setting('app.tenant_id', true) returns NULL.
# ---------------------------------------------------------------------------


@event.listens_for(OrmSession, 'do_orm_execute')
def tenant_filter_select(orm_execute_state):
    """Tenant filter for ``session.execute(select(...))`` style queries.

    In SQLAlchemy 2.0 the legacy ``Query.before_compile`` event only fires for
    ``session.query(...)`` calls.  New-style ``session.execute(select(...))``
    bypasses it entirely, so tenant isolation is not enforced for those queries.
    This handler replicates the same filtering for ORM SELECT statements
    executed via the 2.0-style ``select()`` API.

    For old-style ``session.query(...)`` calls the ``before_compile`` handler
    already applied the filter; we skip those to avoid double-filtering.
    """
    statement = orm_execute_state.statement

    # Intercept both ORM and Core Select statements
    from sqlalchemy import Select as _SASelect

    if not isinstance(statement, _SASelect):
        return

    session = orm_execute_state.session
    tid = _current_tenant_id(session=session)
    if _is_tenant_bypass():
        return

    # Skip internal SA ORM operations (identity-key reloads after commit,
    # lazy-loads, eager-loads).  These carry ``_sa_orm_load_options`` in
    # execution options and are triggered transparently when accessing
    # expired attributes on already-loaded objects.  Filtering them would
    # break users with NULL tenant_id (platform/owner) whose identity
    # reload query returns no rows, causing ObjectDeletedError.
    if '_sa_orm_load_options' in orm_execute_state.execution_options:
        return

    if tid is None:
        if _is_saas_mode() and not _is_tenant_bypass():
            for entity in _entities_from_statement(statement):
                if _skip_table(entity):
                    continue
                if _model_has_tenant_column(entity):
                    # Explicit tenant_id predicates (e.g. filter_by(tenant_id=5))
                    # are already scoped — allow them without a request context.
                    if _statement_explicitly_scopes_tenant(statement, entity):
                        continue
                    raise TenantIsolationError(
                        f'Fail-closed: query on tenant-scoped model '
                        f'{entity.__name__} without tenant context in SaaS mode'
                    )
        return

    modified = False
    for entity in _entities_from_statement(statement):
        if _skip_table(entity):
            continue
        if _table_out_of_scope(entity, tid):
            # The rows are not the tenant's to read: no active module touches
            # this table. The statement answers with no rows rather than an
            # error, so a dashboard that counts a module the clinic does not
            # have answers zero instead of taking the page down.
            statement = statement.filter(false())
            modified = True
            break
        if _model_has_tenant_column(entity):
            # Skip double-filtering when the caller already scoped tenant_id
            # (e.g. dashboard queries that filter by an explicit tenant param).
            if not _statement_explicitly_scopes_tenant(statement, entity):
                statement = statement.filter(entity.tenant_id == tid)
                modified = True
        if _model_has_soft_delete(entity):
            soft_col = _get_soft_delete_column(entity)
            if soft_col is not None:
                col_type = str(soft_col.type).lower()
                if 'datetime' in col_type or 'timestamp' in col_type or 'date' in col_type:
                    statement = statement.filter(soft_col.is_(None))
                elif 'boolean' in col_type or 'bool' in col_type:
                    statement = statement.filter(not soft_col)
                else:
                    statement = statement.filter(soft_col.is_(None))
                modified = True

    if modified:
        orm_execute_state.statement = statement


@event.listens_for(OrmSession, 'do_orm_execute')
def reassert_set_local(orm_execute_state):
    """Re-assert SET LOCAL app.tenant_id before every ORM statement.

    Catches lazy-loads triggered by expired-attribute access after a
    prior commit, where ``before_flush`` does not fire (no flush occurs
    for a plain SELECT).
    """
    # Skip raw text clauses to avoid recursive dispatch —
    # our own session.execute(db.text("SET LOCAL …")) triggers
    # do_orm_execute, which would re-enter this handler.
    if isinstance(orm_execute_state.statement, TextClause):
        return
    # Skip re-assertion for statements touching only global/platform tables
    # (no tenant_id filtering needed) — avoids polluting RLS state for
    # platform queries like system_configs/branding_settings.
    try:
        _ents = _entities_from_statement(orm_execute_state.statement)
        if _ents and all(_skip_table(e) or not _model_has_tenant_column(e) for e in _ents):
            return
    except Exception:
        pass

    tid = _current_tenant_id(session=orm_execute_state.session)
    # SET LOCAL is PostgreSQL-specific; skip on SQLite etc.
    dialect = getattr(db.engine, 'dialect', None)
    if dialect is None or dialect.name != 'postgresql':
        return
    if tid is None:
        # No tenant context — explicitly clear any stale GUC so that
        # RLS policies see a clean state (empty string means "no tenant"
        # and will not match any tenant_id since they're positive ints).
        try:
            orm_execute_state.session.execute(db.text("SET LOCAL app.tenant_id = ''"))
        except Exception as exc:
            logger.exception('RESET app.tenant_id failed in reassert_set_local')
            raise TenantIsolationError(
                'RESET app.tenant_id failed: tenant context cannot be cleared'
            ) from exc
        return
    try:
        orm_execute_state.session.execute(
            db.text(f"SET LOCAL app.tenant_id = '{tid}'"),
        )
    except Exception as exc:
        # A statement that ran after a failed flush is the interesting case:
        # the transaction is already aborted, so PostgreSQL refuses the SET LOCAL
        # and this handler would replace the real cause - a uniqueness
        # violation, say - with a tenant isolation error. That is how a
        # refused prescription ended up looking like a permissions problem.
        # When the session is in a failed state, let the original error stand.
        if getattr(orm_execute_state.session, 'is_active', True) is False:
            logger.exception(
                'SET LOCAL app.tenant_id = %s failed on an already-aborted '
                'transaction; the original error is the real cause',
                tid,
            )
            raise
        logger.exception(
            'SET LOCAL app.tenant_id = %s failed in reassert_set_local',
            tid,
        )
        raise TenantIsolationError(
            f'SET LOCAL re-assertion failed: tenant context cannot be applied (tenant_id={tid})'
        ) from exc


# ---------------------------------------------------------------------------
# 2. AUTO-ASSIGN — every INSERT gets tenant_id = g.tenant_id
# ---------------------------------------------------------------------------


@event.listens_for(db.session.__class__, 'before_flush')
def auto_assign_tenant(session, flush_context, instances):
    """Auto-assign tenant_id to newly created records before flush.

    Ticket 5: Background jobs and tenant context fail-closed.
    When no tenant context is available, tenant-scoped records (models with
    tenant_id that are NOT in the global-model allowlist) must NOT silently
    persist with tenant_id=NULL. Only explicitly documented global models
    may be created without tenant context.
    """
    tid = _current_tenant_id(session=session)
    if tid is None:
        # Fail-closed: any tenant-scoped new record without explicit tenant_id
        # must raise an error, unless it is a proven global model or bypass is active.
        if not _is_tenant_bypass():
            for instance in session.new:
                mapper = getattr(instance, '__mapper__', None)
                if mapper is None:
                    continue
                if 'tenant_id' not in mapper.columns:
                    continue
                if _skip_table(instance.__class__):
                    continue
                if getattr(instance, 'tenant_id', None) is None:
                    raise TenantIsolationError(
                        f'Tenant-scoped record {instance.__class__.__name__} created without tenant context'
                    )
        return

    # Re-assert SET LOCAL — the previous transaction's commit (if any) cleared it,
    # so the RLS WITH CHECK on the coming INSERT would see NULL and fail.
    # Only applies to PostgreSQL; skip on SQLite etc.
    dialect = getattr(db.engine, 'dialect', None)
    if dialect is not None and dialect.name == 'postgresql':
        try:
            session.execute(db.text(f"SET LOCAL app.tenant_id = '{tid}'"))
        except Exception as exc:
            logger.exception(
                'SET LOCAL app.tenant_id = %s failed in auto_assign_tenant',
                tid,
            )
            raise TenantIsolationError(
                'SET LOCAL re-assertion during flush failed: tenant context '
                f'cannot be applied (tenant_id={tid})'
            ) from exc

    for instance in session.new:
        mapper = getattr(instance, '__mapper__', None)
        if mapper is None:
            continue
        if 'tenant_id' not in mapper.columns:
            continue
        if _skip_table(instance.__class__):
            continue
        if not _is_tenant_bypass():
            _assert_table_writable(instance, tid)
        if getattr(instance, 'tenant_id', None) is None:
            instance.tenant_id = tid
        # Enforce bundle limits after tenant_id assignment (skip if bypass)
        if not _is_tenant_bypass() and instance.__tablename__ in ('users', 'patients'):
            _check_bundle_limits_on_create(instance, tid)
            _check_role_seat_cap_on_create(instance, tid)


# ---------------------------------------------------------------------------
# 3. CROSS-TENANT GUARD — prevent UPDATE/DELETE across tenants
# ---------------------------------------------------------------------------


def _cross_tenant_check(session, is_delete=False):
    """Guard against cross-tenant UPDATE/DELETE on dirty/deleted objects."""
    if _is_tenant_bypass():
        return  # platform-level or background worker with explicit bypass
    tid = _current_tenant_id(session=session)
    if tid is None:
        return  # super-admin or single-tenant — skip

    target = session.deleted if is_delete else session.dirty
    for instance in target:
        mapper = getattr(instance, '__mapper__', None)
        if mapper is None:
            continue
        if 'tenant_id' not in mapper.columns:
            continue
        if _skip_table(instance.__class__):
            continue
        _assert_table_writable(instance, tid)
        instance_tid = getattr(instance, 'tenant_id', None)
        if instance_tid is not None and instance_tid != tid:
            raise PermissionError(
                f'Cross-tenant {(is_delete and "DELETE") or "UPDATE"} blocked: '
                f'{instance.__class__.__name__} (tenant={instance_tid}) '
                f'does not belong to current tenant (tenant={tid})'
            )


def _check_bundle_limits_on_update(instance, tenant_id):
    """Check max_users/max_patients when reactivating User or Patient."""
    from app.core.saas.resolver import EntitlementResolver

    table = instance.__tablename__
    if table == 'users':
        current_count = (
            db.session.execute(
                db.text('SELECT COUNT(*) FROM users WHERE tenant_id = :tid'),
                {'tid': tenant_id},
            ).scalar()
            or 0
        )
        ok, _ = EntitlementResolver.check_limit(tenant_id, 'max_users', current_count)
        if not ok:
            cap = EntitlementResolver.get_limit(tenant_id, 'max_users')
            raise ValueError(f'تم تجاوز الحد الأقصى للحزمة: يُسمح بـ {cap} مستخدم كحد أقصى')
    elif table == 'patients':
        current_count = (
            db.session.execute(
                db.text('SELECT COUNT(*) FROM patients WHERE tenant_id = :tid'),
                {'tid': tenant_id},
            ).scalar()
            or 0
        )
        ok, _ = EntitlementResolver.check_limit(tenant_id, 'max_patients', current_count)
        if not ok:
            cap = EntitlementResolver.get_limit(tenant_id, 'max_patients')
            raise ValueError(f'تم تجاوز الحد الأقصى للحزمة: يُسمح بـ {cap} مريض كحد أقصى')


@event.listens_for(db.session.__class__, 'before_flush')
def cross_tenant_guard(session, flush_context, instances):
    """Prevent cross-tenant UPDATE/DELETE in the same before_flush.

    This runs after auto_assign_tenant in the same flush cycle.
    The check order matters: we first assign tenant_id to new objects,
    then verify existing objects belong to the current tenant.
    Also checks bundle limits on dirty User/Patient objects.
    """
    _cross_tenant_check(session, is_delete=False)
    _cross_tenant_check(session, is_delete=True)

    # Check bundle limits on dirty (updated) User/Patient instances (skip if bypass)
    if not _is_tenant_bypass():
        tid = _current_tenant_id(session=session)
        if tid is not None:
            for instance in session.dirty:
                if instance.__tablename__ in ('users', 'patients'):
                    _check_bundle_limits_on_update(instance, tid)
                    _check_role_seat_cap_on_update(instance, tid)


def register_tenant_listeners():
    """Idempotent registration of all tenant isolation listeners.
    All listeners are registered via @event.listens_for decorators above.
    This function exists for explicit documentation and testing.
    """
    pass
