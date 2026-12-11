"""Dynamic multi-database connection registration, provisioning, and per-tenant backup/restore."""
import io
import os
import re
import sqlite3
import subprocess
from django.conf import settings
from django.core.management import call_command
from django.db import connections
from django.utils import timezone

from platform_core.crypto import decrypt_secret
from platform_core.db_safety import verify_sqlite_file
from platform_core.models import PlatformAuditLog, PlatformBackupRecord
from tenant_core.state import use_tenant

SAFE_DB_IDENT_RE = re.compile(r'^tenant_[a-z0-9_]{2,48}$')


def _validate_db_identifier(ident):
    if not ident or not SAFE_DB_IDENT_RE.match(ident):
        raise ValueError(f'Unsafe or invalid tenant database identifier: {ident!r}')
    return ident


def ensure_tenant_connection(company, allow_missing=False):
    """
    Register a tenant's isolated database connection dynamically in django.db.connections.databases.
    Never hardcodes tenant databases in settings.py and never accepts untrusted user parameters.
    Refuses to bind a READY SQLite tenant whose database file is missing or empty.
    """
    db_cfg = company.db_config
    if not db_cfg.is_active:
        raise RuntimeError(f'Database configuration for tenant "{company.slug}" is disabled.')

    alias = _validate_db_identifier(db_cfg.db_alias)
    db_name = _validate_db_identifier(db_cfg.db_name)

    expected_name = (
        db_name
        if db_cfg.db_engine == db_cfg.ENGINE_POSTGRESQL
        else str(settings.TENANT_DB_DIR / f'{db_name}.sqlite3')
    )
    if (
        db_cfg.db_engine != db_cfg.ENGINE_POSTGRESQL
        and not allow_missing
        and company.provisioning_status == company.PROVISION_READY
        and getattr(settings, 'STRICT_SQLITE_EXISTENCE_CHECK', True)
        and not getattr(settings, 'ALLOW_DB_INIT', False)
    ):
        verify_sqlite_file(
            expected_name,
            label=f'Tenant "{company.slug}" database',
            run_quick_check=False,
        )

    if alias in connections.databases:
        if connections.databases[alias].get('NAME') == expected_name:
            return alias
        close_tenant_connection(alias)

    if db_cfg.db_engine == db_cfg.ENGINE_POSTGRESQL:
        raw_pw = decrypt_secret(db_cfg.encrypted_password)
        db_settings = {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': db_name,
            'USER': db_cfg.db_user or settings.DATABASES['default'].get('USER', 'postgres'),
            'PASSWORD': raw_pw or settings.DATABASES['default'].get('PASSWORD', ''),
            'HOST': db_cfg.db_host or settings.DATABASES['default'].get('HOST', '127.0.0.1'),
            'PORT': db_cfg.db_port or settings.DATABASES['default'].get('PORT', '5432'),
            'CONN_MAX_AGE': int(os.environ.get('DB_CONN_MAX_AGE', '60')),
            'CONN_HEALTH_CHECKS': True,
            'ATOMIC_REQUESTS': False,
            'AUTOCOMMIT': True,
            'OPTIONS': {},
            'TIME_ZONE': None,
            'TEST': {'MIRROR': None},
        }
    else:
        sqlite_path = str(settings.TENANT_DB_DIR / f'{db_name}.sqlite3')
        db_settings = {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': sqlite_path,
            'ATOMIC_REQUESTS': False,
            'AUTOCOMMIT': True,
            'CONN_MAX_AGE': 0,
            'CONN_HEALTH_CHECKS': False,
            'OPTIONS': {'timeout': 20},
            'TIME_ZONE': None,
            'TEST': {'MIRROR': None},
        }

    connections.databases[alias] = db_settings
    return alias


def close_tenant_connection(alias):
    if alias in connections.databases:
        try:
            connections[alias].close()
        except Exception:
            pass
    try:
        del connections[alias]
    except KeyError:
        pass
    connections.databases.pop(alias, None)
    # Also clear internal ConnectionHandler cache if present
    if hasattr(connections, '_connections') and hasattr(connections._connections, alias):
        delattr(connections._connections, alias)


def _get_pg_module_and_admin_conn():
    """Connect to PostgreSQL admin/master DB using psycopg2 or psycopg v3 without exposing secrets."""
    master = settings.DATABASES['default']
    user = os.environ.get('PG_ADMIN_USER', '').strip() or master.get('USER', 'postgres')
    password = os.environ.get('PG_ADMIN_PASSWORD', '') or master.get('PASSWORD', '')
    host = os.environ.get('PG_ADMIN_HOST', '').strip() or master.get('HOST', '127.0.0.1')
    port = os.environ.get('PG_ADMIN_PORT', '').strip() or master.get('PORT', '5432')
    dbname = os.environ.get('PG_ADMIN_DB', '').strip() or master.get('NAME', 'postgres')

    try:
        import psycopg2
        from psycopg2 import sql

        conn = psycopg2.connect(dbname=dbname, user=user, password=password, host=host, port=port)
        conn.autocommit = True
        return conn, sql, user, password
    except ImportError:
        import psycopg
        from psycopg import sql

        conn = psycopg.connect(dbname=dbname, user=user, password=password, host=host, port=port, autocommit=True)
        return conn, sql, user, password


def create_physical_tenant_database(db_cfg, raw_password=''):
    """Create the physical PostgreSQL database (or SQLite file) for a newly provisioned tenant."""
    db_name = _validate_db_identifier(db_cfg.db_name)

    if db_cfg.db_engine == db_cfg.ENGINE_POSTGRESQL:
        conn, sql, admin_user, admin_password = _get_pg_module_and_admin_conn()
        try:
            with conn.cursor() as cur:
                db_user = (db_cfg.db_user or '').strip()
                created_isolated_role = False
                if db_user and re.match(r'^[a-zA-Z_][a-zA-Z0-9_]{1,48}$', db_user):
                    try:
                        cur.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [db_user])
                        if not cur.fetchone():
                            cur.execute(
                                sql.SQL('CREATE ROLE {} WITH LOGIN PASSWORD %s').format(sql.Identifier(db_user)),
                                [raw_password or 'change-me'],
                            )
                        created_isolated_role = True
                    except Exception:
                        # Shared hosting (e.g. Webuzo) often disallows CREATEROLE while permitting CREATEDB
                        created_isolated_role = False

                try:
                    if created_isolated_role:
                        cur.execute(
                            sql.SQL('CREATE DATABASE {} OWNER {}').format(
                                sql.Identifier(db_name),
                                sql.Identifier(db_user),
                            )
                        )
                    else:
                        cur.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(db_name)))
                        if db_cfg.db_user != admin_user or admin_password != raw_password:
                            from platform_core.crypto import encrypt_secret

                            db_cfg.db_user = admin_user
                            db_cfg.encrypted_password = encrypt_secret(admin_password)
                            db_cfg.save(update_fields=['db_user', 'encrypted_password'])
                except Exception as db_exc:
                    raise RuntimeError(
                        f'PostgreSQL tenant database creation failed for "{db_name}": {db_exc}. '
                        'Grant CREATEDB privilege to the PostgreSQL user on Webuzo, configure PG_ADMIN_USER/PG_ADMIN_PASSWORD, '
                        'or set TENANT_DB_ENGINE=sqlite in .env.'
                    ) from db_exc
        finally:
            conn.close()
    else:
        sqlite_path = settings.TENANT_DB_DIR / f'{db_name}.sqlite3'
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(sqlite_path))
        conn.close()


def drop_physical_tenant_database(db_cfg):
    """Safely remove a tenant database only during failed provisioning rollback."""
    db_name = _validate_db_identifier(db_cfg.db_name)
    close_tenant_connection(db_cfg.db_alias)

    if db_cfg.db_engine == db_cfg.ENGINE_POSTGRESQL:
        conn, sql, _, _ = _get_pg_module_and_admin_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(db_name))
                )
        finally:
            conn.close()
    else:
        sqlite_path = settings.TENANT_DB_DIR / f'{db_name}.sqlite3'
        if sqlite_path.exists():
            sqlite_path.unlink()


def run_tenant_migrations(company):
    """Apply all tenant-level Django migrations to the company's dedicated database."""
    alias = ensure_tenant_connection(company, allow_missing=True)
    with use_tenant(company, alias):
        call_command('migrate', database=alias, interactive=False, verbosity=0)
    return alias


def backup_tenant_database(company, admin_user=None, backup_format='auto', notes=''):
    """Create a per-tenant backup snapshot and record it in the Master DB."""
    db_cfg = company.db_config
    alias = ensure_tenant_connection(company)
    stamp = timezone.localtime().strftime('%Y%m%d_%H%M%S')
    company_backup_dir = settings.BACKUP_DIR / company.slug
    company_backup_dir.mkdir(parents=True, exist_ok=True)

    chosen = backup_format
    if chosen == 'auto':
        chosen = 'SQLITE' if db_cfg.db_engine == db_cfg.ENGINE_SQLITE else 'JSON'

    if chosen == 'SQLITE' and db_cfg.db_engine == db_cfg.ENGINE_SQLITE:
        src_path = str(settings.TENANT_DB_DIR / f'{db_cfg.db_name}.sqlite3')
        dst_path = company_backup_dir / f'{company.slug}_{stamp}.sqlite3'
        src = sqlite3.connect(src_path)
        dst = sqlite3.connect(str(dst_path))
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        btype = 'SQLITE'
    elif chosen == 'PG_DUMP' and db_cfg.db_engine == db_cfg.ENGINE_POSTGRESQL:
        dst_path = company_backup_dir / f'{company.slug}_{stamp}.dump'
        env = os.environ.copy()
        env['PGPASSWORD'] = decrypt_secret(db_cfg.encrypted_password)
        cmd = [
            'pg_dump',
            '-h', db_cfg.db_host or '127.0.0.1',
            '-p', str(db_cfg.db_port or '5432'),
            '-U', db_cfg.db_user or 'postgres',
            '-F', 'c',
            '-f', str(dst_path),
            db_cfg.db_name,
        ]
        subprocess.run(cmd, env=env, check=True)
        btype = 'PG_DUMP'
    else:
        dst_path = company_backup_dir / f'{company.slug}_{stamp}.json'
        buf = io.StringIO()
        with use_tenant(company, alias):
            call_command(
                'dumpdata',
                'accounts',
                'packages',
                'hajis',
                'bookings',
                'payments',
                'documents',
                'audit',
                database=alias,
                indent=2,
                stdout=buf,
            )
        dst_path.write_text(buf.getvalue(), encoding='utf-8')
        btype = 'JSON'

    record = PlatformBackupRecord.objects.create(
        company=company,
        backup_type=btype,
        file_path=str(dst_path),
        file_size=dst_path.stat().st_size,
        status='SUCCESS',
        notes=notes or f'{btype} backup created',
        created_by=admin_user,
    )
    PlatformAuditLog.objects.create(
        admin=admin_user,
        admin_username=admin_user.username if admin_user else 'system',
        action='TENANT_BACKUP',
        target_type='Company',
        target_id=str(company.pk),
        target_repr=company.name,
        details=f'Backup {os.path.basename(record.file_path)} ({record.backup_type}, {record.file_size} bytes)',
    )
    return record


def restore_tenant_database(backup_record, admin_user=None):
    """Restore an isolated tenant database from a verified backup record."""
    company = backup_record.company
    db_cfg = company.db_config
    alias = ensure_tenant_connection(company, allow_missing=True)
    src_path = backup_record.file_path
    if not os.path.exists(src_path):
        raise FileNotFoundError('Backup file not found on disk.')

    if backup_record.backup_type == 'SQLITE' and db_cfg.db_engine == db_cfg.ENGINE_SQLITE:
        close_tenant_connection(alias)
        dst_path = str(settings.TENANT_DB_DIR / f'{db_cfg.db_name}.sqlite3')
        src = sqlite3.connect(src_path)
        dst = sqlite3.connect(dst_path)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        ensure_tenant_connection(company)
    elif backup_record.backup_type == 'PG_DUMP' and db_cfg.db_engine == db_cfg.ENGINE_POSTGRESQL:
        env = os.environ.copy()
        env['PGPASSWORD'] = decrypt_secret(db_cfg.encrypted_password)
        cmd = [
            'pg_restore',
            '-h', db_cfg.db_host or '127.0.0.1',
            '-p', str(db_cfg.db_port or '5432'),
            '-U', db_cfg.db_user or 'postgres',
            '-d', db_cfg.db_name,
            '--clean',
            '--if-exists',
            src_path,
        ]
        subprocess.run(cmd, env=env, check=True)
    else:
        with use_tenant(company, alias):
            call_command('flush', database=alias, interactive=False, verbosity=0)
            call_command('loaddata', src_path, database=alias, verbosity=0)

    PlatformAuditLog.objects.create(
        admin=admin_user,
        admin_username=admin_user.username if admin_user else 'system',
        action='TENANT_RESTORE',
        target_type='Company',
        target_id=str(company.pk),
        target_repr=company.name,
        details=f'Restored from {os.path.basename(src_path)} ({backup_record.backup_type})',
    )
