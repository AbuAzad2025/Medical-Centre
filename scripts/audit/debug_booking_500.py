import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

os.environ.setdefault('DATABASE_URL', 'postgresql://postgres:REDACTED_DB_PASSWORD@localhost:5433/Medical2026')
os.environ.setdefault('SECRET_KEY', 'REDACTED_SECRET_KEY')
os.environ.setdefault('APP_ENV', 'development')
os.environ.setdefault('RLS_BYPASS_ALLOWED', '1')
os.environ.setdefault('ENABLE_SAAS_MODE', 'true')

from app_factory import create_app

app = create_app('development')
app.config['PROPAGATE_EXCEPTIONS'] = True
with app.test_request_context('/t/dr-ahmed-clinic/booking/dashboard'):
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['_user_id'] = '2'
            sess['_fresh'] = True
        r = c.get('/t/dr-ahmed-clinic/booking/dashboard')
        print('status', r.status_code)
        if r.status_code != 200:
            print(r.get_data(as_text=True)[:3000])
