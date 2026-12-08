"""Provision one tenant per package through the owner UI (production readiness)."""

import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright  # noqa: E402

BASE = 'http://localhost:8000'
ADMIN_PASSWORD = os.environ.get('PLATFORM_ADMIN_PASSWORD', '')
PASSWORD = os.environ.get('AUDIT_PASSWORD', '')
OUT = os.path.join(ROOT, 'docs', 'PAGE_AUDIT', 'package_tenants.json')

PACKAGES = [
    (1, 'private_doctor_clinic', 'private_doctor_clinic'),
    (2, 'doctor_clinic_reception', 'doctor_clinic_reception'),
    (3, 'clinic_with_lab_radiology', 'clinic_with_lab_radiology'),
    (4, 'doctor_clinic_full', 'doctor_clinic_full'),
    (5, 'standalone_lab', 'standalone_lab'),
    (6, 'standalone_radiology', 'standalone_radiology'),
    (7, 'standalone_pharmacy', 'standalone_pharmacy'),
    (8, 'standalone_diagnostics', 'standalone_diagnostics'),
    (9, 'polyclinic', 'polyclinic'),
    (10, 'hospital', 'hospital'),
    (11, 'custom', 'custom'),
]


def login(pg):
    for _ in range(5):
        pg.goto(f'{BASE}/auth/login', wait_until='domcontentloaded')
        pg.fill('#username', 'superadmin')
        pg.fill('#password', ADMIN_PASSWORD)
        pg.select_option('#tenant_slug', 'platform')
        pg.click('button[type=submit]')
        pg.wait_for_timeout(1200)
        if '/auth/login' not in pg.url:
            return
    raise RuntimeError('login failed')


results = []
with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={'width': 1280, 'height': 900})
    login(pg)
    for version_id, slug, profile in PACKAGES:
        tenant_slug = 'pkg-' + slug.replace('_', '-')
        for _attempt in range(4):
            try:
                pg.goto(f'{BASE}/t/platform/owner/provision', wait_until='domcontentloaded')
                pg.wait_for_timeout(250)
                break
            except Exception:  # noqa: BLE001
                pg.wait_for_timeout(600)
        pg.fill('input[name="name"]', f'Package {slug}')
        pg.fill('input[name="slug"]', tenant_slug)
        pg.fill('input[name="contact_email"]', f'admin@{tenant_slug}.local')
        pg.select_option('select[name="product_profile_code"]', profile)
        pg.select_option('select[name="package_version_id"]', str(version_id))
        pg.fill('input[name="admin_username"]', f'admin_{slug}')
        pg.fill('input[name="admin_password"]', PASSWORD)
        pg.fill('input[name="admin_full_name"]', f'Admin {slug}')
        form = pg.locator('form').filter(has=pg.locator('input[name="admin_username"]')).first
        form.evaluate('f => f.submit()')
        pg.wait_for_timeout(1500)
        pg.wait_for_load_state('domcontentloaded')
        pg.wait_for_timeout(250)
        try:
            flash = [s.strip() for s in pg.locator('.flash-message').all_inner_texts()]
        except Exception:  # noqa: BLE001
            flash = []
        ok = 'تم إنشاء العميل' in ' '.join(flash) or 'tenant' in pg.url
        results.append(
            {
                'version_id': version_id,
                'slug': slug,
                'tenant_slug': tenant_slug,
                'ok': ok,
                'flash': flash,
                'url': pg.url,
            }
        )
        print(f'{version_id:2} {slug:26} {"OK" if ok else "CHECK"} {str(flash)[:90]}')
    b.close()

with open(OUT, 'w', encoding='utf-8') as fh:
    json.dump(results, fh, ensure_ascii=False, indent=2)
    fh.write('\n')
print('wrote', OUT)
