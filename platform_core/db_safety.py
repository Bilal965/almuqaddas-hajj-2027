"""Startup & connection safety checks preventing silent creation of empty SQLite databases."""
import sqlite3
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

SQLITE_HEADER = b'SQLite format 3\x00'


class DatabaseIntegrityError(ImproperlyConfigured):
    """Raised when a configured SQLite database file is missing, empty, or corrupted."""


def is_memory_sqlite(db_name):
    """Return True if a SQLite database name refers to an in-memory database."""
    raw = str(db_name or '').strip()
    return raw == ':memory:' or raw.startswith('file::memory:') or 'mode=memory' in raw


def is_inside_repo(path_obj):
    """Return True when path_obj resolves inside settings.BASE_DIR."""
    if not path_obj:
        return False
    try:
        resolved_path = Path(path_obj).resolve()
        resolved_base = Path(settings.BASE_DIR).resolve()
        return resolved_path == resolved_base or resolved_base in resolved_path.parents
    except OSError:
        return False


def verify_sqlite_file(path_obj, *, label='SQLite database', require_tables=(), run_quick_check=False):
    """
    Validate an existing SQLite file read-only without ever creating an empty file on disk.
    Returns a dict with resolved path, size_bytes, and integrity details.
    """
    db_path = Path(path_obj)
    if not db_path.exists():
        raise DatabaseIntegrityError(
            f'{label} file is missing: "{db_path}". '
            'Refusing to start because SQLite would silently create a new empty database. '
            'Verify APP_DATA_DIR / MASTER_DB_PATH / TENANT_DB_DIR in .env or restore from backup '
            '(for fresh setup, run with ALLOW_DB_INIT=True).'
        )
    if not db_path.is_file():
        raise DatabaseIntegrityError(f'{label} path is not a regular file: "{db_path}".')

    size_bytes = db_path.stat().st_size
    if size_bytes < len(SQLITE_HEADER):
        raise DatabaseIntegrityError(
            f'{label} file is empty or truncated ({size_bytes} bytes): "{db_path}". '
            'Restore a verified backup before starting the application.'
        )

    with db_path.open('rb') as fh:
        header = fh.read(len(SQLITE_HEADER))
    if header != SQLITE_HEADER:
        raise DatabaseIntegrityError(f'{label} does not have a valid SQLite header: "{db_path}".')

    # Always open in read-only URI mode so verification can never create or alter the file.
    uri = f'file:{db_path.resolve().as_posix()}?mode=ro'
    conn = sqlite3.connect(uri, uri=True)
    try:
        if run_quick_check:
            qc = conn.execute('PRAGMA quick_check;').fetchone()
            if not qc or qc[0] != 'ok':
                raise DatabaseIntegrityError(f'{label} failed SQLite quick_check: {qc!r} ("{db_path}").')

        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        missing_tables = [tbl for tbl in require_tables if tbl not in tables]
        if missing_tables:
            raise DatabaseIntegrityError(
                f'{label} at "{db_path}" is missing required tables {missing_tables}. '
                'Run migrations or verify your .env database path.'
            )
    finally:
        conn.close()

    return {
        'path': str(db_path),
        'size_bytes': size_bytes,
        'table_count': len(tables),
    }


def verify_runtime_databases(*, check_tenants=True, run_quick_check=False, strict_external=False):
    """
    Verify Master DB and all active READY Tenant SQLite DBs exist and are intact.
    Returns structured summary for diagnostics and management commands.
    """
    report = {'master': None, 'tenants': [], 'warnings': []}
    master_cfg = settings.DATABASES.get('default', {})
    engine = master_cfg.get('ENGINE', '')
    master_name = master_cfg.get('NAME', '')

    if strict_external:
        for label, p in (
            ('MASTER_DB_PATH', getattr(settings, 'MASTER_DB_PATH', None)),
            ('TENANT_DB_DIR', getattr(settings, 'TENANT_DB_DIR', None)),
            ('MEDIA_ROOT', getattr(settings, 'MEDIA_ROOT', None)),
            ('LOGS_DIR', getattr(settings, 'LOGS_DIR', None)),
            ('BACKUP_DIR', getattr(settings, 'BACKUP_DIR', None)),
        ):
            if label == 'MASTER_DB_PATH' and engine != 'django.db.backends.sqlite3':
                continue
            if is_inside_repo(p):
                raise DatabaseIntegrityError(
                    f'{label} resolves inside the Git repository ("{p}"). '
                    'Set APP_DATA_DIR=/home/USERNAME/appdata/SR-CRM in .env to isolate runtime data.'
                )

    if engine == 'django.db.backends.sqlite3' and not is_memory_sqlite(master_name):
        report['master'] = verify_sqlite_file(
            master_name,
            label='Master database',
            require_tables=('platform_core_company', 'platform_core_tenantdatabaseconfig'),
            run_quick_check=run_quick_check,
        )
    else:
        report['master'] = {'engine': engine, 'name': str(master_name), 'status': 'ok'}

    if not check_tenants:
        return report

    from platform_core.models import Company

    companies = Company.objects.select_related('db_config').filter(status=Company.STATUS_ACTIVE)
    for company in companies:
        db_cfg = getattr(company, 'db_config', None)
        if not db_cfg or not db_cfg.is_active:
            continue
        if db_cfg.db_engine != db_cfg.ENGINE_SQLITE:
            report['tenants'].append({
                'slug': company.slug,
                'engine': db_cfg.db_engine,
                'db_name': db_cfg.db_name,
                'status': 'ok',
            })
            continue

        sqlite_path = Path(settings.TENANT_DB_DIR) / f'{db_cfg.db_name}.sqlite3'
        if company.provisioning_status == company.PROVISION_READY:
            info = verify_sqlite_file(
                sqlite_path,
                label=f'Tenant "{company.slug}" database',
                require_tables=('accounts_customuser', 'hajis_haji'),
                run_quick_check=run_quick_check,
            )
            info.update({'slug': company.slug, 'db_name': db_cfg.db_name, 'engine': db_cfg.db_engine})
            report['tenants'].append(info)
        else:
            report['warnings'].append(
                f'Tenant "{company.slug}" has provisioning_status={company.provisioning_status}; skipped table check.'
            )

    return report
