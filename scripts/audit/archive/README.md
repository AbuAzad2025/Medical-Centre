# scripts/audit/archive/

سكربتات لمرة واحدة من جلسات سابقة (تشخيص، لقطات، إصلاحات مؤقتة). لا يشير إليها
أي CI أو اختبار أو وثيقة، ولن تُحدَّث. أُبقيت للاطلاع فقط بدل حذف تاريخ العمل.
إن احتجت سكربتاً منها فانقله مجدداً إلى `scripts/audit/` ووثّقه في `scripts/README.md`.

## الفهرس

| الملف | الغرض |
|---|---|
| `apply_medical_branding.py` | Apply a calm medical colour palette through the branding UI. |
| `archaeological_audit.py` | Deep archaeological audit: template reference graph, route audit, static asset scan. |
| `audit_owner_console.py` | غير موثّق |
| `audit_owner_navbar.py` | غير موثّق |
| `audit_shell_geometry.py` | Measure sidebar/navbar/main geometry on every shell type. |
| `capture_doctor_package1_final.py` | Visual proof of the package-1 doctor shell after the adaptive polish. |
| `capture_english.py` | Capture an English-mode dashboard as evidence for the translation work. |
| `capture_footer.py` | Capture the redesigned footer at desktop and mobile widths. |
| `capture_owner_proof.py` | غير موثّق |
| `check_forms_import.py` | غير موثّق |
| `check_icon_labels.py` | غير موثّق |
| `check_return_button.py` | Verify the reception-side 'return to queue' control is visible. |
| `create_patient_user.py` | Create a real patient account through the public booking registration UI. |
| `debug_booking_500.py` | غير موثّق |
| `debug_footer_box.py` | غير موثّق |
| `debug_footer_mobile.py` | غير موثّق |
| `debug_fulladmin.py` | غير موثّق |
| `debug_landing.py` | غير موثّق |
| `debug_layout_overlap.py` | غير موثّق |
| `debug_provision.py` | غير موثّق |
| `debug_queue_form.py` | غير موثّق |
| `debug_queue_ticket.py` | غير موثّق |
| `debug_rad_request.py` | غير موثّق |
| `debug_switch.py` | غير موثّق |
| `debug_switch2.py` | غير موثّق |
| `debug_switch3.py` | غير موثّق |
| `debug_switch4.py` | غير موثّق |
| `debug_switch5.py` | غير موثّق |
| `decode_session.py` | غير موثّق |
| `delete_orphan_templates.py` | Delete legacy templates confirmed unreferenced by routes/tests/other templates. |
| `discover_package1_flows.py` | غير موثّق |
| `extract_ui_strings.py` | Extract Arabic UI strings from templates for translation coverage. |
| `feature_probe.py` | Exercise the advanced UI controls and record whether they really work. |
| `final_visual_check.py` | Final UX regression check: overlap, horizontal overflow, 500s, markers. |
| `financial_walk.py` | Financial readiness: accountant screens + invoice hand-off through UI. |
| `find_overflow.py` | غير موثّق |
| `fix_command_center_i18n.py` | غير موثّق |
| `fix_dashboard_i18n.py` | غير موثّق |
| `fix_dashboard_stats.py` | Give the command-center stat values the hooks its refresh script expects. |
| `fix_doctor_templates.py` | Mechanical template cleanup for the doctor shell (no new routes/templates). |
| `fix_doctor_ui_details.py` | Small UI fixes in the doctor shell: accessible labels, RTL arrows, contrast. |
| `fix_forms_imports.py` | غير موثّق |
| `fix_icon_button_labels.py` | Add accessible names to icon-only buttons. |
| `fix_inbox_i18n.py` | غير موثّق |
| `fix_logging_format.py` | Remove stray ': %s' from logging.exception calls that pass no argument. |
| `fix_mojibake_in_nav_files.py` | Repair cp1252/C1-decoded Arabic text introduced while editing nav templates. |
| `fix_navbar_i18n.py` | Wrap navbar labels and aria text in gettext. |
| `fix_note_template_tests.py` | غير موثّق |
| `fix_subscription_status.py` | غير موثّق |
| `generate_translations.py` | Generate a static Arabic→English UI dictionary from the extracted strings. |
| `inspect_catalog.py` | Inspect the gettext catalogues to see whether English strings are recoverable. |
| `inspect_console_errors.py` | Inspect which sub-resources produce console errors on sample pages. |
| `inspect_entry.py` | غير موثّق |
| `inspect_forms.py` | Dump form field names on the key workflow pages. |
| `inspect_forms2.py` | Dump forms on corrected workflow paths. |
| `inspect_owner_actions.py` | غير موثّق |
| `inspect_portal_button.py` | غير موثّق |
| `inspect_prefs_menu.py` | غير موثّق |
| `move_subscription_modals.py` | Move per-row modals out of <tbody> (invalid HTML that distorted the table). |
| `probe_language.py` | Check whether the language switch actually changes rendered text. |
| `provision_audit_users.py` | Provision a full-module demo tenant and one real user per operating role. |
| `recover_catalog.py` | Recover a usable Arabic→English dictionary from the mangled gettext PO. |
| `scan_dead_controls.py` | غير موثّق |
| `scrub_catalog_phones.py` | Remove phone-number literals accidentally captured from templates into the catalog. |
| `scrub_seed_phones.py` | Replace literal phone numbers in seed scripts with runtime-generated values. |
| `seed_package1.py` | Seed package 1 (private doctor clinic) with realistic data through the UI. |
| `seed_package1_bookings.py` | Seed package 1 appointments via the real booking endpoint (no extra users). |
| `seed_package1_complete.py` | Finish package-1 seeding: doctor user, third patient, real appointments. |
| `seed_package1_medications.py` | Seed a small medication catalogue for the package-1 clinic prescription flow. |
| `seed_package1_tenant.py` | Seed the dedicated package-1 tenant (pkg-private-doctor-clinic) through the UI. |
| `seed_package1_visit.py` | Create one paid, queued visit for a package-1 patient so the doctor UI can treat it. |
| `setup_solo_clinic_accounts.py` | Set up the three practical accounts for the solo-clinic package. |
| `test_invoice_handoff.py` | غير موثّق |
| `test_radiology_chain.py` | غير موثّق |
| `test_radiology_post.py` | غير موثّق |
| `test_radiology_report_save.py` | غير موثّق |
| `test_return_to_queue.py` | Actually return a mistakenly called patient to the queue through the UI. |
| `topup_portal_translations.py` | Add English entries for portal/auth strings missing from the runtime catalog. |
| `verify_fixes.py` | Re-verify the pages that were broken before the fixes. |
| `verify_owner_dark_mode.py` | غير موثّق |
| `verify_owner_dropdowns.py` | غير موثّق |
| `verify_owner_i18n.py` | غير موثّق |
| `verify_role_split.py` | Verify doctor vs accountant role separation in the solo clinic. |
| `verify_template_configs.py` | غير موثّق |
| `visual_probe.py` | Targeted visual re-check after the CSS fixes (fresh screenshots + diagnostics). |
| `wrap_or_literals.py` | غير موثّق |
| `wrap_partial_i18n.py` | Wrap hardcoded Arabic UI strings in _() inside a shared partial. |
