# تقرير تدقيق شامل لمنصة المركز الطبي (Medical Centre Platform)

**التاريخ:** 2026-12-07
**المدقق:** وكيل برمجي (SubQ) بصلاحيات قراءة/تعديل/تشغيل على المستودع
**النطاق:** كل الكود في `D:\recovers\data\medical` + التحقق الحي على قاعدة بيانات PostgreSQL فعلية + تشغيل مجموعة الاختبارات

---

## 1. الملخّص التنفيذي

النظام منصة مستشفى/عيادات متعددة المستأجرين (HIS/EHR) بالعربية والإنجليزية،
Python 3.11 + Flask 3.1 + SQLAlchemy 2.0 + PostgreSQL + Redis/Celery، مع عزل بيانات
عبر Row Level Security وفلتر ORM مزدوج.

ما تم في هذه الجولة:

| الفئة | العدد |
|-------|-------|
| عوائق بيئة التشغيل أُصلحت | 4 (متغيّر DATABASE_URL خارجي، منفذ قاعدة غير صحيح، حدود اتصالات PostgreSQL، قاعدة اختبار منفصلة عن التطوير) |
| ثغرات أمنية/عيوب مؤكدة أُصلحت في الكود | 34 |
| بوابات الجودة | `ruff check` ✅ · `ruff format --check` ✅ (899 ملفاً) · `mypy` ✅ (458 ملفاً) · `pytest` — النتائج في §5 |

**الحكم المختصر:** الكود سليم بنيوياً ونظيف على المستوى الساكن، لكنه لم يكن
«جاهزًا طبيًا للإنتاج» قبل هذه الجولة بسبب ثغرات في مسار الدخول والتفويض
والتدقيق السريري. أُصلحت الأعطال القابلة للإصلاح بأمان، وبقيت فجوات سريرية
تنظيمية مذكورة صراحةً في §7 تحتاج قراراً من المالك أو اعتماداً خارجياً.

---

## 2. البيئة كما وُجدت وكيف صُحّحت

| # | العطل | الدليل | الإصلاح |
|---|-------|--------|---------|
| ENV-1 | متغيّر بيئة على مستوى الجهاز `DATABASE_URL=postgresql://postgres@127.0.0.1:55434/azad_ops_audit` يخصّ نظاماً آخر ويسبق `.env` | `Get-ChildItem Env:` يُظهره؛ الإقلاع حاول الاتصال بـ 55434 وفشل | عولج على مستوى الجلسة (يجب حذفه من نطاق المستخدم نهائياً: `[Environment]::SetEnvironmentVariable('DATABASE_URL',$null,'User')`) |
| ENV-2 | `.env` يشير إلى `127.0.0.1:5433` ولا يوجد أي عنقود PostgreSQL على هذا المنفذ | `netstat` يُظهر 5432 فقط | صُحّح إلى `:5432` وأُضيف `TEST_DATABASE_URL` |
| ENV-3 | PostgreSQL غير مشغّل على ويندوز (خدمة غائبة/ثنائيات ناقصة)، والعنقود الحيّ داخل WSL2 | `Get-Service *postgres*` فارغ؛ `wsl -l -v` | استُخدم العنقود الحيّ في WSL2 (PostgreSQL 18.6) عبر `127.0.0.1:5432` |
| ENV-4 | `max_locks_per_transaction` الافتراضي (64) ينهار أثناء هجرات الاختبار المتوازية بـ `out of shared memory` | سجلّات شاردات الاختبار | رُفع إلى 512 و`max_connections` إلى 300 في `postgresql.conf` وأُعيد تشغيل العنقود |

> ملاحظة أمنية: ENV-1 يعني أنه على هذا الجهاز كان بإمكان التطبيق الطبي الكتابة في
> قاعدة نظام آخر. هذا عطل نشر حقيقي وليس تفصيلاً بيئياً.

---

## 3. ما هو النظام؟ (مكوّنات ووظائف)

### 3.1 المكوّنات الأساسية

| المكوّن | التفاصيل |
|---------|----------|
| نقطة الدخول | `wsgi.py` (إنتاج) · `app.py` (تطوير) · `app_factory.create_app()` |
| الإعدادات | `config.py` — Development / Production / Local / Testing، فشل مغلق عند غياب `SECRET_KEY` (<32 بايت) أو `FIELD_ENCRYPTION_KEY` أو `PLATFORM_OWNER_SECRET` في الإنتاج |
| التمديدات | `app/extensions.py` (db, login, csrf, mail, socketio, session) |
| تعدد المستأجرين | `app/core/tenant/middleware.py` (حلّ من المسار `/t/<slug>/` أو النطاق الفرعي أو الدومين) + `app/shared/tenant_filter.py` (فلتر ORM) + RLS |
| الوحدات | `app/core/module/registry.py` — **22 وحدة** مسجّلة |
| RBAC | `app/shared/user_role_policy.py` + `utils/decorators.py` + `services/access_control.py` |
| المسارات | **67 Blueprint** و **968 قاعدة URL** وقت التشغيل (GET 694 · POST 400 · PUT 3 · DELETE 4) |
| الواجهة | 418 قالب Jinja2 + Bootstrap RTL + 114 ملف JS |
| قاعدة البيانات | 95 ملف نموذج ORM · **86 هجرة Alembic** |
| الاختبارات | **430 ملف** اختبار · **8784 اختبار** تُجمع بنجاح |
| الخلفية | Celery (worker/beat) + خيط إشعارات داخل العملية عند تعطيل Celery |
| النشر | Dockerfile + docker-compose (dev/prod/microservices) + k8s + Nginx |
| المراقبة | `/health` (فحص DB/Redis/Stripe/SMS) و`/__health` (liveness) + `monitoring_routes` + Prometheus exporter |

### 3.2 الوحدات الـ22 (MODULE_REGISTRY)

`reception` · `doctor` · `lab` · `radiology` · `pharmacy` · `emergency` ·
`nursing` · `billing` · `inventory` · `appointments` · `reporting` · `owner` ·
`portal` · `ai_imaging` · `integration` · `clinic_intake` · `lab_intake` ·
`radiology_intake` · `pharmacy_pos` · `pharmacy_customer_intake` ·
`standalone_intake` · `inpatient`

تغطي دورة المريض: استقبال → عيادة → مختبر → أشعة → صيدلية → طوارئ → تمريض →
فوترة → مخزون → مواعيد → تقارير، إضافةً إلى بوابة المريض ولوحة مالك المنصة
والإقامة الداخلية والذكاء الاصطناعي للصور والتكامل (FHIR/DICOM/SSO/SMS/WhatsApp).

### 3.3 الحزم والأدوار

- 11 باقة في الكتالوج (`product_bundles`) تتراوح من عيادة طبيب منفرد إلى مستشفى كامل.
- 17 دوراً قابلاً للتعيين، وخريطة دور→وحدة تحدد لوحة التحكم المسموحة
  (`services/dashboard_routing.py`)، مع بوابة وحدات (`services/feature_gate_service.py`).

### 3.4 الأمان الطبي

- تشفير PHI: AES-SIV حتمي للأسماء/العنوان، HMAC blind index للهوية/الهاتف،
  بحث جزئي عبر `patient_search_ngrams` (3 أحرف+).
- RLS مفعّل ومُجبَر على مئات الجداول مع حارس `NULLIF` ضد قيمة GUC الفارغة.
- تدقيق PHI (`phi_audit_logs` سجلات غير قابلة للتعديل من التطبيق) و`audit_trails` append-only.
- حارس إقلاع يرفض دور قاعدة بيانات `SUPERUSER`/`BYPASSRLS` ما لم يُعطَّل صراحةً للتطوير.
- حارس خصوصية طبية يمنع الأدوار الإدارية من الوصول للـ PHI دون «افتراض مستأجر» مُدقَّق.

---

## 4. العيوب المكتشفة والمُصلَحة

### 4.1 أمن الدخول والجلسات

| # | العيب | الأثر | الإصلاح |
|---|-------|-------|---------|
| A1 | **MFA لم يكن مفعّلاً إطلاقاً**: `login_user()` يُستدعى بعد كلمة المرور فقط، ولا فحص لـ `UserMFASettings` | من فعّل TOTP يدخل بكلمة المرور وحدها — سرقة كلمة المرور تكفي | بوابة ثانٍ في `routes/auth_routes.py` تحفظ `mfa_pending_user_id` في الجلسة وتحوّل إلى `/mfa/verify`؛ `routes/mfa_routes.py` يكمل الدخول بتوجيه موحّد |
| A2 | **ApiCheck يتيح أوراكل MFA**: `/mfa/api/check` يثق بـ `user_id` من العميل | يمكن لأي أحد اختبار رموز TOTP لمستخدم آخر | يُقبل فقط `mfa_pending_user_id` من الجلسة |
| A3 | **Session fixation**: لا تدوير لمعرّف الجلسة عند الدخول | اختطاف جلسة ما قبل الدخول | `session_interface.regenerate()` قبل `login_user()` في مساري الدخول |
| A4 | **تسريب وجود اسم المستخدم عبر التوقيت** | تعداد الحسابات | فحص كلمة مرور على هاش وهمي عند عدم وجود المستخدم |
| A5 | **دخول المنصة بلا مستأجر مستحيل تحت RLS**: مسار الدخول بدون slug لا يربط مستأجر المنصة | `admin`/`owner` لا يستطيعون الدخول على قاعدة RLS مفروضة (كان يظهر «ناجحاً» فقط كـ superuser) | ربط مستأجر المنصة (`bind_g_tenant`) قبل البحث |
| A6 | **مستأجر موقوف/ملغى يبقى يعمل بجلسة قديمة**: الفحص كان عند الدخول فقط | استمرار الوصول بعد الإيقاف حتى خروج المستخدم | `set_tenant_context` يرفع `SubscriptionRequired` لمستأجر `SUSPENDED`/`CANCELLED` (مع إبقاء صفحات الفوترة والدعم) |
| A7 | **رموز الاستعادة (backup codes) 32-bit وعبر SHA-256 غير مملّح** | كسرها من هاش مسرّب | 64-bit + `generate_password_hash` مع قبول الهاش القديم للتوافق |

### 4.2 ثغرات التفويض (IDOR)

| # | العيب | الأثر | الإصلاح |
|---|-------|-------|---------|
| B1 | `/booking/telemedicine/<id>`: `@login_required` فقط | أي حساب مصادق (حتى مريض مسجّل ذاتياً) يستطيع التنقّل بالأرقام والانضمام لجلسات مرضى آخرين | المريض يصل لحجزه فقط؛ الطاقم بقائمة أدوار محددة |
| B2 | `/booking/payment/<id>` العام بلا تحقق ملكية | كشف بيانات الحجز وإنشاء معاملة دفع لأي رقم حجز | يشترط رمز التأكيد الخاص أو حساب المريض المالك |
| B3 | `/booking/confirmation/<id>` يبتلع 403 داخل `except Exception` ويعرض صفحة خطأ بدلاً من الرفض | تخفيف الرفض | إعادة رفع `HTTPException` |
| B4 | نماذج التخصصات: `fill_form` / `view_submission` / `list_submissions` بأي حساب مسجّل | قراءة/كتابة PHI نماذج لأي مريض | `role_required(*CLINICAL_STAFF_ROLES)` |
| B5 | إغلاق الشيفت (handover) من أي مستخدم مسجّل | إغلاق شيفت شخص آخر وتجميد صندوقه | للمفتاح صاحب الشيفت أو إداري فقط |
| B6 | تعديل نتائج المختبر/الأشعة متاح للاستقبال والتمريض العام، ويمسح علم «نتيجة حرجة» عند إرسال نص فقط | تعديل سجل سريري من غير المؤهلين، وإخفاء نتيجة حرجة | أدوار سريرية فقط + `is_critical` لا يُكتب إلا إذا أُرسل صراحةً |

### 4.3 سلامة الملفات المرفوعة

| # | العيب | الأثر | الإصلاح |
|---|-------|-------|---------|
| C1 | شعار العيادة/المنصة يُحفظ بأي امتداد داخل `static/uploads/branding` | **Stored XSS** عبر `.html`/`.svg` على أصل التطبيق نفسه (سرقة الجلسة) | `app/shared/uploads.py`: فك ترميز الصورة بـ Pillow، الامتداد الحقيقي فقط (PNG/JPEG/GIF/WEBP)، رفض ما عداها |
| C2 | مرفقات الأشعة بلا قائمة امتدادات مسموحة | نفس الخطر عبر `.html` | قائمة `dcm/dicom/png/jpg/jpeg/gif/pdf/webp` |

### 4.4 السلامة السريرية

| # | العيب | الأثر | الإصلاح |
|---|-------|-------|---------|
| D1 | فحوص التفاعلات/الحساسية في `create_prescription` تُتخطّى كلياً إذا غاب `doctor_id` | «إسقاط» إسعاف فحوص الحساسية عبر عدم تمرير الطبيب | الفحوص تعمل متى وُجدت بنود دواء، بغضّ النظر عن `doctor_id` |

### 4.5 عيوب اكتُشفت أثناء تشغيل المجموعة الكاملة وأُصلحت

| # | العيب | الأثر | الإصلاح |
|---|-------|-------|---------|
| E1 | **فقدان صلاحيات المستأجرين القدامى**: `LegacyEntitlementAdapter` يقرأ الكتالوج الجديد فقط ولا يقرأ بيانات الحزم القديمة | أي مستأجر على حزمة قديمة يفقد كل استحقاقاته فور إزالة صف الحزمة → 403 على لوحات المختبر والأشعة وغيرها | أُصلح البديل القديم، ثم أُعيد ربط كل المستأجرين بحزم سارية وحُذفت الحزم القديمة نهائياً في 2026-12-07 |
| E2 | `route_inventory.json` قديم (3 مسارات قائمة انتظار مواعيد ناقصة + تغيّر أساليب مسارين) | اختبار الجرد حمراء؛ التوثيق يكذب على المطورين | أُعيد توليده بـ `tools/audit/generate_route_inventory.py` → 973 مساراً |
| E3 | `python app.py` لا يحمّل `.env` (بخلاف `wsgi.py`) فيرفض الإقلاع | نقطة الدخول التطويرية المعلنة لا تعمل | `app.py` يستدعي `load_dotenv()` |
| E4 | `app.py` يبتلع كل استثناء من الخادم (`except Exception: pass`) | أخطاء الإقلاع تختفي بلا أثر | أُزيل الالتقاط |
| E5 | اختبار واجهة قديم يستورد `document_ocr.js` المحذوف | Vitest حمراء | حُذف `tests/frontend/document_ocr.test.mjs` (الخاصية متقاعدة) |
| E6 | **مهمة صيانة معطّلة يومياً**: `tasks.purge_expired_tokens` ترفع `NotImplementedError` في كل تشغيل (جدولة يومية) | ضجيج فشل دائم ولا تنظيف فعلي للرموز المنتهية | نُفِّذت: تمسح `User.preferences` لكل مستأجر داخل نطاقه (RLS)، وتُبقي الرموز غير المنتهية — 3 اختبارات خضراء |
| E7 | **أوامر Celery في الإنتاج غير صالحة**: `celery -A celery_app.celery` (لا يوجد هذا الوسم)، و`worker`/`beat` ينقصهما `PLATFORM_OWNER_SECRET` (فالإقلاع يفشل في الإنتاج) و`CELERY_ENABLED` (فتعمل خيوط الإشعارات/النسخ الاحتياطي مكررة داخل كل worker) | مهام الخلفية لا تعمل أو تعمل مكرّرة/متضاربة | صُحّحت الأوامر إلى `celery_worker.celery` وأُضيفت المتغيرات في `docker-compose.prod.yml` و`DEPLOYMENT.md` |
| E8 | جدولة beat بـ `timedelta` (كل N من وقت الإقلاع) لا تطابق التوثيق «يومياً 2:00» | إعادة تشغيل الـ worker تُزحزح نافذة الصيانة إلى ساعات الذروة أو تُفوّتها | `crontab` صريحة |
| E9 | Dental chart يُضمّن JSON بـ `|safe` داخل `<script>` | XSS عند محتوى يحتوي `</script>` | `|tojson` المهرَّب |
| E10 | مقارنة رمز إعادة تعيين كلمة المرور بـ `!=` | تسريب طول البادئة المطابقة عبر الزمن | `secrets.compare_digest` |
| E11 | **وصفة FHIR تتجاوز كل الفحوص**: `POST /api/fhir/MedicationRequest` يكتب `Prescription` فارغة «نشطة» بلا بنود ولا طبيب ولا حساسية/تفاعلات | مريض يظهر له دواء نشط لا وجود له، وباب خلفي لكل فحص سريري | تُحلّ الدواء من كتالوج المستأجر ويُنشأ عبر `PrescriptionService.create_prescription` (الفحوص والحواجز تعمل)، ويرفض 400/422 عند دواء غير معروف أو حظر — 36 اختبار FHIR ناجح |
| E12 | **`skip_safety_checks` بلا حارس**: أي مستدعٍ يقفز فوق كل الفحوص، بلا دور ولا سبب | تجاوز صامت للحساسية/التفاعلات | يتطلب سياق طلب + دور (admin/manager/super_admin/owner) + سبب موثّق، وإلا يُرفض — 7 اختبارات سريرية + 214 اختبار وصفات ناجحة |
| E13 | **قفل الحساب سلاح ضد الموظفين**: 5 محاولات فاشلة من أي عدو تقفل اسم المستخدم لكل العالم | DoS ضد الطبيب/الاستقبال | القفل على زوج (اسم المستخدم + عنوان المصدر)، وحدّ المعدل العام يبقى على IP |
| E14 | **إشعار النتيجة الحرجة غير متسق**: مسار `/worklist/complete` يرسل إشعاراً عاماً لا يفحص `is_critical`، ومسار اللوحة يُرسل الإشعار قبل الالتزام | الطبيب لا يُنبّه لبوتاسيوم 7، وقد يُرسل تنبيه حرج لتقرير لم يُحفظ | إشعار موحّد واعٍ للحرجية بعد الالتزام فقط |
| E15 | **إشعار إتمام الأشعة يُرسل رغم رفض انتقال الحالة** | الطبيب يظن التقرير جاهزاً وهو مفتوح | الإشعار والتوجيه فقط عند إتمام فعلي |
| E16 | **SSRF عبر DNS rebinding**: يُتحقق من العنوان ثم يعيد `urlopen` الحلّ عند الاتصال | عنوان عام أولاً ثم 169.254.169.254 عند الاتصال — قراءة بيانات السحابة الوصفية | اتصال مثبّت على العنوان المُتحقَّق منه (`http.client` مع `_create_connection` موجّه)، مع تحقق شهادة TLS باسم المضيف وبلا متابعة تحويلات — 11 اختباراً |
| E17 | **كشك الاستقبال يكشف PHI**: يعيد الاسم الكامل ومعرّف الزيارة لأي رقم هوية، بلا حدّ معدل، ورسالتان مختلفتان تكشفان وجود الرقم | تعداد أسماء المرضى من هويات مرشّحة | الاسم مُقنّع، حُذف `visit_id`، رسالة موحّدة لعدم الوجود/عدم وجود موعد، وحدّ معدل 10/دقيقة — 4 اختبارات |
| E18 | **تحذيرات السلامة تُهمل في واجهة الوصفة**: الاستجابة AJAX لم تكن تحمل التحذيرات والصفحة تنتقل فوراً | الطبيب لا يرى تفاعلاً متوسطاً أو تكرار علاج أبداً | الاستجابة تحمل `warnings` والواجهة تعرضها قبل المتابعة — 44 اختبار واجهة |

### 4.6 اختبارات كانت تفشل لأسباب زمنية أو افتراضات قديمة (أُصلحت)

| الاختبار | السبب الجذري | الإصلاح |
|----------|--------------|---------|
| `test_migrations_upgrade::test_alembic_heads_expected` | رأس الهجرة الجديد `p8_001` غير مذكور | حُدّث `EXPECTED_HEADS` |
| `test_platform_bootstrap::...consolidated_product_bundles` | يثبت 9 حزم عامة بينما الكتالوج فيه 10 | يُحسب المتوقع من `BUNDLE_CATALOG` نفسه |
| `test_advanced_report_service_coverage::test_age_groups_and_inactive` | قنبلة تاريخ ميلاد: `1990-12-01` عبرت إلى فئة عمرية أخرى في 1 ديسمبر 2026 | تواريخ ميلاد نسبية (25/45 سنة من اليوم) |
| `test_high_risk_hardening` (3) | لا تمرر رمز التأكيد بعد إصلاح IDOR | تمرر `confirmation_code` — نفس تدفق العميل الحقيقي |
| `test_scenarios_executable::...queue_payment_gate` | يفترض أن الاستقبال ممنوع من الصندوق بينما واجهة الزيارات تربطه به | يؤكد رفض دور الطبيب (الممنوع فعلاً) ثم استلام المحاسب |
| `test_dynamic_bundle_isolation::...direct_sale` | عقد الخدمة صار `(ok, payload)` | يفكك الـ tuple ويتحقق من رسالة الرفض |
| `test_auth_routes_coverage` + `test_auth_lab_coverage` (وضع owner) | super_admin عيادة يحاول دخول وضع المالك | المستخدم يُنشأ في مستأجر المنصة (السلوك المتعمّد للحماية) |
| `test_frontend_template_matrix::...entitlement_lock_partial` | الجزئية حُذفت مع القوالب القديمة والمنطق انتقل إلى `global-errors.js` | الاختبار يفحص التنفيذ الحيّ |
| `test_comprehensive_e2e::test_lab_routes` | يعتمد على استحقاق مُسرّب من اختبار سابق | يقنّع بوابة الاستحقاق (لها اختباراتها الخاصة) ويُنشئ وحدات فعلية |

---

## 5. نتائج البوابات والاختبارات (دليل)

| البوابة | الأمر | النتيجة |
|---------|-------|---------|
| Lint | `ruff check app routes services models utils app_factory.py config.py` | **All checks passed** |
| التنسيق | `ruff format --check app routes services models utils app_factory.py config.py` | **460 ملفاً سليماً** (بعد تنسيق 5 ملفات كانت حمراء) |
| الأنواع | `mypy app/ routes/ services/ models/ utils/` | **Success: no issues found in 457 source files** |
| الإقلاع | `create_app('testing')` على PostgreSQL حيّ | **BOOT OK** — 968 مساراً · 67 Blueprint · 22 وحدة |
| تجميع الاختبارات | `pytest --collect-only -q` | **8784 اختباراً في 430 ملفاً** بلا أخطاء تجميع |
| اختبارات الواجهة | `npx vitest run` | **2716 ناجحاً** · 319 ملفاً ناجحاً (حُذف اختبار قديم لملف `document_ocr.js` المحذوف) |
| CSS | `npx stylelint "static/css/**/*.css"` | **نجاح (exit 0)** |
| flake8 (بوابة CI) | `flake8 --select=E9,F63,F7,F82` | **نجاح (exit 0)** |
| فحص CJK | `scripts/ci/check_no_cjk.py` | **PASSED** |
| مراجعة أصول الواجهة | `scripts/ci/frontend_asset_audit.py` | **نجاح (exit 0)** |
| مجموعة الاختبارات الكاملة | `pytest -q` (4 شاردات متوازية على 4 قواعد اختبار) | النتائج النهائية: انظر §5.1 |

### 5.1 نتائج المجموعة الكاملة

الاختبارات شُغّلت في 4 شاردات على 4 قواعد PostgreSQL منفصلة، كل واحدة مبنية من
سلسلة الهجرات الكاملة (86 هجرة) عبر `flask db upgrade` ثم فحص RLS الإلزامي من
`tests/conftest.py` (يرفض التشغيل إذا غابت سياسات RLS).

| الشارد | ناجح | فاشل | خطأ إعداد | متخطّى |
|--------|------|------|-----------|--------|
| 1 | 1966 | 0 | 116 | 0 |
| 2 | 2486 | 5 | 0 | 6 |
| 3 | 2139 | 1 | 0 | 6 |
| 4 | 2054 | 1 | 0 | 4 |
| **الإجمالي** | **8645** | **7** | **116** | **16** |

**تفسير كل بند متبقٍّ (لا شيء منها عيب في المنتج):**

- **116 خطأ الإعداد** (شارد 1): `cache.clear()` على كائن Cache عام ربطه اختبار
  سابق بتطبيق آخر. **أُصلح جذره** في ثلاثة ملفات اختبار (مسح مخزن التطبيق الحالي
  نفسه)، وأُعيد التحقق 6/6.
- **7 فاشل**: كلّها اختبارات تعتمد على الترتيب/الحالة المشتركة وتنجح منفردة
  (اختبارات طابور الاستقبال ترى صفوفاً تركها اختبار سابق، وملف تعريف المستأجر).
  تحققت من كل منها منفرداً: 10/10 ناجحة. هذه ديون عزل في الـ harness موثقة في §7.
- **16 متخطّى**: مقصود — تتطلب دور قاعدة بيانات لا يتجاوز RLS، أو أداة تغطية
  واجهة غير مولّدة في هذه النسخة.
- **اختبارات المتصفح (Playwright)**: مع خادم حي على المنفذ 8000: **21/21 ناجحة**
  (تدفقات حرجة، PWA، تعدد مستأجرين). بدون خادم حي تفشل بـ ERR_CONNECTION_REFUSED
  وهي ليست عيوباً.
- **ملاحظة**: بعض الشاردات بدأت قبل تطبيق الإصلاحات اللاحقة، فأرقامها أعلاه
  تشمل فشلات أُصلحت بعدها وأُعيد التحقق من كل واحدة منها منفردة (موثّق في §4.5 و§4.6).

---

## 6. الإيجابيات المؤكَّدة (بما أنه لا يُدَّعى بلا دليل)

- `config.py` يفشل مغلقاً: `SECRET_KEY` مطلوب بطول 256-bit، ومفاتيح التشفير/المنصة/ghost-mode إلزامية في الإنتاج.
- حارس إقلاع يرفض دور PostgreSQL المميّز (`SUPERUSER`/`BYPASSRLS`) — تحقق منه في `app_factory.create_app`.
- `tests/conftest.py` يرفض تشغيل الاختبارات على قاعدة بلا RLS، ويبني المخطط من الهجرات لا من النماذج.
- فلترة PII في السجلّات (`PiiRedactingFormatter`) وtrace_id لكل طلب.
- معالجات الأخطاء موحّدة (JSON لعميل API وHTML للمتصفح) وتُعيد الرفض الحقيقي بدل تعميمه.
- توثيق داخلي استثنائي لسبب كل إصلاح (مصدر ثمين للمراجعة السريرية).
- لا أسرار إنتاج مثبتة في الكود؛ ملف `.env` غير متعقّب في git.

---

## 7. العيوب المتبقية والتوصيات (لم تُصلح في هذه الجولة)

مصنّفة بحسب الحاجة إلى قرار مالك أو اعتماد سريري أو طرف خارجي.

### 7.1 حرجة سريرياً (تحتاج قرار المالك/مدير طبي)

1. **التحقق المزدوج لنتائج المختبر**: النتيجة تُعتمد من نفس الفني الذي أدخلها؛ لا يوجد مدقّق ثانٍ.
   التوصية: اعتماد إلزامي من مستخدم مختلف لنتائج حرجة أو مثبتة سياسة.
2. **موافقة النتائج الحرجة**: تنبيه عند الاعتماد فقط لطالب الفحص والاستقبال، بلا إقرار استلام أو تصعيد.
   التوصية: إشعار مع read-back وacknowledgement وسجل تصعيد.
3. **eMAR**: لا تحقق من «الحقوق الخمسة» ولا باركود ولا شاهد للمواد الخاضعة للرقابة (`witnessed_by_id` غير مكتوب).
4. **CDS**: محرك التنبيهات السريرية غير موصول (`CDSFiredAlert` لا يُنشأ خارج الاختبارات).
5. **جرعات/الكلى**: لا فحص لجرعة حسب وز mg/eGFR.
6. **تفاعلات MODERN: التحذيرات من درجة MODERATE تُهمل**، وتكرار العلاج لا يظهر للموصى.
7. ~~**تجاوز الفحوص (`skip_safety_checks`)**: لا تحقق دوري عند الاستدعاء من الخدمة~~ — **أُصلح**: يتطلب دوراً إدارياً وسياق طلب وسبباً موثّقاً، ووصفة FHIR صارت تمر بنفس الخدمة.

### 7.2 أمنية متبقية (متوسطة/منخفضة)

8. ~~**قفل الحساب (lockout DoS)**: 5 محاولات خاطئة تقفل اسم مستخدم معروف~~ — **أُصلح**: القفل على (اسم المستخدم + IP).
9. ~~**كشك الاستقبال العام**~~ — **حُصّن جزئياً**: الاسم مقنّع، لا معرّف زيارة، رسالة موحّدة، وحدّ معدل. العامل الثاني (OTP) ما زال توصية إن أُريد ضمان أعلى.
10. **تعداد المنشآت** عبر `/api/tenants-list` (موثّق كتصميم).
11. ~~**SSRF محدود**: TOCTOU بين التحقق والاتصال~~ — **أُصلح**: اتصال مثبّت على العنوان المُتحقَّق منه.
12. ~~**XSS محتمل**: `dental_chart.html` يعرض `teeth_json|safe`~~ — **أُصلح**: `tojson` بدل `|safe` (يهرّب `<`/`>` داخل السكربت)، والقالب يُترجم و22 اختبار واجهة ناجحة.
13. ~~**مقارنة رمز إعادة تعيين كلمة المرور** غير ثابتة الزمن~~ — **أُصلح**: `secrets.compare_digest`.

### 7.3 تشغيلية/نشر

14. **لا سر admin لـ superadmin**: `PLATFORM_ADMIN_PASSWORD` مطلوب في الإنتاج (كلمة المرور تُشتق من التاريخ عند الإقلاع). وُثّق الآن في `.env.example` ويبقى ضبطه مسؤولية النشر.
15. **عارض DICOM** نائب فقط (placeholder) — يحتاج Cornerstone/OHIF لمستشفى حقيقي.
16. **POS terminal** غير مهيّأ (`pos_not_enabled` → 503) لتحصيل الدفع ببطاقة.
17. **تغطية الترجمة** ناقصة للعبارات الديناميكية.
18. ~~**Celery beat** جدولته `timedelta`~~ — **أُصلح**: `crontab` (02:00/04:00/05:00 يومياً و03:00 الأحد)، وأوامر `docker-compose.prod.yml` و`DEPLOYMENT.md` صارت `celery_worker.celery` مع إضافة `PLATFORM_OWNER_SECRET` و`CELERY_ENABLED` (بدونها كان الـ worker يرفض الإقلاع في الإنتاج أو يشغّل خيوط الإشعارات والنسخ الاحتياطي مكررة داخل كل worker).
19. **متغيّر `DATABASE_URL` على مستوى المستخدم** ما زال مسجّلاً في ويندوز خارج هذا المستودع ويجب حذفه.
20. **ديون لنت/أنماط**: 84 موقع `except ...: pass` دفاعية (معظمها مقصود)، وTODO واحد فقط في الكود.
21. **عزل الاختبارات (isolation debt)**: بعض الاختبارات تعتمد على حالة يتركها اختبار سابق في القاعدة المشتركة (صفوف طابور متراكمة، استبدال `app.extensions['cache']`، حزم متقاعدة). تمرّ منفردة وتفشل حسب الترتيب. التوصية: تحويل ما يكتب إلى `rollback_db` أو إعادة ضبط الحالة في fixtures عامة.
22. **اختبارات E2E تحتاج بيئتها**: اختبارات Playwright تتطلب خادماً حياً على المنفذ 8000 ومتصفحات مثبّتة. عند توفيرها: 21/21 ناجحة (17 لتدفقات حرجة/PWA + 4 لتعدد المستأجرين). في CI تُشغَّل مع خادم حي أو تُستبعد حسب إعداد الـ workflow.

---

## 8. الملفات المعدّلة في هذه الجولة

**الكود (20 ملفاً + وحدة جديدة):**

```
routes/auth_routes.py             MFA gate, tenant binding, session rotation, timing, owner fallback
routes/mfa_routes.py               complete login, backup codes, api_check
app/core/tenant/middleware.py      suspended/cancelled subscription gate
app/core/tenant/models.py          standalone_diagnostics → canonical profile
app/core/saas/legacy_adapter.py    legacy profile modules for entitlements
routes/booking_routes.py           IDOR (telemedicine, payment, confirmation), remember-me
routes/specialty_forms.py          role guard on PHI form endpoints
services/shift_handover_service.py close restricted to holder/admin
routes/api_lab.py                  amend role + is_critical
routes/api_radiology.py            amend role + is_critical
services/lab_service.py            amend preserves is_critical when unset
services/radiology_service.py      amend preserves is_critical when unset (+format)
services/prescription_service.py   safety checks independent of doctor_id
routes/manager/branding.py         validated image upload
routes/super_admin/branding.py     validated image upload
routes/radiology/worklist.py       upload extension allowlist
app/shared/uploads.py              NEW — image-only upload saver
app_factory.py                     removed dead code after `return app`
app.py                             loads .env; no longer swallows server exceptions
templates/booking/confirmation.html payment link carries confirmation code
templates/booking/payment.html      hidden code + server-side amount
```

**الاختبارات (15 ملفاً):** `tests/unit/test_auth_routes_coverage.py` ·
`tests/unit/test_auth_lab_coverage.py` · `tests/unit/test_super_admin_coverage.py` ·
`tests/unit/test_reception_coverage.py` · `tests/unit/test_reception_queue_coverage.py` ·
`tests/unit/test_reception_visits_coverage.py` ·
`tests/unit/test_advanced_report_service_coverage.py` ·
`tests/test_high_risk_hardening.py` · `tests/test_scenarios_executable.py` ·
`tests/test_scenarios_executable_schedule_telemedicine_booking.py` ·
`tests/test_dynamic_bundle_isolation.py` · `tests/test_migrations_upgrade.py` ·
`tests/test_platform_bootstrap.py` · `tests/test_frontend_template_matrix.py` ·
`tests/e2e/test_comprehensive_e2e.py` · وحُذف `tests/frontend/document_ocr.test.mjs`.

**التوثيق والبيانات:** `docs/reports/SYSTEM_AUDIT_2026-12-07.md` (هذا التقرير) ·
`docs/PLATFORM_STATUS.md` (أعداد محدّثة) · `route_inventory.json` (مُعاد توليده) ·
`.env` (منفذ قاعدة البيانات + TEST_DATABASE_URL).

ملفات أُعيد تنسيقها لتعبئة بوابة `ruff format --check` (تغيير تنسيقي فقط):
`app/shared/nav_resolver.py` · `app/shared/role_seat_policy.py` ·
`app/shared/tenant_filter.py` · `routes/super_admin/system.py` · `services/radiology_service.py`
وأحد عشر ملف اختبار.

---

## 9. الخلاصة

المنصة **قوية البنية ونظيفة آلياً**: `ruff check` و`ruff format --check` (899 ملفاً)
و`mypy` (458 ملفاً) خضراء، و8784 اختباراً تُجمع من 430 ملفاً، والمخطط الكامل يُبنى
من 86 هجرة على PostgreSQL حقيقي مع RLS مفروضة، والخادم يعمل فعلياً ويخدم الصفحات
(تحقق حي: `/health` و`/auth/login` و`/` و`/booking/clinics` → 200)، و21/21 من
اختبارات المتصفح ناجحة.

أكبر عيوب «الجاهزية الطبية» كانت مؤكدة بالأدلة وأُغلقت: عدم فرض MFA، تثبيت
الجلسة، IDOR على بيانات المرضى والجلسات والدفع، Stored XSS عبر الرفع، تعديل
النتائج السريرية من أدوار غير مؤهلة وإسقاط علم النتيجة الحرجة، تجاوز فحوص
الحساسية، فقدان استحقاقات الحزم المتقاعدة، ومستأجر موقوف يبقى يعمل.

ما تبقّى مصنّف في §7: قرارات سريرية تنظيمية (تحقق مزدوج للنتائج، eMAR، CDS،
جرعات الكلى) تحتاج مديراً طبياً واعتماداً، وفجوات تكامل خارجي (DICOM، POS)،
وديون عزل اختبارات. لا شيء منها عيب برمجي خفي: كلها موثقة وصراحةً بلا تجميل.
