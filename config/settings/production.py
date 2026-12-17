"""Production settings tuned for reverse proxies (Webuzo Nginx/Apache, Gunicorn, Cloudflare)."""
import os
from .base import *  # noqa: F401,F403

DEBUG = False

USE_X_FORWARDED_HOST = os.environ.get('USE_X_FORWARDED_HOST', 'True').strip().lower() in ('1', 'true', 'yes')
USE_X_FORWARDED_PORT = os.environ.get('USE_X_FORWARDED_PORT', 'True').strip().lower() in ('1', 'true', 'yes')

# Keep cookies Secure by default in production (HTTPS); allow explicit opt-out via env for HTTP-only staging.
SESSION_COOKIE_SECURE = os.environ.get('SESSION_COOKIE_SECURE', 'True').strip().lower() in ('1', 'true', 'yes')
CSRF_COOKIE_SECURE = os.environ.get('CSRF_COOKIE_SECURE', 'True').strip().lower() in ('1', 'true', 'yes')

# Reverse proxies (Webuzo/Nginx/Cloudflare) usually terminate SSL and redirect HTTP -> HTTPS themselves.
# Defaulting SECURE_SSL_REDIRECT to False prevents ERR_TOO_MANY_REDIRECTS when proxies omit X-Forwarded-Proto.
SECURE_SSL_REDIRECT = os.environ.get('SECURE_SSL_REDIRECT', 'False').strip().lower() in ('1', 'true', 'yes')

SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS', '0') or 0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = (
    os.environ.get('SECURE_HSTS_INCLUDE_SUBDOMAINS', 'False').strip().lower() in ('1', 'true', 'yes')
)
SECURE_HSTS_PRELOAD = os.environ.get('SECURE_HSTS_PRELOAD', 'False').strip().lower() in ('1', 'true', 'yes')

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin' if SESSION_COOKIE_SECURE else None

if not os.environ.get('CORS_ALLOWED_ORIGINS', '').strip():
    CORS_ALLOW_ALL_ORIGINS = (
        os.environ.get('CORS_ALLOW_ALL_ORIGINS', 'False').strip().lower() in ('1', 'true', 'yes')
    )
