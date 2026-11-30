"""Verify doctor vs accountant role separation in the solo clinic."""

import os
import re

import requests

BASE = 'http://localhost:8010'
TENANT = 'dr-ahmed-clinic'
CASES = [
    (
        'admin',
        os.environ.get('DOCTOR_PASSWORD', ''),
        ['/doctor/patient-queue', '/doctor/settings', '/booking/dashboard'],
        ['/finance/dashboard'],
    ),
    (
        'accountant_ahmed',
        os.environ.get('ACCOUNTANT_PASSWORD', ''),
        ['/booking/dashboard', '/finance/dashboard'],
        ['/doctor/patient-queue', '/doctor/settings'],
    ),
]

for username, password, allowed, denied in CASES:
    session = requests.Session()
    page = session.get(f'{BASE}/auth/login', timeout=20)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.text)
    csrf = token.group(1) if token else ''
    response = session.post(
        f'{BASE}/auth/login',
        data={
            'csrf_token': csrf,
            'username': username,
            'password': password,
            'tenant_slug': TENANT,
        },
        allow_redirects=False,
        timeout=20,
    )
    print('LOGIN', username, response.status_code, response.headers.get('Location'))
    for path in allowed + denied:
        result = session.get(f'{BASE}/t/{TENANT}{path}', allow_redirects=False, timeout=20)
        expected = 200 if path in allowed else 403
        flag = 'OK' if result.status_code == expected else 'FAIL'
        print(' ', flag, path, result.status_code)
