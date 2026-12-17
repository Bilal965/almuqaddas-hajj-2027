"""Database router separating Master/Platform tables from Company Tenant databases."""
from tenant_core.state import get_current_tenant_db

PLATFORM_APP_LABELS = {'platform_core', 'platform_admin', 'subscriptions', 'sessions'}
TENANT_APP_LABELS = {
    'admin',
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
}
SHARED_META_LABELS = {'auth', 'contenttypes'}


class TenantIsolationError(RuntimeError):
    """Raised when a tenant model is queried outside an active tenant database context."""


class TenantDatabaseRouter:
    """Routes platform models to 'default' and tenant models to the active tenant's database."""

    def _resolve_db_for_app(self, app_label, allow_fallback=False):
        if app_label in PLATFORM_APP_LABELS:
            return 'default'
        if app_label in TENANT_APP_LABELS:
            tenant_db = get_current_tenant_db()
            if tenant_db:
                return tenant_db
            if allow_fallback:
                return None
            raise TenantIsolationError(
                f'Attempted to access tenant app "{app_label}" without an active tenant database context.'
            )
        if app_label in SHARED_META_LABELS:
            tenant_db = get_current_tenant_db()
            return tenant_db if tenant_db else 'default'
        return 'default'

    def db_for_read(self, model, **hints):
        return self._resolve_db_for_app(model._meta.app_label)

    def db_for_write(self, model, **hints):
        return self._resolve_db_for_app(model._meta.app_label)

    def allow_relation(self, obj1, obj2, **hints):
        db1 = obj1._state.db or self._resolve_db_for_app(obj1._meta.app_label, allow_fallback=True)
        db2 = obj2._state.db or self._resolve_db_for_app(obj2._meta.app_label, allow_fallback=True)
        if db1 and db2:
            return db1 == db2
        return None

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        if db == 'default':
            return app_label in PLATFORM_APP_LABELS or app_label in SHARED_META_LABELS
        # Any tenant database alias
        return app_label in TENANT_APP_LABELS or app_label in SHARED_META_LABELS
