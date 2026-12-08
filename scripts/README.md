# scripts/ — خريطة السكربتات

> التشغيل اليدوي هنا **للتطوير والاختبار فقط**. الإنتاج لا يعتمد على أي سكربت يدوي:
> الإنتاج عبر `docker-compose.prod.yml` / `k8s/`، والاختبار عبر `pytest`.

## المجلدات

| المجلد | الدور |
|---|---|
| `launch/` | مشغّلات التطوير المحلي على ويندوز فقط (ليست للإنتاج) |
| `ci/` | سكربتات بوابات CI |
| `bootstrap/` | تهيئة أولية لقاعدة البيانات والدور التشغيلي |
| `ops/` | عمليات: حزم المنصة، النسخ الاحتياطي، المراقبة، تدقيقات تشغيلية |
| `first_run/` | إعداد أول تشغيل (تطوير أو إنتاج) |
| `audit/` | خط أنابيب تدقيق الصفحات والحزم الحالي |
| `audit/archive/` | سكربتات لمرة واحدة من جلسات سابقة — غير مرجعية، للاطلاع فقط |


## سكربتات الجذر (مصنّفة حسب الغرض)

| الملف | الغرض |
|---|---|
| `_apply_partials.py` | Add breadcrumbs + empty_state + audit_trail to key views. |
| `apm_profiler.py` | APM Query Profiler — PostgreSQL Performance Monitoring |
| `audit_form_submits.py` | Audit ALL POST forms across ALL templates for proper submit handling. |
| `audit_indexes.py` | Index audit — find FK columns missing indexes + unused indexes. |
| `audit_iso_compliance.py` | ISO 27001 / HIPAA / ISO 13606 compliance audit — programmatic verification. |
| `audit_isolation.py` | Verify tenant isolation + RLS enforcement at DB level. |
| `audit_n_plus_1.py` | N+1 query detector — instruments SQLAlchemy via event listeners. |
| `audit_phantom_permissions.py` | Phantom permission auditor — finds has_permission('X') calls in templates |
| `backup_restore.py` | Automated backup/restore for AZAD Medical Centre Platform. |
| `create_demo_tenant.py` | Create a demo tenant with sample data for buyer evaluation. |
| `create_terminology.py` | Create a basic CPT/LOINC terminology file for the medical platform. |
| `create_terminology_csv.py` | Create CPT and LOINC CSV terminology files for the medical platform. |
| `fresh_db_setup.py` | Clean database setup: drop all -> migrate -> seed. |
| `generate_unique_constraint_audit.py` | Generate unique_constraint_audit.json by introspecting the live DB schema. |
| `lock_monitor.py` | Real-Time Lock Monitoring Dashboard |
| `seed_comprehensive.py` | AZAD Medical Centre Platform — Comprehensive Seed Script |
| `seed_load_users.py` | Seed load test users — standalone (no pytest fixtures). |
| `seed_tenant_clinical.py` | Seed clinical demo data for any tenant id already in the DB (idempotent). |
| `seed_tenants.py` | Seed one demo tenant per package with realistic related data. |
| `stress_test.py` | Stress & Concurrency Testing for Payment & Inventory Operations |

## خط أنابيب التدقيق الحالي (`scripts/audit/`)

| الملف | الغرض |
|---|---|
| `analyze_walk.py` | Summarise the walkthrough, separating expected gaps from real defects. |
| `audit_all_packages_ui.py` | Read-only UI audit of all 23 package tenants against http://localhost:8010. |
| `build_final_package_table.py` | Generate the per-package final verification table. |
| `build_page_inventory.py` | Build the comprehensive page/route inventory for the visual audit. |
| `check_encrypted_queries.py` | Encrypted Query Audit - Check for unencrypted sensitive data in queries. |
| `check_inline_styles.py` | Inline Style Ratchet - Check for inline styles and handlers in templates. |
| `clinical_requests.py` | Fresh visit → lab request → radiology request through the real UI. |
| `clinical_walkthrough.py` | Real clinical workflow through the UI: patient → queue → diagnosis → prescription. |
| `collect_strings.py` | غير موثّق |
| `provision_all_packages.py` | Provision one tenant per package through the owner UI (production readiness). |
| `render_inventory_md.py` | Render docs/PAGE_AUDIT/inventory.md from inventory.json. |
| `retry_forbidden.py` | For pages that answered 403 in the main walk, try the other real roles. |
| `template_alignment.py` | Template alignment audit: does every template read only names that exist? |
| `topup_translations.py` | Second pass: translate strings missed by the batch run, one per request. |
| `verify_packages.py` | Verify each package tenant's modules/entitlements against its bundle. |
| `walk_all_packages.py` | Deep walk: every package tenant, every active module, plus negative gating checks. |
| `walk_all_pages.py` | Visual/functional walkthrough of every GET route with real users. |
| `walk_portal.py` | Walk every /portal page as the real patient account created via booking. |

## بوابات CI (`scripts/ci/`)

| الملف | الغرض |
|---|---|
| `audit_rls_coverage.py` | Verify every tenant-scoped table has RLS enabled and enforced. |
| `audit_stale_action_items.py` | Audit the incident-log action-items table for stale entries. |
| `check_coverage_thresholds.py` | Fail CI when coverage drops below the floor the repository holds itself to. |
| `check_no_cjk.py` | CJK Guard - Check for Chinese/Japanese/Korean characters in code and templates. |
| `frontend_asset_audit.py` | Frontend Asset & Inheritance Audit — standalone, no DB. |
| `schema_parity.py` | Schema parity gate: every model change must have a matching migration. |
| `verify_migrations.py` | Verify Alembic migrations can be applied to a fresh database. |
| `verify_rls_enforcement.py` | Verify RLS enforcement (runtime role + proof). |
| `verify_rls_guard_rejection.py` | Verify RLS startup guard rejects superuser. |

## العمليات (`scripts/ops/`)

| الملف | الغرض |
|---|---|
| `audit_bare_except.py` | Bare Exception Audit Script |
| `audit_orphaned_tenant_rows.py` | Audit script to detect orphaned tenant_id=0 rows in tenant-scoped tables. |
| `audit_sqlalchemy_1x_queries.py` | SQLAlchemy 1.x Query Audit Script |
| `bootstrap_platform.py` | Platform bootstrap entrypoint for CI/production deployments. |
| `migrate_sqlalchemy_2x.py` | SQLAlchemy 1.x → 2.0 Automated Query Refactor Script |
| `pre_pilot_verification.py` | Pre-Pilot Deployment Verification — Standalone Runner |

## أول تشغيل (`scripts/first_run/`)

| الملف | الغرض |
|---|---|
| `dev_first_run.py` | First-run setup script for LOCAL DEVELOPMENT. |
| `prod_first_run.py` | First-run setup script for PRODUCTION. |

## التهيئة (`scripts/bootstrap/`)

| الملف | الغرض |
|---|---|
| `setup_runtime_role.py` | Create the dedicated non-superuser runtime application DB role. |

## مشغّلات التطوير (`scripts/launch/`)

| الملف | الغرض |
|---|---|
