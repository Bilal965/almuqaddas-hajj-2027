"""Django system checks for persistent runtime storage separation and SQLite safety."""
import sys
from django.conf import settings
from django.core.checks import Error, Tags, Warning, register

from platform_core.db_safety import (
    DatabaseIntegrityError,
    is_inside_repo,
    verify_runtime_databases,
)


@register(Tags.database, deploy=True)
def check_persistent_storage_separation(app_configs, **kwargs):
    """Warn during deploy checks when production databases/media/logs reside inside the Git repo."""
    if settings.DEBUG or getattr(settings, 'ALLOW_IN_REPO_DATA', False):
        return []

    messages = []
    engine = settings.DATABASES.get('default', {}).get('ENGINE', '')
    checks_to_run = [
        ('TENANT_DB_DIR', getattr(settings, 'TENANT_DB_DIR', None), 'platform_core.W001'),
        ('MEDIA_ROOT', getattr(settings, 'MEDIA_ROOT', None), 'platform_core.W002'),
        ('LOGS_DIR', getattr(settings, 'LOGS_DIR', None), 'platform_core.W003'),
        ('BACKUP_DIR', getattr(settings, 'BACKUP_DIR', None), 'platform_core.W004'),
    ]
    if engine == 'django.db.backends.sqlite3':
        checks_to_run.insert(0, ('MASTER_DB_PATH', getattr(settings, 'MASTER_DB_PATH', None), 'platform_core.W000'))

    for label, path_val, code in checks_to_run:
        if is_inside_repo(path_val):
            messages.append(
                Warning(
                    f'{label} resolves inside BASE_DIR ("{path_val}").',
                    hint='Set APP_DATA_DIR=/home/USERNAME/appdata/SR-CRM in .env so runtime data stays outside Git.',
                    id=code,
                )
            )
    return messages


@register(Tags.database)
def check_sqlite_databases_on_server_start(app_configs, **kwargs):
    """Fail fast on `runserver` if configured SQLite databases are missing or empty."""
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd != 'runserver':
        return []
    if not getattr(settings, 'STRICT_SQLITE_EXISTENCE_CHECK', True) or getattr(settings, 'ALLOW_DB_INIT', False):
        return []
    try:
        verify_runtime_databases(check_tenants=True, run_quick_check=False)
    except DatabaseIntegrityError as exc:
        return [
            Error(
                str(exc),
                hint='Verify APP_DATA_DIR / MASTER_DB_PATH / TENANT_DB_DIR in .env before starting the server.',
                id='platform_core.E001',
            )
        ]
    return []
