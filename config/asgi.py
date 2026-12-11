"""ASGI config for Al-Muqaddas Tours & Travels CRM."""
import os
import sys
from django.conf import settings
from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
application = get_asgi_application()

if (
    'test' not in sys.argv
    and getattr(settings, 'STRICT_SQLITE_EXISTENCE_CHECK', True)
    and not getattr(settings, 'ALLOW_DB_INIT', False)
):
    from platform_core.db_safety import verify_runtime_databases

    verify_runtime_databases(check_tenants=True, run_quick_check=False)
