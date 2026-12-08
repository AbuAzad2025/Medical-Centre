"""
إعدادات النظام - Configuration (PostgreSQL Only)
"""

import logging
import logging.config
import os
import re
from datetime import timedelta

# PII Redaction & Structured Logging
PII_PATTERNS = [
    (re.compile(r'\b\d{3}-\d{2}-\d{4}\b'), '[SSN]'),  # US SSN
    (re.compile(r'\b\d{14}\b'), '[NATIONAL_ID]'),  # 14-digit national ID
    (re.compile(r'\b[\w.+-]+@[\w-]+\.[\w.-]+\b'), '[EMAIL]'),  # email
    (re.compile(r'\b(?:\d{4}[-\s]?){3}\d{4}\b'), '[CARD]'),  # credit card
    (re.compile(r'(?:\+?96[0-9])?\s*\d{2,4}\s*\d{3,4}\s*\d{3,4}'), '[PHONE]'),  # phone
    (re.compile(r'password["\']?\s*[:=]\s*["\']?[^"\'\s]+'), 'password=[REDACTED]'),  # password
    (re.compile(r'api[_-]?key["\']?\s*[:=]\s*["\']?[^"\'\s]+'), 'api_key=[REDACTED]'),  # api key
]


# --- Stylesheet order -------------------------------------------------------
# The <link> list used to be hand-written in five shells, so adding or
# reordering a stylesheet meant five edits and a silent inconsistency was
# possible. Order is load-bearing for the cascade, so it is declared once here
# and rendered by the stylesheets() Jinja global. Adding a file is a one-line
# change and every shell picks it up.
STYLESHEET_VENDOR = (
    'vendor/fonts/fonts.css',
    'vendor/fontawesome/css/all.min.css',
    'vendor/bootstrap/css/bootstrap.rtl.min.css',
)

STYLESHEET_SHARED = (
    'css/design-tokens.css',
    'css/clinical.css',
    'css/core.css',
    'css/components.css',
    'css/layout.css',
    'css/mobile.css',
)

# Per-shell additions, appended after the shared set.
STYLESHEET_SHELL_EXTRAS = {
    'base': (
        'css/journey.css',
        'css/touch.css',
        'css/motion.css',
        'css/medical-polish.css',
    ),
    'platform': ('css/platform.css', 'css/medical-polish.css'),
    'portal': (
        'css/portal.css',
        'css/touch.css',
        'css/medical-polish.css',
    ),
    'kiosk': ('css/touch.css', 'css/kiosk.css', 'css/medical-polish.css'),
    'pwa': (),
}


class PiiRedactingFormatter(logging.Formatter):
    """Formatter that redacts PII from log messages."""

    def format(self, record):
        msg = super().format(record)
        for pattern, replacement in PII_PATTERNS:
            msg = pattern.sub(replacement, msg)
        return msg


class TraceIdFilter(logging.Filter):
    """Inject trace_id and tenant_id into log records."""

    def filter(self, record):
        try:
            from flask import g

            record.trace_id = getattr(g, 'trace_id', '-')
            record.tenant_id = getattr(g, 'tenant_id', '-')
        except RuntimeError:
            record.trace_id = '-'
            record.tenant_id = '-'
        return True


# Logging configuration dict for dictConfig
def get_logging_config(log_level='INFO', json_format=False):
    """Return logging configuration dict for dictConfig."""
    fmt = '%(asctime)s | %(levelname)s | %(name)s | trace_id=%(trace_id)s tenant=%(tenant_id)s | %(message)s'
    handlers = {
        'console': {
            'class': 'logging.StreamHandler',
            'level': log_level,
            'formatter': 'standard',
            'stream': 'ext://sys.stdout',
            'filters': ['trace_id'],
        },
    }
    formatters = {
        'standard': {
            '()': 'config.PiiRedactingFormatter' if not json_format else 'config.JsonFormatter',
            'format': fmt,
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
    }
    filters = {
        'trace_id': {
            '()': 'config.TraceIdFilter',
        },
    }
    if json_format:
        # Add a JSON formatter for structured logging
        formatters['json'] = {
            '()': 'config.JsonFormatter',
        }
        handlers['console']['formatter'] = 'json'
    return {
        'version': 1,
        'disable_existing_loggers': False,
        'filters': filters,
        'formatters': formatters,
        'handlers': handlers,
        'root': {
            'level': log_level,
            'handlers': ['console'],
        },
        'loggers': {
            'sqlalchemy.engine': {'level': 'WARNING'},
            'werkzeug': {'level': 'WARNING'},
            # Gunicorn's own loggers must not propagate to root: their
            # records use %-style args that crash our PII formatter
            # (TypeError %d), swallowing real tracebacks. Route them through
            # the same console handler instead.
            'gunicorn.error': {'level': log_level, 'propagate': False},
            'gunicorn.access': {'level': log_level, 'propagate': False},
        },
    }


class JsonFormatter(logging.Formatter):
    """JSON formatter for structured logging."""

    import json

    def format(self, record):
        log_obj = {
            'timestamp': self.formatTime(record, self.datefmt),
            'level': record.levelname,
            'logger': record.name,
            'trace_id': getattr(record, 'trace_id', '-'),
            'tenant_id': getattr(record, 'tenant_id', '-'),
            'message': record.getMessage(),
            'module': record.module,
            'function': record.funcName,
            'line': record.lineno,
        }
        if record.exc_info:
            log_obj['exception'] = self.formatException(record.exc_info)
        return self.json.dumps(log_obj, ensure_ascii=False)


# Configuration Classes


class Config:
    """الإعدادات الأساسية — PostgreSQL فقط"""

    # Public hosted payment page for platform donations.
    PLATFORM_DONATION_CHECKOUT_URL = os.environ.get('PLATFORM_DONATION_CHECKOUT_URL', '')

    # PostgreSQL فقط — no SQLite fallback in production/development
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL') or os.environ.get(
        'SQLALCHEMY_DATABASE_URI'
    )
    if not SQLALCHEMY_DATABASE_URI:
        # Allow subclasses (TestingConfig) to set their own fallback
        pass

    # إعدادات PostgreSQL — مع مهلة بيان لمنع الاستعلامات العالقة (DoS)
    _stmt_timeout_ms = int(os.environ.get('DB_STATEMENT_TIMEOUT_MS', '30000'))  # 30s افتراضي
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_size': int(os.environ.get('DB_POOL_SIZE', '20')),
        'pool_pre_ping': True,
        'pool_recycle': int(os.environ.get('DB_POOL_RECYCLE', '300')),
        'pool_timeout': int(os.environ.get('DB_POOL_TIMEOUT', '30')),
        'max_overflow': int(os.environ.get('DB_POOL_MAX_OVERFLOW', '40')),
        'echo': False,
        'connect_args': {
            'options': f'-c statement_timeout={_stmt_timeout_ms}',
            'connect_timeout': 10,
        },
    }

    # إعدادات Flask
    # SERVER_NAME = '127.0.0.1:8080'
    SECRET_KEY = os.environ.get('SECRET_KEY')
    if not SECRET_KEY:
        raise RuntimeError(
            'SECRET_KEY environment variable is required. Set it before running the application.'
        )
    # Fail closed on a short signing key. SECRET_KEY signs the session cookie, so
    # its length is the brute-force budget on session forgery; a 32-byte floor is
    # the 256-bit baseline. Previously any non-empty value was accepted, so a
    # one-character key produced a running, forgeable deployment. Both the local
    # .env (64 chars) and CI (38) already clear this.
    if len(SECRET_KEY.encode('utf-8')) < 32:
        raise RuntimeError(
            f'SECRET_KEY must be at least 32 bytes (256-bit); '
            f'got {len(SECRET_KEY.encode("utf-8"))}. Generate one with '
            f'`python -c "import secrets; print(secrets.token_urlsafe(48))"`.'
        )

    # إعدادات الأداء
    JSON_SORT_KEYS = False
    JSONIFY_PRETTYPRINT_REGULAR = False
    SEND_FILE_MAX_AGE_DEFAULT = 31536000  # سنة واحدة للكاش
    DEFAULT_CURRENCY = os.environ.get('DEFAULT_CURRENCY') or 'ILS'

    # Secret used to verify HMAC-SHA256 signatures for Ghost Mode (Master
    # Impersonation). MUST be set in production/staging — fail-closed.
    _ghost_secret_env = os.environ.get('PLATFORM_OWNER_SECRET')
    if not _ghost_secret_env:
        _env = (os.environ.get('APP_ENV') or os.environ.get('FLASK_ENV') or '').lower()
        if _env in ('production', 'staging'):
            raise RuntimeError(
                'PLATFORM_OWNER_SECRET is required in production/staging. '
                'Set a 32+ char random secret; refusing to start with dev fallback.'
            )
        _ghost_secret_env = 'dev-ghost-secret'
    PLATFORM_OWNER_SECRET = _ghost_secret_env

    # ========== SaaS Multi-Tenancy Configuration ==========
    # Deployment mode:
    #   single_install — one standalone customer, no tenant enforcement (default).
    #   saas           — ENABLE_SAAS_MODE=True, tenant resolution + module guards enforced.
    DEPLOYMENT_MODE = os.environ.get('DEPLOYMENT_MODE', 'single_install').strip().lower()
    # Explicit SaaS flag — overrides DEPLOYMENT_MODE if set.
    # Accepts: true/on/1 (any casing) for enabled.
    ENABLE_SAAS_MODE = (
        os.environ.get('ENABLE_SAAS_MODE', '').lower() in ('true', 'on', '1')
        if os.environ.get('ENABLE_SAAS_MODE') is not None
        else DEPLOYMENT_MODE == 'saas'
    )
    # Tenant resolution strategy: domain, subdomain, path, or all (comma-separated)
    TENANT_RESOLUTION_MODE = os.environ.get('TENANT_RESOLUTION_MODE', 'path').strip().lower()
    # Base domain for subdomain-based resolution, e.g. "example.com" → tenant.example.com
    TENANT_BASE_DOMAIN = os.environ.get('TENANT_BASE_DOMAIN', '').strip().lower()
    # Auto-create default tenant on first run (dev/test convenience)
    TENANT_AUTO_CREATE = os.environ.get('TENANT_AUTO_CREATE', 'false').lower() in (
        'true',
        'on',
        '1',
    )
    TENANT_DEFAULT_SLUG = os.environ.get('TENANT_DEFAULT_SLUG', 'default').strip().lower()

    # إعدادات قاعدة البيانات
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_RECORD_QUERIES = True

    # إعدادات الجلسة
    PERMANENT_SESSION_LIFETIME = timedelta(hours=24)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SECURE = os.environ.get('SESSION_COOKIE_SECURE', 'false').lower() in (
        'true',
        'on',
        '1',
    )
    SESSION_COOKIE_SAMESITE = 'Lax'

    # إعدادات جلسة Redis (Flask-Session)
    SESSION_TYPE = os.environ.get('SESSION_TYPE', 'filesystem')  # filesystem, redis, sqlalchemy
    SESSION_REDIS_URL = os.environ.get('SESSION_REDIS_URL')  # redis://host:port/db
    SESSION_REDIS_PREFIX = os.environ.get('SESSION_REDIS_PREFIX', 'medical_session:')
    SESSION_USE_SIGNER = True
    SESSION_PERMANENT = True
    SESSION_KEY_PREFIX = 'medical:'
    # تفعيل Redis session في الإنتاج إذا توفر SESSION_REDIS_URL
    if SESSION_TYPE == 'redis' and not SESSION_REDIS_URL:
        # fallback to filesystem if Redis not configured
        SESSION_TYPE = 'filesystem'

    # إعدادات WTF
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600

    # إعدادات المستخدم الافتراضي — يجب توفيرها عبر environment variables
    DEFAULT_ADMIN_USERNAME = os.environ.get('DEFAULT_ADMIN_USERNAME')
    DEFAULT_ADMIN_PASSWORD = os.environ.get('DEFAULT_ADMIN_PASSWORD')
    DEFAULT_ADMIN_EMAIL = os.environ.get('DEFAULT_ADMIN_EMAIL')
    DEFAULT_ADMIN_NAME = os.environ.get('DEFAULT_ADMIN_NAME') or 'مدير النظام'

    # إعدادات البريد الإلكتروني
    MAIL_SERVER = os.environ.get('MAIL_SERVER') or 'localhost'
    MAIL_PORT = int(os.environ.get('MAIL_PORT') or 587)
    MAIL_USE_TLS = os.environ.get('MAIL_USE_TLS', 'true').lower() in ['true', 'on', '1']
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER') or 'noreply@medical.com'

    # إعدادات الملفات
    UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'uploads')
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16MB

    # إعدادات التخزين السحابي (S3/MinIO)
    STORAGE_BACKEND = os.environ.get('STORAGE_BACKEND', 'local').lower()  # local, s3, minio
    S3_BUCKET = os.environ.get('S3_BUCKET')
    S3_REGION = os.environ.get('S3_REGION', 'us-east-1')
    S3_ENDPOINT_URL = os.environ.get('S3_ENDPOINT_URL')  # For MinIO
    S3_ACCESS_KEY = os.environ.get('S3_ACCESS_KEY')
    S3_SECRET_KEY = os.environ.get('S3_SECRET_KEY')
    S3_PRESIGNED_URL_EXPIRY = int(os.environ.get('S3_PRESIGNED_URL_EXPIRY', '3600'))  # 1 hour
    S3_FORCE_PATH_STYLE = os.environ.get('S3_FORCE_PATH_STYLE', 'false').lower() in (
        'true',
        'on',
        '1',
    )

    # إعدادات التحقق من الملفات
    ALLOWED_UPLOAD_EXTENSIONS = os.environ.get(
        'ALLOWED_UPLOAD_EXTENSIONS', 'pdf,png,jpg,jpeg,gif,doc,docx,xls,xlsx,txt,csv,dcm'
    ).split(',')
    MAX_FILE_SIZE_MB = int(os.environ.get('MAX_FILE_SIZE_MB', '16'))

    # إعدادات التقارير
    REPORT_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'reports')
    PDF_TEMPLATE_FOLDER = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), 'templates', 'pdf'
    )

    # ملاحظة: تم تجنّب تكرار تعريف SQLALCHEMY_ENGINE_OPTIONS


class DevelopmentConfig(Config):
    """إعدادات التطوير — PostgreSQL فقط"""

    DEBUG = True
    SQLALCHEMY_DATABASE_URI = (
        os.environ.get('DEV_DATABASE_URL')
        or os.environ.get('DATABASE_URL')
        or os.environ.get('SQLALCHEMY_DATABASE_URI')
    )
    if not SQLALCHEMY_DATABASE_URI:
        raise RuntimeError(
            'DEV_DATABASE_URL أو DATABASE_URL أو SQLALCHEMY_DATABASE_URI '
            'مطلوبة للتطوير. PostgreSQL فقط.'
        )

    TESTING = False
    WTF_CSRF_ENABLED = True
    LOG_LEVEL = 'DEBUG'
    LOG_TO_STDOUT = True
    # إعادة تحميل القوالب تلقائياً في التطوير حتى تظهر التعديلات دون إعادة تشغيل
    TEMPLATES_AUTO_RELOAD = True
    # Cache static assets briefly in development (production uses 1 year).
    SEND_FILE_MAX_AGE_DEFAULT = 3600


class ProductionConfig(Config):
    """إعدادات الإنتاج — PostgreSQL فقط"""

    DEBUG = False
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL') or os.environ.get(
        'SQLALCHEMY_DATABASE_URI'
    )
    if not SQLALCHEMY_DATABASE_URI:
        raise RuntimeError(
            'DATABASE_URL أو SQLALCHEMY_DATABASE_URI مطلوبة للإنتاج. PostgreSQL فقط.'
        )

    SESSION_COOKIE_SECURE = os.environ.get('SESSION_COOKIE_SECURE', 'true').lower() in [
        'true',
        'on',
        '1',
    ]
    REMEMBER_COOKIE_SECURE = os.environ.get('REMEMBER_COOKIE_SECURE', 'true').lower() in [
        'true',
        'on',
        '1',
    ]
    SESSION_COOKIE_SAMESITE = 'Lax'
    WTF_CSRF_ENABLED = True
    LOG_LEVEL = 'INFO'
    LOG_TO_STDOUT = False
    # Hardening: enforce Redis session in production for horizontal scaling
    SESSION_TYPE = 'redis'
    SESSION_REDIS_URL = os.environ.get('SESSION_REDIS_URL') or os.environ.get('REDIS_URL')


class LocalConfig(Config):
    """إعدادات التشغيل المحلي — PostgreSQL فقط"""

    DEBUG = True
    TESTING = False
    SQLALCHEMY_DATABASE_URI = (
        os.environ.get('LOCAL_DATABASE_URL')
        or os.environ.get('DATABASE_URL')
        or os.environ.get('SQLALCHEMY_DATABASE_URI')
    )
    if not SQLALCHEMY_DATABASE_URI:
        raise RuntimeError(
            'LOCAL_DATABASE_URL أو DATABASE_URL أو SQLALCHEMY_DATABASE_URI '
            'مطلوبة للتشغيل المحلي. PostgreSQL فقط.'
        )
    SESSION_COOKIE_SECURE = False
    WTF_CSRF_ENABLED = True
    LOG_LEVEL = 'DEBUG'
    LOG_TO_STDOUT = True


class TestingConfig(Config):
    """إعدادات الاختبار — SQLite fallback إن لم تتوفر PostgreSQL"""

    TESTING = True
    WTF_CSRF_ENABLED = False
    # Load .env first so tests can pick up DATABASE_URL if present
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:
        pass
    SQLALCHEMY_DATABASE_URI = (
        os.environ.get('TEST_DATABASE_URL')
        or os.environ.get('DATABASE_URL')
        or os.environ.get('SQLALCHEMY_DATABASE_URI')
        or 'sqlite:///:memory:'
    )
    if SQLALCHEMY_DATABASE_URI.startswith('sqlite'):
        SQLALCHEMY_ENGINE_OPTIONS = {}
        SQLALCHEMY_TRACK_MODIFICATIONS = False
    elif SQLALCHEMY_DATABASE_URI.startswith('postgresql'):
        try:
            import psycopg2  # noqa: F401
        except ImportError:
            SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
            SQLALCHEMY_ENGINE_OPTIONS = {}
            SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Provide a default SECRET_KEY for testing so tests don't need the env var
    if not os.environ.get('SECRET_KEY'):
        SECRET_KEY = 'test-secret-key'

    LOGIN_DISABLED = False


# قاموس الإعدادات
config = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'testing': TestingConfig,
    'local': LocalConfig,
    'default': DevelopmentConfig,
}
