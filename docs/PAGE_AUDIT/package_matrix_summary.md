# Package entitlement matrix — summary

Generated: 2026-11-29T21:16:54.640800+00:00

23 packages audited from live DB (PostgreSQL 127.0.0.1:5433/Medical2026) + MODULE_REGISTRY + _PRODUCT_PROFILE_SEED. Total orphaned module features (nav gaps): **1111**.

## Nav gaps per package

| package | modules | report/index pages | nav gaps |
|---|---:|---:|---:|
| billing_only | 2 | 26 | 26 |
| clinic_with_lab | 5 | 61 | 50 |
| clinic_with_lab_radiology | 6 | 74 | 49 |
| clinic_with_radiology | 5 | 64 | 47 |
| community_clinic | 8 | 99 | 71 |
| custom | 2 | 38 | 26 |
| diagnostic_center | 5 | 69 | 41 |
| doctor_clinic_full | 8 | 105 | 64 |
| doctor_clinic_reception | 4 | 51 | 48 |
| hospital | 14 | 130 | 75 |
| lab_with_reception | 5 | 61 | 48 |
| multi_department_center | 11 | 123 | 75 |
| nursing_home | 6 | 54 | 44 |
| polyclinic | 12 | 124 | 75 |
| private_doctor_clinic | 3 | 43 | 36 |
| radiology_with_reception | 5 | 64 | 45 |
| small_clinic | 4 | 51 | 48 |
| standalone_emergency | 5 | 61 | 51 |
| standalone_lab | 3 | 48 | 29 |
| standalone_pharmacy | 3 | 38 | 28 |
| standalone_radiology | 3 | 51 | 26 |
| urgent_care | 8 | 98 | 60 |
| walkin_clinic | 4 | 60 | 49 |

## Top 15 missing links

| # | module | feature | file:line | packages affected |
|---:|---|---|---|---:|
| 1 | reception | `reception.no_show_list` | templates/reception/dashboard_new.html:12 | 17 |
| 2 | reception | `reception.waitlist_management` | templates/reception/dashboard_new.html:12 | 17 |
| 3 | appointments | `booking.booking_no_show_list` | templates/booking/dashboard.html:10 | 15 |
| 4 | appointments | `booking.booking_waitlist_management` | templates/booking/dashboard.html:10 | 15 |
| 5 | doctor | `clinical_coding.cpt_list` | templates/doctor/dashboard.html:234 | 15 |
| 6 | doctor | `clinical_coding.drg_list` | templates/doctor/dashboard.html:234 | 15 |
| 7 | billing | `accountant.daily_audit_report` | app/shared/dashboard_registry.py:400 | 11 |
| 8 | billing | `accountant.debt_tracking_report` | app/shared/dashboard_registry.py:400 | 11 |
| 9 | billing | `accountant.monthly_audit_report` | app/shared/manager_nav_registry.py:88 | 11 |
| 10 | billing | `accountant.financial_report` | app/shared/manager_nav_registry.py:88 | 11 |
| 11 | reporting | `data_warehouse.dashboard` | app/shared/manager_nav_registry.py:217 | 11 |
| 12 | reporting | `pop_health.dashboard` | app/shared/manager_nav_registry.py:217 | 11 |
| 13 | lab | `lab.requests` | templates/lab/process.html:350 | 11 |
| 14 | lab | `lab.test_catalog` | templates/lab/process.html:350 | 11 |
| 15 | pharmacy | `medication.list_prescription_refills` | templates/pharmacy/dashboard_new.html:141 | 9 |

Full machine-readable data: `docs/PAGE_AUDIT/package_matrix.json`.

All 23 package tenants have an active base subscription line; package-version entitlements, tenant_modules and _PRODUCT_PROFILE_SEED agree on the module set for every package. Storage/API limits come only from package_version_limits.
