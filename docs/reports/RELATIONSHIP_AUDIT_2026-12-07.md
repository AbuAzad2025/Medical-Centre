# تدقيق العلاقات في النظام

**التاريخ:** 2026-12-07 · **الأداة:** `tools/audit/relationship_inventory.py` (قراءة فقط) · **الحالة:** سليم

## المنهجية

- استيراد كل وحدات `models/` قسرياً، ثم `db.configure_mappers()` الذي يرفع خطأ عند أي علاقة مكسورة.
- فحص كل علاقة: هل هدفها موجود؟ هل `back_populates` متطابق في الاتجاهين؟ هل أعمدة الربط موجودة؟
- فحص كل مفتاح أجنبي: هل يشير إلى جدول.عمود موجود؟ وهل عموده مفهرس (العمود الأول في فهرس أو PK أو unique)؟

## النتيجة

| المقياس | القيمة |
|---|---|
| النماذج (mappers) | 236 |
| العلاقات | 586 |
| المفاتيح الأجنبية | 667 |
| فشل استيراد | 0 |
| علاقات مكسورة | **0** (بعد الإصلاح) |
| مفاتيح أجنبية إلى هدف مفقود | **0** |

## ما أُصلح

كانت 5 علاقات بها عدم تطابق: الطرف الأب لا يعلن `back_populates` المقابل، ما يجعل العلاقة في الاتجاه الواحد فقط:

| العلاقة | الإصلاح |
|---|---|
| `Visit.surgeries` ↔ `SurgerySchedule.visit` | أُضيف `back_populates='surgeries'` على طرف SurgerySchedule |
| `Admission.surgeries` ↔ `SurgerySchedule.admission` | أُضيف `back_populates='surgeries'` |
| `RolePermission.role` ↔ `Role.role_permissions` | أُضيف `back_populates='role'` على Role |
| `RolePermission.permission` ↔ `Permission.role_permissions` | أُضيف `back_populates='permission'` على Permission |
| `UserPermission.permission` ↔ `Permission.user_permissions` | أُضيف `back_populates='permission'` على Permission |

## ملاحظة أداء: 36 مفتاحاً أجنبياً بلا فهرس أمامي

هذه ليست أخطاء علاقات، لكنها استعلامات تسلسلية عند الربط أو الحذف من الجدول الأب:

| الجدول.العمود | يشير إلى |
|---|---|
| `tenants.plan_id` | `subscription_plans.id` |
| `tenant_subscription_history.performed_by` | `users.id` |
| `support_tickets.assigned_to` · `support_tickets.created_by` | `users.id` |
| `platform_audit_logs.user_id` | `users.id` |
| `platform_tenant_assumptions.assumed_by` · `revoked_by` | `users.id` |
| `tenant_modules.activated_by` | `users.id` |
| `entitlement_grants.revoked_by_user_id` · `granted_by_user_id` | `users.id` |
| `stock_movements.performed_by` | `users.id` |
| `appointment_waitlist.converted_appointment_id` | `appointments.id` |
| `expenses.approved_by` | `users.id` |
| `specialty_forms.latest_published_version_id` · `created_by` | `specialty_form_versions.id` · `users.id` |
| `specialty_form_versions.form_id` · `published_by` | `specialty_forms.id` · `users.id` |
| `specialty_form_fields.version_id` | `specialty_form_versions.id` |
| `specialty_form_submissions.submitted_by` · `visit_id` · `version_id` · `patient_id` | `users.id` · `visits.id` · `specialty_form_versions.id` · `patients.id` |
| `patient_consents.previous_version_id` · `capture_document_id` | `patient_consents.id` · `file_uploads.id` |
| `consultations.created_by_id` | `users.id` |
| `iot_devices.visit_id` · `patient_id` · `registered_by` | `visits.id` · `patients.id` · `users.id` |
| `iot_readings.visit_id` · `patient_id` | `visits.id` · `patients.id` |
| `medical_devices.registered_by` · `visit_id` · `patient_id` | `users.id` · `visits.id` · `patients.id` |
| `device_alarms.acknowledged_by` | `users.id` |
| `order_sets.created_by` | `users.id` |
| `order_set_items.order_set_id` | `order_sets.id` |

**التنفيذ (2026-12-07):** أُنشئ الترحيل `p9_003_index_foreign_keys` الذي يضيف 32 فهرساً (4 كانت موجودة في القاعدة فعلاً) وأصبحت النماذج تعلن الـ36 عبر `index=True`. بعد التطبيق: **0 مفتاح أجنبي بلا فهرس أمامي**.

## تكامل ORM ↔ قاعدة البيانات (فحص عميق)

بعد فحص كل قيد أجنبي في القاعدة مقابل النماذج:

| الفحص | قبل | بعد |
|---|---:|---:|
| مفاتيح أجنبية في ORM بلا قيد في القاعدة | 14 | **0** |
| قيود أجنبية `NOT VALID` (غير محققة) | 5 | **0** |
| قيود أجنبية مكررة على نفس الأعمدة | 3 | **0** |
| `ON DELETE SET NULL` على عمود NOT NULL | 1 | **0** |
| نوع عمود الابن ≠ نوع الأب | 0 | 0 |
| مراجع من القاعدة غير معلنة في ORM | 0 | 0 |

أُصلح ذلك بالترحيل `p9_004_repair_relationship_constraints`: أُضيفت المفاتيح الناقصة بنفس `ON DELETE` المعلن في النماذج، ووُحّدت القيود المكررة على الدلالة التي يعلنها الـORM ثم وُثّقت، وحُوّل قيد eMAR للدواء إلى `RESTRICT` (العمود NOT NULL ولا يمكن `SET NULL`).

حالة خاصة: `slow_query_entries.report_id` يشير إلى جدول مُجزَّأ حسب `created_at`، ولا يمكن لـPostgreSQL فرض مفتاح أجنبي على `id` وحده. لذلك أُزيل الـForeignKey من النموذج وبقيت العلاقة معلنة صراحةً بـ`primaryjoin`/`foreign_keys`.

## السرعة و N+1

توزيع استراتيجية التحميل على 586 علاقة:

| النوع | select | selectin | dynamic |
|---|---:|---:|---:|
| MANYTOONE | 181 | 204 | — |
| ONETOMANY | 86 | 85 | 30 |

**86 علاقة مجموعة على الاستراتيجية الافتراضية `select`** = شكل N+1 الكلاسيكي عند المرور عليها في حلقة. لم أغيّرها كلها لأن `selectin` على مجموعات كبيرة قد يرفع الذاكرة؛ هذه قائمة أولويات لتحسين لاحق، والمرشحون الأكثر خطراً هم علاقات المريض والزيارة المتكررة في القوائم.

### القياس الفعلي بدل التخمين

بُني مسبار pytest يسجّل الاستعلامات المتكررة **لكل طلب HTTP** على حدة
(`tools/audit/n_plus_1_plugin.py`)، وشُغّل على 4 مجموعات اختبار واجهة (77 اختباراً):

- العلاقات الـ86 **لم تظهر** في أي طلب.
- التكرار الوحيد المقاس: صفحة `/medication/pos` — `branding_settings` 6× و`system_configs` 5× في الطلب نفسه.
- أُصلح بتخزين مؤقت داخل الطلب واستعلام واحد مجمّع في `app/shared/branding_context.py`.
- إعادة القياس على نفس الاختبار: **0 طلبات فيها استعلام متكرر**.

### موجة ثانية: 798 اختباراً على 4 ملفات ثقيلة

كشف القياس تكرارات حقيقية أخرى:

| الطلب | التكرار | السبب الجذري | الإصلاح |
|---|---|---|---|
| `/accountant/accounts` · `/payment/process` | 15× · 17× | `seed_coa` يعمل استعلاماً لكل حساب من 15 | استعلام واحد يجلب الأكواد الموجودة |
| `/manager/exchange-rates` | 9× × 3 أشكال | `get_missing_pairs` يستدعي `get_rate` (3 استعلامات) لكل عملة | تحميل كل الأسعار باستعلام واحد وحل الأزواج في الذاكرة |
| `/reception/print_receipt` | ~30 شكلاً × 6 | **كل الـ42 علاقة مجموعة على `User` كانت `selectin`** → تحميل مستخدم واحد = 42 استعلاماً | 41 علاقة أُعيدت إلى التحميل الافتراضي `select`؛ التجميع المسبق يبقى في الاستعلامات التي تحتاجه |

بعد الإصلاح، أعيد قياس طلب الإيصال: **شكل متكرر واحد فقط** (`users` 6× لستة مستخدمين مختلفين)، بدل عشرات الأشكال ×6.

## إعادة التشغيل

```
python tools/audit/relationship_inventory.py
```
