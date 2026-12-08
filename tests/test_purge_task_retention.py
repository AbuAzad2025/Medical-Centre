"""Regression tests for the scheduled Celery purge tasks in tasks/system_tasks.py.

These tasks used to compute a retention cutoff and then throw it away on a bare
expression line, leaving the DELETE with no WHERE clause at all. Both are
scheduled tasks (tasks.purge_old_audit_logs, tasks.purge_stale_notifications),
so the effect was that each run deleted every row in the table - the entire
audit trail, and every notification plus the whole retry queue - while logging
a reassuring "purged N rows older than 90 days".

The tests below seed one row inside the retention window and one outside it,
run the purge, and assert the fresh row survives. A task that deleted
everything would fail these.
"""

import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.extensions import db


@pytest.mark.usefixtures('app')
class TestPurgeOldAuditLogsRespectsRetention:
    def _seed(self, app):
        from models.audit_trail import AuditTrail
        from tests.tenant_context import bind_tenant_on_g, ensure_default_test_tenant

        tenant = ensure_default_test_tenant(app)
        now = datetime.now(UTC)
        # The task reads the same env-configured retention (7-year HIPAA default
        # since the compliance audit). Seed the "stale" row just past that
        # boundary so it is a genuine purge candidate under the live policy.
        retention_days = int(os.getenv('AUDIT_TRAIL_RETENTION_DAYS', '2555'))
        with app.test_request_context():
            bind_tenant_on_g(tenant, db_session=db.session)
            for row in db.session.execute(select(AuditTrail)).scalars().all():
                db.session.delete(row)
            db.session.commit()

            stale = AuditTrail(
                tenant_id=tenant.id,
                action='backup',
                entity_type='system',
                entity_id=1,
                created_at=now - timedelta(days=retention_days + 1),
            )
            fresh = AuditTrail(
                tenant_id=tenant.id,
                action='restore',
                entity_type='system',
                entity_id=2,
                created_at=now - timedelta(days=2),
            )
            db.session.add_all([stale, fresh])
            db.session.commit()
            return tenant, stale.id, fresh.id

    def _remaining_actions(self, app, tenant):
        from models.audit_trail import AuditTrail
        from tests.tenant_context import bind_tenant_on_g

        with app.test_request_context():
            bind_tenant_on_g(tenant, db_session=db.session)
            rows = db.session.execute(select(AuditTrail)).scalars().all()
            return {r.action for r in rows}

    def test_fresh_audit_rows_survive_the_purge(self, app):
        from tasks.system_tasks import _purge_old_audit_logs

        tenant, _stale_id, _fresh_id = self._seed(app)
        result = _purge_old_audit_logs()

        assert result['deleted'] >= 1
        remaining = self._remaining_actions(app, tenant)
        assert 'restore' in remaining, (
            'the purge removed audit rows that are inside the retention window; '
            'it deleted the whole table instead of filtering on created_at'
        )
        assert 'backup' not in remaining


@pytest.mark.usefixtures('app')
class TestPurgeStaleNotificationsRespectsRetention:
    def _seed(self, app):
        from models.notification import Notification, NotificationQueue
        from tests.tenant_context import bind_tenant_on_g, ensure_default_test_tenant

        tenant = ensure_default_test_tenant(app)
        now = datetime.now(UTC)
        with app.test_request_context():
            bind_tenant_on_g(tenant, db_session=db.session)
            for row in db.session.execute(select(Notification)).scalars().all():
                db.session.delete(row)
            for row in db.session.execute(select(NotificationQueue)).scalars().all():
                db.session.delete(row)
            db.session.commit()

            unread_fresh = Notification(
                tenant_id=tenant.id,
                title='keep-unread',
                message='unread but recent',
                notification_type='info',
                is_read=False,
                sent_at=now - timedelta(days=1),
            )
            read_fresh = Notification(
                tenant_id=tenant.id,
                title='keep-read',
                message='read but recent',
                notification_type='info',
                is_read=True,
                read_at=now - timedelta(days=1),
                sent_at=now - timedelta(days=2),
            )
            pending_retry = NotificationQueue(
                tenant_id=tenant.id,
                user_id=None,
                notification_type='email',
                recipient='pending@example.invalid',
                content='pending',
                status='pending',
                created_at=now - timedelta(days=1),
            )
            db.session.add_all([unread_fresh, read_fresh, pending_retry])
            db.session.commit()
            return tenant

    def _remaining_titles(self, app, tenant):
        from models.notification import Notification
        from tests.tenant_context import bind_tenant_on_g

        with app.test_request_context():
            bind_tenant_on_g(tenant, db_session=db.session)
            rows = db.session.execute(select(Notification)).scalars().all()
            return {r.title for r in rows}

    def test_unread_and_recent_notifications_survive(self, app):
        from tasks.system_tasks import _purge_stale_notifications

        tenant = self._seed(app)
        _purge_stale_notifications()

        remaining = self._remaining_titles(app, tenant)
        assert remaining, (
            'every notification was deleted; the purge filtered on nothing and '
            'removed the whole table'
        )
        assert 'keep-unread' in remaining, 'an unread notification was purged'
        assert 'keep-read' in remaining, 'a recently-read notification was purged'


@pytest.mark.usefixtures('app')
class TestTokenPurge:
    def _seed(self, app):
        from models.user import User
        from tests.tenant_context import bind_tenant_on_g, ensure_default_test_tenant

        tenant = ensure_default_test_tenant(app)
        now = datetime.now(UTC)
        with app.test_request_context():
            bind_tenant_on_g(tenant, db_session=db.session)
            stale = User(
                username='tok_stale',
                email='tok_stale@test.local',
                full_name='Stale',
                role='reception',
                is_active=True,
                tenant_id=tenant.id,
                preferences={
                    'password_reset_token': 'old-token',
                    'password_reset_expires': (now - timedelta(hours=1)).isoformat(),
                },
            )
            fresh = User(
                username='tok_fresh',
                email='tok_fresh@test.local',
                full_name='Fresh',
                role='reception',
                is_active=True,
                tenant_id=tenant.id,
                preferences={
                    'password_reset_token': 'new-token',
                    'password_reset_expires': (now + timedelta(hours=1)).isoformat(),
                },
            )
            stale.set_password('ValidPass123!')
            fresh.set_password('ValidPass123!')
            db.session.add_all([stale, fresh])
            db.session.commit()
            return tenant, stale.id, fresh.id

    def _prefs(self, app, tenant, user_id):
        from models.user import User
        from tests.tenant_context import bind_tenant_on_g

        with app.test_request_context():
            bind_tenant_on_g(tenant, db_session=db.session)
            db.session.expire_all()
            return dict(db.session.get(User, user_id).preferences or {})

    def test_expired_reset_tokens_are_purged_and_live_ones_kept(self, app):
        from tasks.system_tasks import _purge_expired_tokens

        tenant, stale_id, fresh_id = self._seed(app)
        result = _purge_expired_tokens()

        assert result['purged'] >= 1
        stale = self._prefs(app, tenant, stale_id)
        assert 'password_reset_token' not in stale
        assert 'password_reset_expires' not in stale
        fresh = self._prefs(app, tenant, fresh_id)
        assert fresh.get('password_reset_token') == 'new-token', (
            'a token that has not expired was purged'
        )
