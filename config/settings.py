"""
Django settings for UniRide: Ride-Share Hub (GIKI Ride-Share Hub).

Configured in accordance with SRS v1.0 Sections 2.1, 2.4, 2.5, 3.3, 4.1, 5.3, 6.1, and 6.3.
"""

import os
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / '.env')


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {'1', 'true', 'yes', 'on'}


SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'dev-only-uniride-insecure-key-replace-via-env-for-production',
)

DEBUG = _env_bool('DJANGO_DEBUG', default=True)

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1,testserver').split(',')
    if host.strip()
]

if os.environ.get('VERCEL') or os.environ.get('VERCEL_URL'):
    ALLOWED_HOSTS.append('.vercel.app')
    for vercel_host in (os.environ.get('VERCEL_URL'), os.environ.get('VERCEL_PROJECT_PRODUCTION_URL')):
        if vercel_host and vercel_host.strip() not in ALLOWED_HOSTS:
            ALLOWED_HOSTS.append(vercel_host.strip())

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get('DJANGO_CSRF_TRUSTED_ORIGINS', '').split(',')
    if origin.strip()
]
if os.environ.get('VERCEL') or os.environ.get('VERCEL_URL'):
    if 'https://*.vercel.app' not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append('https://*.vercel.app')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'core.apps.CoreConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'core.middleware.ActiveUserAndInactivityMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.uniride_globals',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Database configuration (SRS DB-1, DB-3, PR-6)
# Supports DATABASE_URL / POSTGRES_URL (e.g., Neon, Supabase, Vercel Postgres) or explicit POSTGRES_* env vars.
DATABASE_URL = os.environ.get('DATABASE_URL') or os.environ.get('POSTGRES_URL')
DB_ENGINE = os.environ.get('DB_ENGINE', 'sqlite').strip().lower()
POSTGRES_PASSWORD = os.environ.get('POSTGRES_PASSWORD', '')
CONN_MAX_AGE_VAL = 0 if os.environ.get('VERCEL') else 60

if DATABASE_URL:
    from django.db.backends.postgresql.psycopg_any import IsolationLevel

    parsed = urlparse(DATABASE_URL)
    query_params = parse_qs(parsed.query)
    pg_options = {
        'isolation_level': IsolationLevel.READ_COMMITTED,
    }
    ssl_mode = os.environ.get('POSTGRES_SSLMODE') or (query_params.get('sslmode') or [None])[0]
    if ssl_mode:
        pg_options['sslmode'] = ssl_mode.strip()

    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': unquote(parsed.path.lstrip('/')) or 'postgres',
            'USER': unquote(parsed.username or ''),
            'PASSWORD': unquote(parsed.password or ''),
            'HOST': parsed.hostname or 'localhost',
            'PORT': str(parsed.port or 5432),
            'CONN_MAX_AGE': CONN_MAX_AGE_VAL,
            'OPTIONS': pg_options,
        }
    }
elif DB_ENGINE == 'postgresql' or (DB_ENGINE == 'auto' and POSTGRES_PASSWORD):
    from django.db.backends.postgresql.psycopg_any import IsolationLevel

    pg_options = {
        'isolation_level': IsolationLevel.READ_COMMITTED,
    }
    if os.environ.get('POSTGRES_SSLMODE'):
        pg_options['sslmode'] = os.environ['POSTGRES_SSLMODE'].strip()

    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('POSTGRES_DB', 'uniride'),
            'USER': os.environ.get('POSTGRES_USER', 'postgres'),
            'PASSWORD': POSTGRES_PASSWORD,
            'HOST': os.environ.get('POSTGRES_HOST', 'localhost'),
            'PORT': os.environ.get('POSTGRES_PORT', '5432'),
            'CONN_MAX_AGE': CONN_MAX_AGE_VAL,
            'OPTIONS': pg_options,
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
            'OPTIONS': {
                'timeout': 5,
            },
        }
    }

AUTH_USER_MODEL = 'core.User'

# Password hashing & validation (SRS SEC-1, 4.1.3)
PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
]

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 8},
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Session and Security Settings (SRS 4.1.3, SEC-4, SEC-5, TBD-3)
SESSION_COOKIE_AGE = 7200  # 2 hours inactivity timeout
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True

if not DEBUG:
    SECURE_SSL_REDIRECT = _env_bool('DJANGO_SECURE_SSL_REDIRECT', default=True)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

LOGIN_URL = 'core:login'
LOGIN_REDIRECT_URL = 'core:home'
LOGOUT_REDIRECT_URL = 'core:login'

# Internationalisation (SRS 6.3: English, Rs., DD Mon YYYY, 12-hour PKT UTC+5)
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Karachi'
USE_I18N = True
USE_TZ = True
DATE_FORMAT = 'd M Y'
TIME_FORMAT = 'h:i A'
DATETIME_FORMAT = 'd M Y, h:i A'

# Static files
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
WHITENOISE_USE_FINDERS = True

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Email / Optional Institutional Verification (SRS TBD-4)
EMAIL_VERIFICATION_ENABLED = _env_bool('EMAIL_VERIFICATION_ENABLED', default=False)
EMAIL_VERIFICATION_EXPIRY_HOURS = int(os.environ.get('EMAIL_VERIFICATION_EXPIRY_HOURS', '24'))
EMAIL_BACKEND = os.environ.get(
    'EMAIL_BACKEND',
    'django.core.mail.backends.console.EmailBackend',
)
EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_USE_TLS = _env_bool('EMAIL_USE_TLS', default=True)
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'noreply@uniride.local')

# Domain Business Rules & Limits (SRS Appendix C TBDs & Section 5)
UNIRIDE_MAX_SEATS_CAPACITY = int(os.environ.get('UNIRIDE_MAX_SEATS_CAPACITY', '60'))
UNIRIDE_MAX_SEATS_PER_BOOKING = int(os.environ.get('UNIRIDE_MAX_SEATS_PER_BOOKING', '6'))
UNIRIDE_POLL_INTERVAL_SECONDS = int(os.environ.get('UNIRIDE_POLL_INTERVAL_SECONDS', '30'))
UNIRIDE_CANCELLATION_CUTOFF_HOURS = int(os.environ.get('UNIRIDE_CANCELLATION_CUTOFF_HOURS', '2'))
UNIRIDE_MAX_FAILED_LOGINS = 5
UNIRIDE_LOGIN_LOCKOUT_MINUTES = 15
UNIRIDE_RIDES_PER_PAGE = 20
UNIRIDE_LOCK_TIMEOUT_MS = 5000
