"""
Base Django settings for the White-Label Multi-Tenant Haji Management SaaS CRM.
Tenant databases are NEVER hardcoded here; they are resolved dynamically from the Master database.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent

load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'django-insecure-dev-only-change-before-production-almuqaddas-1991',
)

TENANT_DB_ENCRYPTION_KEY = os.environ.get('TENANT_DB_ENCRYPTION_KEY', '')

DEBUG = os.environ.get('DJANGO_DEBUG', 'True').strip().lower() in ('1', 'true', 'yes')

# Platform Configuration Defaults (needed before ALLOWED_HOSTS / CSRF_TRUSTED_ORIGINS)
PLATFORM_NAME = os.environ.get('PLATFORM_NAME', 'Al-Muqaddas SaaS Platform')
PLATFORM_DOMAIN = os.environ.get('PLATFORM_DOMAIN', 'localhost').strip().lower().rstrip('/')

_env_hosts = [
    h.strip()
    for h in os.environ.get('DJANGO_ALLOWED_HOSTS', '').split(',')
    if h.strip() and h.strip() != 'DJANGO_ALLOWED_HOSTS' and ' ' not in h.strip()
]
if _env_hosts:
    ALLOWED_HOSTS = list(dict.fromkeys(_env_hosts))
else:
    ALLOWED_HOSTS = [
        'localhost',
        '127.0.0.1',
        '.localhost',
        'crm.teamalmuqaddas.tech',
        '.crm.teamalmuqaddas.tech',
    ]

if PLATFORM_DOMAIN and PLATFORM_DOMAIN != 'localhost':
    for _h in (PLATFORM_DOMAIN, f'.{PLATFORM_DOMAIN}'):
        if _h not in ALLOWED_HOSTS:
            ALLOWED_HOSTS.append(_h)


def _clean_origin(origin):
    o = (origin or '').strip().rstrip('/')
    if not o or o.endswith(':') or '://' not in o:
        return ''
    return o


_env_origins = [
    _clean_origin(o)
    for o in os.environ.get('DJANGO_CSRF_TRUSTED_ORIGINS', '').split(',')
]
CSRF_TRUSTED_ORIGINS = [o for o in _env_origins if o]
if not CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS = [
        'http://localhost:8000',
        'http://127.0.0.1:8000',
        'http://*.localhost:8000',
    ]

if PLATFORM_DOMAIN and PLATFORM_DOMAIN != 'localhost':
    for _scheme in ('https', 'http'):
        for _origin in (f'{_scheme}://{PLATFORM_DOMAIN}', f'{_scheme}://*.{PLATFORM_DOMAIN}'):
            if _origin not in CSRF_TRUSTED_ORIGINS:
                CSRF_TRUSTED_ORIGINS.append(_origin)
PLATFORM_APPS = [
    'platform_core',
    'platform_admin',
    'subscriptions',
]

TENANT_APPS = [
    'tenant_core',
    'accounts',
    'agents',
    'hajis',
    'packages',
    'bookings',
    'payments',
    'documents',
    'agreements',
    'bulk_imports',
    'reports',
    'audit',
    'api',
]

SHARED_DJANGO_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'corsheaders',
    'rest_framework',
]

INSTALLED_APPS = SHARED_DJANGO_APPS + PLATFORM_APPS + TENANT_APPS

MIDDLEWARE = [
    'tenant_core.middleware.ProxySSLHeaderMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'tenant_core.middleware.TenantResolutionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'platform_core.middleware.PlatformAuthMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'audit.middleware.AuditRequestMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [
            BASE_DIR / 'templates' / 'tenant',
            BASE_DIR / 'templates',
        ],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'tenant_core.context.tenant_globals',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'

# Persistent Application Data Root (set outside Git repo on servers, e.g. /home/USER/appdata/SR-CRM)
def _resolve_storage_path(env_keys, default_path):
    if isinstance(env_keys, str):
        env_keys = (env_keys,)
    for key in env_keys:
        raw = os.environ.get(key, '').strip()
        if raw:
            p = Path(raw)
            return p if p.is_absolute() else (BASE_DIR / p)
    return default_path


_raw_app_data_dir = os.environ.get('APP_DATA_DIR', '').strip()
if _raw_app_data_dir:
    _ad = Path(_raw_app_data_dir)
    APP_DATA_DIR = _ad if _ad.is_absolute() else (BASE_DIR / _ad)
else:
    APP_DATA_DIR = None

MASTER_DB_PATH = _resolve_storage_path(
    ('MASTER_DB_PATH', 'DB_PATH'),
    (APP_DATA_DIR / 'databases' / 'master_db.sqlite3') if APP_DATA_DIR else (BASE_DIR / 'master_db.sqlite3'),
)
TENANT_DB_DIR = _resolve_storage_path(
    'TENANT_DB_DIR',
    (APP_DATA_DIR / 'databases' / 'tenants') if APP_DATA_DIR else (BASE_DIR / 'tenant_dbs'),
)
BACKUP_DIR = _resolve_storage_path(
    'BACKUP_DIR',
    (APP_DATA_DIR / 'backups') if APP_DATA_DIR else (BASE_DIR / 'backups'),
)
ALLOW_DB_INIT = os.environ.get('ALLOW_DB_INIT', 'False').strip().lower() in ('1', 'true', 'yes')
ALLOW_IN_REPO_DATA = os.environ.get('ALLOW_IN_REPO_DATA', 'False').strip().lower() in ('1', 'true', 'yes')
STRICT_SQLITE_EXISTENCE_CHECK = os.environ.get('STRICT_SQLITE_EXISTENCE_CHECK', 'True').strip().lower() in ('1', 'true', 'yes')

# Master Database Configuration (stores Platform Admins, Companies, Tenant DB Configs, Domains, Subscriptions)
DB_ENGINE = os.environ.get('DB_ENGINE', 'sqlite').strip().lower()

if DB_ENGINE == 'postgresql':
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('DB_NAME', 'saas_master_db'),
            'USER': os.environ.get('DB_USER', 'postgres'),
            'PASSWORD': os.environ.get('DB_PASSWORD', ''),
            'HOST': os.environ.get('DB_HOST', '127.0.0.1'),
            'PORT': os.environ.get('DB_PORT', '5432'),
            'CONN_MAX_AGE': int(os.environ.get('DB_CONN_MAX_AGE', '60')),
        }
    }
else:
    MASTER_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': MASTER_DB_PATH,
        }
    }

DATABASE_ROUTERS = ['config.database_routers.TenantDatabaseRouter']

TENANT_DB_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR.mkdir(parents=True, exist_ok=True)
TENANT_DB_ENGINE = os.environ.get('TENANT_DB_ENGINE', '').strip().lower()

AUTH_USER_MODEL = 'accounts.CustomUser'

AUTHENTICATION_BACKENDS = [
    'accounts.backends.EmailOrUsernameBackend',
    'django.contrib.auth.backends.ModelBackend',
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-in'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}

# Private Media Storage (Tenant-isolated folders inside <MEDIA_ROOT>/tenants/<slug>/)
MEDIA_ROOT = _resolve_storage_path(
    'MEDIA_ROOT',
    (APP_DATA_DIR / 'media') if APP_DATA_DIR else (BASE_DIR / 'media' / 'private'),
)
MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
MEDIA_URL = '/protected-media/'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LOGIN_URL = 'accounts:login'
LOGIN_REDIRECT_URL = 'dashboard'
LOGOUT_REDIRECT_URL = 'accounts:login'

# Session & Cookie Security
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_AGE = int(os.environ.get('SESSION_TIMEOUT_SECONDS', '28800'))
SESSION_SAVE_EVERY_REQUEST = True
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'

# Cache Configuration (tenant-aware keys enforced in tenant_core.branding / context)
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'haji-saas-cache',
    }
}

# Login Rate Limiting
LOGIN_MAX_ATTEMPTS = int(os.environ.get('LOGIN_MAX_ATTEMPTS', '5'))
LOGIN_LOCKOUT_MINUTES = int(os.environ.get('LOGIN_LOCKOUT_MINUTES', '15'))

# Upload Limits (Default 5 MB, can be overridden per tenant within safe cap)
MAX_UPLOAD_FILE_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

# Central OCR & Background Processing Configuration (never exposed to tenant UI)
OCR_PROVIDER = os.environ.get('OCR_PROVIDER', 'rapidocr').strip()
OCR_TESSERACT_CMD = os.environ.get('OCR_TESSERACT_CMD', '').strip()
OCR_AI_ENDPOINT = os.environ.get('OCR_AI_ENDPOINT', '').strip()
OCR_AI_API_KEY = os.environ.get('OCR_AI_API_KEY', '').strip()
OCR_ASYNC_ENABLED = os.environ.get('OCR_ASYNC_ENABLED', 'True').strip().lower() in ('1', 'true', 'yes')
BULK_IMPORT_MAX_FILE_SIZE = int(os.environ.get('BULK_IMPORT_MAX_FILE_SIZE', str(10 * 1024 * 1024)))
BULK_IMPORT_BATCH_SIZE = int(os.environ.get('BULK_IMPORT_BATCH_SIZE', '50'))
BULK_IMPORT_ASYNC_THRESHOLD = int(os.environ.get('BULK_IMPORT_ASYNC_THRESHOLD', '25'))
BULK_IMPORT_SYNC = os.environ.get('BULK_IMPORT_SYNC', 'False').strip().lower() in ('1', 'true', 'yes')
CELERY_BROKER_URL = os.environ.get('CELERY_BROKER_URL', '').strip()
CELERY_RESULT_BACKEND = os.environ.get('CELERY_RESULT_BACKEND', '').strip()
MALWARE_SCAN_COMMAND = os.environ.get('MALWARE_SCAN_COMMAND', '').strip()

# Central SMS OTP Provider Settings (credentials live exclusively in env variables)
SMS_PROVIDER = os.environ.get('SMS_PROVIDER', 'unconfigured').strip()
SMS_API_KEY = os.environ.get('SMS_API_KEY', '').strip()
SMS_SENDER_ID = os.environ.get('SMS_SENDER_ID', '').strip()
SMS_TEMPLATE_ID = os.environ.get('SMS_TEMPLATE_ID', '').strip()
SMS_FAST2SMS_ROUTE = os.environ.get('SMS_FAST2SMS_ROUTE', 'otp').strip()
SMS_TWILIO_ACCOUNT_SID = os.environ.get('SMS_TWILIO_ACCOUNT_SID', '').strip()
SMS_TWILIO_AUTH_TOKEN = os.environ.get('SMS_TWILIO_AUTH_TOKEN', '').strip()
SMS_FROM_NUMBER = os.environ.get('SMS_FROM_NUMBER', '').strip()
SMS_CUSTOM_ENDPOINT = os.environ.get('SMS_CUSTOM_ENDPOINT', '').strip()
SMS_TIMEOUT_SECONDS = int(os.environ.get('SMS_TIMEOUT_SECONDS', '15') or 15)

# Email Settings
EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'localhost')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True').lower() in ('1', 'true', 'yes')
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'Platform Support <noreply@localhost>')

LOGS_DIR = _resolve_storage_path(
    'LOGS_DIR',
    (APP_DATA_DIR / 'logs') if APP_DATA_DIR else (BASE_DIR / 'logs'),
)
LOGS_DIR.mkdir(parents=True, exist_ok=True)

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} {name} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': str(LOGS_DIR / 'crm.log'),
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 5,
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console', 'file'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console', 'file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'crm': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

# REST Framework, JWT & Mobile CORS Configuration
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'api.authentication.TenantJWTAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'api.pagination.StandardResultsSetPagination',
    'PAGE_SIZE': 25,
    'EXCEPTION_HANDLER': 'api.exceptions.custom_exception_handler',
}

MOBILE_JWT_ACCESS_MINUTES = int(os.environ.get('MOBILE_JWT_ACCESS_MINUTES', '60'))
MOBILE_JWT_REFRESH_DAYS = int(os.environ.get('MOBILE_JWT_REFRESH_DAYS', '30'))
EXPO_PUSH_ACCESS_TOKEN = os.environ.get('EXPO_PUSH_ACCESS_TOKEN', '').strip()

_cors_origins = [
    o.strip()
    for o in os.environ.get('CORS_ALLOWED_ORIGINS', '').split(',')
    if o.strip()
]
if _cors_origins:
    CORS_ALLOWED_ORIGINS = _cors_origins
else:
    CORS_ALLOW_ALL_ORIGINS = os.environ.get('CORS_ALLOW_ALL_ORIGINS', 'True').strip().lower() in ('1', 'true', 'yes')
CORS_ALLOW_HEADERS = [
    'accept',
    'accept-encoding',
    'authorization',
    'content-type',
    'dnt',
    'idempotency-key',
    'origin',
    'user-agent',
    'x-csrftoken',
    'x-requested-with',
]
