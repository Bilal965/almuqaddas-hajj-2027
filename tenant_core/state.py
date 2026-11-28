"""Thread-local active tenant state, context managers, and tenant-isolated cache/storage helpers."""
from contextlib import contextmanager
from threading import local

_tenant_state = local()


def set_current_tenant(company, db_alias):
    _tenant_state.company = company
    _tenant_state.db_alias = db_alias
    _tenant_state.slug = company.slug if company else None


def get_current_tenant():
    return getattr(_tenant_state, 'company', None)


def get_current_tenant_db():
    return getattr(_tenant_state, 'db_alias', None)


def get_current_tenant_slug():
    return getattr(_tenant_state, 'slug', None)


def clear_current_tenant():
    _tenant_state.company = None
    _tenant_state.db_alias = None
    _tenant_state.slug = None


def tenant_cache_key(suffix):
    slug = get_current_tenant_slug() or 'platform'
    return f'saas:{slug}:{suffix}'


def tenant_media_relpath(subpath):
    """Ensure all tenant uploads are stored inside tenant-isolated directories."""
    slug = get_current_tenant_slug() or 'shared'
    clean_sub = subpath.lstrip('/')
    return f'tenants/{slug}/{clean_sub}'


@contextmanager
def use_tenant(company, db_alias=None):
    """Temporarily activate a tenant DB context (used by provisioning, migrations, and management commands)."""
    prev_company = get_current_tenant()
    prev_db = get_current_tenant_db()
    alias = db_alias or company.db_config.db_alias
    set_current_tenant(company, alias)
    try:
        yield alias
    finally:
        if prev_company and prev_db:
            set_current_tenant(prev_company, prev_db)
        else:
            clear_current_tenant()
