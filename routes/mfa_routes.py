"""
Two-Factor Authentication Routes
"""

import base64
import hashlib
import io
import json
import secrets
from datetime import UTC, datetime

import pyotp
import qrcode
import qrcode.image.svg
from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import select

from app.core.rate_limiter import rate_limit
from app.extensions import db
from models import MFALoginAttempt, UserMFASettings
from utils.db_safety import safe_commit
from utils.decorators import handle_route_errors

mfa_bp = Blueprint('mfa', __name__)


@mfa_bp.route('/setup', methods=['GET', 'POST'])
@login_required
@handle_route_errors
def setup():
    mfa = (
        db.session.execute(select(UserMFASettings).filter_by(user_id=current_user.id))
        .scalars()
        .first()
    )
    if not mfa:
        mfa = UserMFASettings(user_id=current_user.id)
        db.session.add(mfa)
        safe_commit(db.session, error_message='database commit failed', reraise=True)

    if mfa.totp_enabled:
        flash('2FA مفعّل بالفعل', 'info')
        return redirect(url_for('mfa.status'))

    if request.method == 'POST':
        code = request.form.get('code', '').strip()
        if not mfa.totp_secret:
            flash('لم يتم إنشاء سر TOTP. يرجى تحديث الصفحة.', 'danger')
            return redirect(url_for('mfa.setup'))

        totp = pyotp.TOTP(mfa.totp_secret)
        if totp.verify(code, valid_window=1):
            mfa.totp_enabled = True
            mfa.totp_verified = True
            mfa.last_mfa_at = datetime.now(UTC)
            # Generate backup codes
            # 64-bit codes: the old token_hex(4) was 32 bits, brute-forceable
            # offline from a leaked hash list. Stored with a salted password
            # hash; the verify path still accepts legacy unsalted SHA-256 rows.
            from werkzeug.security import generate_password_hash as _hash_code

            codes = [secrets.token_hex(8) for _ in range(10)]
            mfa.backup_codes = json.dumps([_hash_code(c) for c in codes])
            safe_commit(db.session, error_message='database commit failed', reraise=True)
            flash('تم تفعيل 2FA بنجاح!', 'success')
            return render_template('mfa/backup_codes.html', codes=codes)
        flash('الرمز غير صحيح. حاول مرة أخرى.', 'danger')

    # Generate new secret if not exists
    if not mfa.totp_secret:
        mfa.totp_secret = pyotp.random_base32()
        safe_commit(db.session, error_message='database commit failed', reraise=True)

    totp = pyotp.TOTP(mfa.totp_secret)
    provisioning_uri = totp.provisioning_uri(
        name=current_user.email or current_user.username, issuer_name='Azad Medical'
    )

    # Generate QR code
    factory = qrcode.image.svg.SvgImage
    qr = qrcode.make(provisioning_uri, image_factory=factory)
    buf = io.BytesIO()
    qr.save(buf)
    qr_b64 = base64.b64encode(buf.getvalue()).decode()

    return render_template('mfa/setup.html', qr_code=qr_b64, secret=mfa.totp_secret)


@mfa_bp.route('/verify', methods=['GET', 'POST'])
@rate_limit(max_requests=5, window_seconds=60, namespace='mfa_verify')
@handle_route_errors
def verify():
    user_id = session.get('mfa_pending_user_id')
    if not user_id:
        return redirect(url_for('auth.login'))

    mfa = db.session.execute(select(UserMFASettings).filter_by(user_id=user_id)).scalars().first()
    if not mfa or not mfa.totp_enabled:
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        code = request.form.get('code', '').strip()
        backup_code = request.form.get('backup_code', '').strip()

        success = False
        method = 'totp'

        if code:
            totp = pyotp.TOTP(mfa.totp_secret)
            if totp.verify(code, valid_window=1):
                success = True
        elif backup_code:
            if mfa.backup_codes:
                stored = json.loads(mfa.backup_codes) if mfa.backup_codes else []
                # Legacy rows are unsalted SHA-256 hex; new rows are salted
                # password hashes. Accept both so old codes keep working.
                legacy = hashlib.sha256(backup_code.encode()).hexdigest()
                matched = legacy if legacy in stored else None
                if matched is None:
                    from werkzeug.security import check_password_hash

                    for candidate in stored:
                        if candidate.startswith(('scrypt:', 'pbkdf2:')) and check_password_hash(
                            candidate, backup_code
                        ):
                            matched = candidate
                            break
                if matched is not None:
                    success = True
                    method = 'backup'
                    # Remove used code
                    stored.remove(matched)
                    mfa.backup_codes = json.dumps(stored)

        # Log attempt
        attempt = MFALoginAttempt(
            user_id=user_id,
            ip_address=request.remote_addr,
            user_agent=request.user_agent.string[:255] if request.user_agent else None,
            success=success,
            method=method,
            failure_reason=None if success else 'Invalid code',
        )
        db.session.add(attempt)

        if success:
            mfa.last_mfa_at = datetime.now(UTC)
            safe_commit(db.session, error_message='database commit failed', reraise=True)
            tenant_slug = session.pop('mfa_pending_tenant_slug', None)
            remember = session.pop('mfa_pending_remember', False)
            next_target = session.pop('mfa_pending_next', '') or ''
            session.pop('mfa_pending_user_id', None)
            from flask_login import login_user

            from app.core.tenant.models import Tenant
            from app.shared.enums import TenantStatus
            from models import User

            user = db.session.get(User, user_id)
            if not user or not user.is_active:
                flash('حساب المستخدم غير مفعل', 'error')
                return redirect(url_for('auth.login'))
            tenant = db.session.get(Tenant, user.tenant_id) if user.tenant_id else None
            if tenant and tenant.status not in (
                TenantStatus.ACTIVE,
                TenantStatus.TRIAL,
                TenantStatus.PENDING,
            ):
                flash('الاشتراك موقوف أو منتهٍ. تواصل مع إدارة المنصة.', 'error')
                return redirect(url_for('auth.login'))
            # Rotate the session id at the authentication boundary so a
            # pre-login session id (which an attacker could have planted) is
            # worthless afterwards. Fall back to clearing the data when the
            # session backend has no regenerate().
            interface = current_app.session_interface
            if hasattr(interface, 'regenerate'):
                interface.regenerate(session)
            else:
                session.clear()
            login_user(user, remember=bool(remember))
            session['tenant_id'] = user.tenant_id
            if tenant_slug:
                session['tenant_slug'] = tenant_slug
            from services.dashboard_routing import resolve_dashboard_for_user

            redirect_url = url_for(resolve_dashboard_for_user(user))
            same_tenant = tenant is not None and user.tenant_id == tenant.id
            if tenant_slug and same_tenant:
                redirect_url = f'/t/{tenant_slug}{redirect_url}'
            if (
                next_target
                and next_target.startswith('/')
                and not next_target.startswith('//')
                and '\\' not in next_target
            ):
                redirect_url = next_target
            flash('تم التحقق بنجاح', 'success')
            return redirect(redirect_url)
        safe_commit(db.session, error_message='database commit failed', reraise=True)
        flash('رمز التحقق غير صحيح', 'danger')

    return render_template('mfa/verify.html')


@mfa_bp.route('/status')
@login_required
@handle_route_errors
def status():
    mfa = (
        db.session.execute(select(UserMFASettings).filter_by(user_id=current_user.id))
        .scalars()
        .first()
    )
    return render_template('mfa/status.html', mfa=mfa)


@mfa_bp.route('/disable', methods=['POST'])
@login_required
@handle_route_errors
def disable():
    mfa = (
        db.session.execute(select(UserMFASettings).filter_by(user_id=current_user.id))
        .scalars()
        .first()
    )
    if mfa:
        mfa.totp_enabled = False
        mfa.totp_verified = False
        mfa.totp_secret = None
        mfa.backup_codes = None
        safe_commit(db.session, error_message='database commit failed', reraise=True)
        flash('تم تعطيل 2FA', 'info')
    return redirect(url_for('mfa.status'))


@mfa_bp.route('/api/check', methods=['POST'])
@rate_limit(max_requests=10, window_seconds=60, namespace='mfa_api_check')
@handle_route_errors
def api_check():
    """API endpoint for 2FA verification during login flow

    Only the pending user id kept server-side in the session is accepted. The
    caller-supplied ``user_id`` that used to be honoured here let anyone probe
    whether a TOTP code is valid for an arbitrary user id - an unauthenticated
    MFA oracle.
    """
    data = request.get_json() or {}
    user_id = session.get('mfa_pending_user_id')
    code = data.get('code', '').strip()

    if not user_id or not code:
        return {'success': False, 'error': 'Missing parameters'}, 400

    mfa = db.session.execute(select(UserMFASettings).filter_by(user_id=user_id)).scalars().first()
    if not mfa or not mfa.totp_enabled:
        return {'success': False, 'error': '2FA not enabled'}, 400

    totp = pyotp.TOTP(mfa.totp_secret)
    if totp.verify(code, valid_window=1):
        mfa.last_mfa_at = datetime.now(UTC)
        safe_commit(db.session, error_message='database commit failed', reraise=True)
        return {'success': True}
    return {'success': False, 'error': 'Invalid code'}, 401
