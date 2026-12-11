from django.apps import AppConfig


class PlatformCoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'platform_core'
    verbose_name = 'SaaS Platform Core'

    def ready(self):
        from . import checks  # noqa: F401
