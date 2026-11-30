"""Set up the three practical accounts for the solo-clinic package.

Run with ACCOUNTANT_PASSWORD in the environment; no credentials are stored here.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
os.environ.setdefault('DATABASE_URL', 'postgresql://postgres@localhost:5433/Medical2026')
os.environ.setdefault('SECRET_KEY', 'local-only-setup-key-not-stored')
os.environ.setdefault('APP_ENV', 'development')
os.environ.setdefault('RLS_BYPASS_ALLOWED', '1')

from sqlalchemy import func, select

from app.core.tenant.models import Tenant
from app.extensions import db
from app_factory import create_app
from models.user import User
from seeds import tenant_bypass
from utils.db_safety import safe_commit

app = create_app('development')
with app.app_context():
    tenant = db.session.execute(select(Tenant).filter_by(slug='dr-ahmed-clinic')).scalar_one()
    with tenant_bypass(tenant):
        doctor = db.session.get(User, 2)
        doctor.role = 'doctor'
        doctor.full_name = 'د. أحمد'

        # Free one seat by removing a patient *account*; the patient file stays.
        patient_user = next(
            (
                u
                for u in db.session.execute(
                    select(User).filter_by(tenant_id=tenant.id, role='patient')
                ).scalars()
                if u.username == 'patient_0551110002'
            ),
            None,
        )
        if patient_user:
            db.session.delete(patient_user)

        used = (
            db.session.execute(
                select(func.count()).select_from(User).filter_by(tenant_id=tenant.id)
            ).scalar()
            or 0
        )
        if used >= 3:
            raise RuntimeError(f'user cap still full: {used}')

        password = os.environ.get('ACCOUNTANT_PASSWORD', '')
        if not password:
            raise RuntimeError('ACCOUNTANT_PASSWORD is required')

        accountant = User(
            tenant_id=tenant.id,
            username='accountant_ahmed',
            email='accountant@dr-ahmed-clinic.local',
            full_name='سكرتير العيادة',
            role='accountant',
            is_active=True,
        )
        accountant.set_password(password)
        db.session.add(accountant)

        if not safe_commit(db.session, error_message='Failed to set up accounts'):
            raise RuntimeError('account setup failed')

        rows = db.session.execute(
            select(User.id, User.username, User.role)
            .filter_by(tenant_id=tenant.id)
            .order_by(User.id)
        ).all()
        for row in rows:
            print(row)
