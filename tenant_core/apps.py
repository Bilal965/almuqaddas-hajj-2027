from django.apps import AppConfig


class TenantCoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'tenant_core'
    verbose_name = 'Tenant Runtime & Isolation'
