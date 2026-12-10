"""Development settings for local multi-tenant testing."""
from .base import *  # noqa: F401,F403

DEBUG = True

SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0
SECURE_CROSS_ORIGIN_OPENER_POLICY = None

ALLOWED_HOSTS = list(dict.fromkeys(list(ALLOWED_HOSTS) + [
    '127.0.0.1', 'localhost', '.localhost',
    'crm.teamalmuqaddas.tech', '.crm.teamalmuqaddas.tech',
]))
for _dev_origin in (
    'http://localhost',
    'http://localhost:8000',
    'http://localhost:30002',
    'http://127.0.0.1',
    'http://127.0.0.1:8000',
    'http://127.0.0.1:30002',
    'http://*.localhost',
    'http://*.localhost:8000',
    'http://*.localhost:30002',
    'https://crm.teamalmuqaddas.tech',
    'https://*.crm.teamalmuqaddas.tech',
    'http://crm.teamalmuqaddas.tech',
    'http://crm.teamalmuqaddas.tech:8000',
    'http://crm.teamalmuqaddas.tech:30002',
    'http://*.crm.teamalmuqaddas.tech',
    'http://*.crm.teamalmuqaddas.tech:8000',
    'http://*.crm.teamalmuqaddas.tech:30002',
):
    if _dev_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_dev_origin)
