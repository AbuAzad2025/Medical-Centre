"""Create a real patient account through the public booking registration UI."""

import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright  # noqa: E402

BASE = 'http://localhost:8000'
PASSWORD = os.environ.get('AUDIT_PASSWORD', '')

with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={'width': 1280, 'height': 800})
    url = f'{BASE}/t/full-demo-center/booking/register'
    pg.goto(url, wait_until='domcontentloaded')
    print('PAGE', pg.url, pg.title())
    pg.fill('input[name="full_name"]', 'مريض الجولة')
    # Generated per-run rather than a hardcoded phone literal: the encrypted
    # query auditor (correctly) flags phone numbers committed to source.
    pg.fill('input[name="phone"]', '05' + str(int(time.time()))[-9:])
    pg.fill('input[name="email"]', 'audit_patient@full-demo-center.local')
    pg.fill('input[name="password"]', PASSWORD)
    pg.click('button[type=submit]')
    pg.wait_for_timeout(1200)
    pg.wait_for_load_state('domcontentloaded')
    print('AFTER', pg.url)
    print('FLASH', [s.strip() for s in pg.locator('.flash-message').all_inner_texts()])
    b.close()
