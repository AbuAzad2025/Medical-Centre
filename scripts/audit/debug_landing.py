import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
os.environ.setdefault('DATABASE_URL', 'postgresql://postgres:testpass@localhost:5433/Medical2026')
os.environ.setdefault('SECRET_KEY', 'local-debug-key-0123456789-abcdefgh')
os.environ.setdefault('APP_ENV', 'development')
os.environ.setdefault('RLS_BYPASS_ALLOWED', '1')

from app_factory import create_app

app = create_app('development')
app.config['PROPAGATE_EXCEPTIONS'] = True
with app.test_client() as client:
    response = client.get('/?lang=ar')
    print('status', response.status_code)
