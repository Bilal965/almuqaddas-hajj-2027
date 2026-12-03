"""Production settings enforcing HTTPS, secure cookies, and strict host validation."""
import os
from .base import *  # noqa: F401,F403

DEBUG = False
USE_X_FORWARDED_HOST = os.environ.get('USE_X_FORWARDED_HOST', 'True').strip().lower() in ('1', 'true', 'yes')
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = os.environ.get('SECURE_SSL_REDIRECT', 'True').lower() in ('1', 'true', 'yes')
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
