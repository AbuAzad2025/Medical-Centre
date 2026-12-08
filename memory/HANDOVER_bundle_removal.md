# تسليم موضوع: الحذف النهائي للحزم الـ13 المتقاعدة

**التاريخ:** 2026-12-07 · **الحالة:** ✅ نُفِّذ · **الأولوية:** إزالة كاملة «بلا أثر» بطلب المالك.

## السياق
المالك لم يبع أي حزمة بعد، وكل المستأجرين الداخليين تجريبيون، ويريد إزالة الـ13 حزمة
المتقاعدة نهائياً (لا مجرد إخفائها من البيع).

## الحزم الـ13 (من `DEPRECATED_BUNDLE_SLUGS`)
```
billing_only · small_clinic · lab_with_reception · walkin_clinic ·
radiology_with_reception · clinic_with_lab · clinic_with_radiology ·
standalone_emergency · diagnostic_center · nursing_home · community_clinic ·
urgent_care · multi_department_center
```

## مبدأ أساسي: دفعة واحدة
كل التعديلات تُطبَّق معاً ثم تُشغَّل الاختبارات. ممنوع ترك الشجرة بين حالتين
(مرجع محذوف وآخر باقٍ = فشل استيراد عند أول طلب).

## خريطة المراجع (تحقق 2026-12-07)

### الرموز `DEPRECATED_BUNDLE_SLUGS` / `LEGACY_PROFILE_DEFAULTS`
| الملف | الموضع |
|---|---|
| `app/core/tenant/bundle_catalog.py` | تعريفهما (~سطر 225 حتى النهاية) + ذكرهما في docstring أعلى الملف |
| `app/core/tenant/models.py` | استيرادهما (13-14) · بديلان في `get_default_modules_for_profile` (476) و`get_dashboard_for_profile` (492) · حلقة `_retire_deprecated_bundles` (608) |
| `app/core/saas/legacy_adapter.py` | الاستيراد والبديل في `_bundle_allows_capability` (95-105) |
| `tests/test_deprecated_bundles.py` | الاختبار بكامله — يُحذف |

### الرمز `multi_department_center` (~40 موضعاً)
- إنتاج: `seeds/production_baseline.py:158` (مستأجر المنصة الافتراضي) ·
  `app/core/tenant/models.py:135` (خريطة canonical) · `app/shared/enums.py:49` (قيمة Enum).
- اختبارات: `tests/tenant_context.py` (102،121) · `tests/_isolated_tenant.py:34` ·
  `tests/clinical/test_prescription_hard_stop_e2e.py:88` · `tests/test_critical_edge_cases.py:190` ·
  `tests/test_platform_tenant_assumption.py:50` · `tests/test_routes_owner.py:102` ·
  `tests/test_tenant_rls.py:53` · `tests/unit/test_owner_routes_coverage.py` (1239، 2882، 2893، 2918، 3657) ·
  `tests/test_product_profile_consistency.py:18`.
- سكربتات قديمة (audit/seed): `scripts/seed_23_tenants.py` · `scripts/seed_load_users.py` ·
  `scripts/first_run/dev_first_run.py` · `tools/scenario_gen/platform_admin_templates.py` ·
  `scripts/audit/audit_all_packages_ui.py` · `scripts/audit/provision_audit_users.py` ·
  `scripts/audit/provision_all_packages.py` · `scripts/audit/archaeological_audit.py`.

## خطة التنفيذ المقترحة
1. اختر حزمة بديلة للمنصة (مثل `hospital` أو `custom`) وحدّث `seeds/production_baseline.py`،
   وأعد ربط المستأجرين المحليين الحاليين في قاعدة التطوير.
2. احذف الكتلتين من `bundle_catalog.py` وحدّث docstring الرأس.
3. نظّف `models.py`: الاستيراد، البديلان، و`_retire_deprecated_bundles`/`sync_bundle_catalog`
   (ابحث عن مستدعيها قبل الحذف)، وخريطة `canonical_profile_for` إن قررت إزالة الأسماء نهائياً
   (احذر: القيم المخزّنة في `tenants.product_profile_code` قد لا تزال تحملها).
4. نظّف `legacy_adapter.py`.
5. حدّث الاختبارات المذكورة أعلاه (استبدل الرمز بحزمة سارية أو احذف ما فقد معناه)، واحذف
   `tests/test_deprecated_bundles.py`.
6. حدّث أو احذف سكربتات audit/seed التي تذكر الحزم المتقاعدة.
7. التحقق:
   - `ruff check . && ruff format --check . && mypy app/ routes/ services/ models/ utils/`
   - اختبارات الحزم: `pytest tests/test_*bundles*.py tests/test_*bundle_isolation*.py tests/test_multi_layer_isolation.py tests/test_role_functional_isolation.py tests/unit/test_package*.py -q` (كانت 262/262 خضراء قبل التغيير).
   - الجولة الكاملة قبل الإغلاق.

## نقاط خطر يجب مراعاتها
- `LEGACY_PROFILE_DEFAULTS` هي ما يمنع مستأجراً قديماً من الدخول بلا وحدات؛ إذا حُذفت وبقي
  أي مستأجر على رمز قديم سيتعرض لرفض صفحات. لذا الخطوة 1 قبل الحذف.
- `canonical_profile_for` تعمل على قيم مخزّنة، وليست فقط على الكتالوج.
- لا تشغّل الاختبارات أثناء تعديل الشجرة.

## البيئة (عند الاستئناف)
- PostgreSQL 18.6 داخل WSL2. إن لم يعمل: `wsl -u root -e pg_ctlcluster 18 main start`.
- تمرير المنافذ WSL→ويندوز غير مستقر على هذا الجهاز؛ عند الحاجة شغّل:
  `wsl -u root -e python3 /mnt/c/Users/azad1/AppData/Local/Temp/opencode/tcp_forward.py`
  واستخدم `172.21.107.109:15432` (يعرف العنوان بـ `wsl hostname -I`).
- احفظ سجلات التشغيل على `C:` لا `D:` (طلب المالك، والقرص D: أعطى أخطاء I/O أثناء الكتابة).
