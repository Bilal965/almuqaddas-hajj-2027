"""Reusable multi-tenant test mixin provisioning isolated temporary tenant databases."""
import shutil
import tempfile
from pathlib import Path
from django.db import connections
from django.db.backends.base.base import BaseDatabaseWrapper
from django.test import Client, TransactionTestCase, override_settings
from platform_core.database_management import close_tenant_connection
from platform_core.models import GlobalPlatformSettings
from platform_core.tenant_provisioning import TenantProvisioningService
from subscriptions.models import CompanySubscription, SubscriptionPlan
from tenant_core.state import clear_current_tenant, set_current_tenant


class _TenantRestoringClient(Client):
    """Test client that restores the test method's active tenant context after each HTTP request."""

    def __init__(self, test_case, *args, **kwargs):
        self._test_case = test_case
        super().__init__(*args, **kwargs)

    def request(self, **request):
        try:
            return super().request(**request)
        finally:
            if getattr(self._test_case, 'company', None) and getattr(self._test_case, 'tenant_alias', None):
                set_current_tenant(self._test_case.company, self._test_case.tenant_alias)


class MultiTenantTestCase(TransactionTestCase):
    """Base test case providing an isolated, freshly provisioned tenant DB per test run."""

    databases = '__all__'
    tenant_slug = 'testagency'
    tenant_host = 'testagency.localhost'

    @classmethod
    def ensure_connection_patch_method(cls):
        """Allow dynamically provisioned tenant_* database aliases during multi-tenant tests."""
        real_ensure = BaseDatabaseWrapper.ensure_connection

        def allow_dynamic_tenant_ensure(self, *args, **kwargs):
            return real_ensure(self, *args, **kwargs)

        allow_dynamic_tenant_ensure.wrapped = real_ensure
        return allow_dynamic_tenant_ensure

    def setUp(self):
        super().setUp()
        self.client = _TenantRestoringClient(self)
        self._tmp_dir = tempfile.mkdtemp()
        self._tmp_media = tempfile.mkdtemp()
        self._tmp_backup = tempfile.mkdtemp()

        self._settings_ctx = override_settings(
            ALLOWED_HOSTS=['*', '.localhost'],
            PLATFORM_DOMAIN='localhost',
            SESSION_COOKIE_SECURE=False,
            CSRF_COOKIE_SECURE=False,
            TENANT_DB_DIR=self._make_path(self._tmp_dir),
            MEDIA_ROOT=self._make_path(self._tmp_media),
            BACKUP_DIR=self._make_path(self._tmp_backup),
            STORAGES={
                'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
            },
        )
        self._settings_ctx.enable()

        GlobalPlatformSettings.objects.get_or_create(pk=1, defaults={'platform_domain': 'localhost'})
        self.plan = SubscriptionPlan.objects.create(
            name='Test Plan',
            code='test-plan',
            max_users=25,
            max_hajis=500,
            storage_limit_mb=512,
            available_modules=['hajis', 'packages', 'payments', 'reports', 'documents', 'audit'],
        )
        self.company = TenantProvisioningService.provision_company(
            name='Test Travels Agency',
            short_name='Test Travels',
            slug=self.tenant_slug,
            subdomain=self.tenant_slug,
            official_email='info@testtravels.local',
            admin_username='tenant_admin',
            admin_password='AdminPassword123!',
            plan=self.plan,
            subscription_status=CompanySubscription.STATUS_ACTIVE,
        )
        self.tenant_alias = self.company.db_config.db_alias
        set_current_tenant(self.company, self.tenant_alias)
        self.client.defaults['HTTP_HOST'] = self.tenant_host

    @staticmethod
    def _make_path(path_str):
        from pathlib import Path
        return Path(path_str)

    def tearDown(self):
        clear_current_tenant()
        for alias in list(connections.databases.keys()):
            if alias != 'default':
                close_tenant_connection(alias)
        self._settings_ctx.disable()
        shutil.rmtree(self._tmp_dir, ignore_errors=True)
        shutil.rmtree(self._tmp_media, ignore_errors=True)
        shutil.rmtree(self._tmp_backup, ignore_errors=True)
        super().tearDown()
