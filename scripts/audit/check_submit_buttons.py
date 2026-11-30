import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
os.environ.setdefault('DATABASE_URL', 'postgresql://postgres:REDACTED_DB_PASSWORD@localhost:5433/Medical2026')
os.environ.setdefault('SECRET_KEY', 'REDACTED_SECRET_KEY')
os.environ.setdefault('APP_ENV', 'development')
os.environ.setdefault('RLS_BYPASS_ALLOWED', '1')
os.environ.setdefault('ENABLE_SAAS_MODE', 'true')

from sqlalchemy import select

from app.core.tenant.models import Tenant
from app.extensions import db
from app_factory import create_app
from models.user import User
from seeds import tenant_bypass

app = create_app('development')
with app.app_context():
    platform = db.session.execute(select(Tenant).filter_by(slug='platform')).scalar_one()
    with tenant_bypass(platform):
        row = db.session.execute(
            select(User.id)
            .join(Tenant, Tenant.id == User.tenant_id)
            .where(Tenant.slug == 'pkg-doctor-clinic-reception', User.role == 'admin')
        ).first()
    user_id = row[0]

with app.test_client() as client:
    with client.session_transaction() as sess:
        sess['_user_id'] = str(user_id)
        sess['_fresh'] = True
    response = client.get('/t/pkg-doctor-clinic-reception/reception/visits/create')
    html = response.get_data(as_text=True)

for tag in ('<form', '</form>', '<button type="submit"'):
    positions = [m.start() for m in re.finditer(re.escape(tag), html)]
    print(tag, positions[:10])
