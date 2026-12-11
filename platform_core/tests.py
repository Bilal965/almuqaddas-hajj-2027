"""Multi-tenant SaaS platform tests: provisioning, DB isolation, domains, white-label branding, quotas, backup/restore."""
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.urls import reverse

from accounts.models import CompanySettings, CustomUser
from agents.models import Agent
from django.test import override_settings
from hajis.models import Haji
from packages.models import Package
from platform_core.database_management import backup_tenant_database, ensure_tenant_connection, restore_tenant_database
from platform_core.domain_management import add_company_domain
from platform_core.models import Company, GlobalPlatformSettings, PlatformAdmin, TenantDomain
from platform_core.tenant_provisioning import TenantProvisioningService
from subscriptions.models import CompanySubscription, SubscriptionPlan
from tenant_core.state import use_tenant
from tenant_core.test_utils import MultiTenantTestCase


class PlatformMultiTenantIsolationTests(MultiTenantTestCase):
    def setUp(self):
        super().setUp()
        self.platform_admin = PlatformAdmin(
            username='platform_owner',
            email='owner@platform.local',
            full_name='Platform Owner',
        )
        self.platform_admin.set_password('PlatformPass123!')
        self.platform_admin.save()

    def test_platform_login_separate_and_provision_second_isolated_company(self):
        # Platform login works independently
        resp = self.client.post(
            reverse('platform_admin:login'),
            {'identifier': 'platform_owner', 'password': 'PlatformPass123!'},
        )
        self.assertRedirects(resp, reverse('platform_admin:dashboard'))

        # Provision second company via Platform Super Admin Panel
        prov_resp = self.client.post(
            reverse('platform_admin:company_create'),
            {
                'name': 'Madinah Caravan Tours',
                'short_name': 'Madinah Caravan',
                'slug': 'madinah_caravan',
                'subdomain': 'madinah',
                'official_email': 'contact@madinahcaravan.local',
                'country': 'India',
                'plan': self.plan.pk,
                'subscription_status': CompanySubscription.STATUS_ACTIVE,
                'primary_color': '#15803D',
                'secondary_color': '#0F172A',
                'admin_username': 'mc_admin',
                'admin_password': 'McPassword123!',
            },
        )
        comp2 = Company.objects.get(slug='madinah_caravan')
        self.assertRedirects(prov_resp, reverse('platform_admin:company_detail', kwargs={'pk': comp2.pk}))
        self.assertEqual(comp2.provisioning_status, Company.PROVISION_READY)
        self.assertEqual(comp2.db_config.db_name, 'tenant_madinah_caravan')
        self.assertNotEqual(comp2.db_config.db_name, self.company.db_config.db_name)

        # Create Haji in Tenant 1
        with use_tenant(self.company):
            h1 = Haji.objects.create(
                full_name='TenantOne',
                surname='Pilgrim',
                contact_number='9820011111',
                city='Mumbai',
                country='India',
            )
            h1_id = h1.pk

        # Tenant 2 has zero Hajis and cannot see or access Tenant 1's Haji via URL
        with use_tenant(comp2):
            self.assertEqual(Haji.objects.count(), 0)
            u2 = CustomUser.objects.get(username='mc_admin')
            self.assertEqual(u2.role, CustomUser.ROLE_COMPANY_ADMIN)

        # Log into Tenant 2 portal via its verified subdomain hostname
        self.client.defaults['HTTP_HOST'] = 'madinah.localhost'
        login_res = self.client.post(
            reverse('accounts:login'),
            {'identifier': 'mc_admin', 'password': 'McPassword123!'},
        )
        self.assertRedirects(login_res, reverse('dashboard'))
        # Attempting to open Tenant 1's Haji ID on Tenant 2 portal returns 404 (isolated DB!)
        self.assertEqual(self.client.get(reverse('hajis:detail', kwargs={'pk': h1_id})).status_code, 404)

        # White-label branding on Tenant 2 login/dashboard reflects Madinah Caravan, NOT Test Travels
        dash_res = self.client.get(reverse('dashboard'))
        self.assertContains(dash_res, 'Madinah Caravan')
        self.assertNotContains(dash_res, 'Test Travels Agency')

    def test_duplicate_domain_prevented_and_unknown_or_suspended_host_blocked(self):
        # Duplicate domain prevention
        with self.assertRaises(ValidationError):
            add_company_domain(self.company, f'{self.tenant_slug}.localhost')

        # Unknown domain returns 404
        self.client.defaults['HTTP_HOST'] = 'unknownagency.localhost'
        self.assertEqual(self.client.get('/').status_code, 404)

        # Suspended company returns 403
        self.company.status = Company.STATUS_SUSPENDED
        self.company.save()
        self.client.defaults['HTTP_HOST'] = self.tenant_host
        self.assertEqual(self.client.get('/').status_code, 403)

    def test_subscription_quota_enforcement_for_users_and_hajis(self):
        tight_plan = SubscriptionPlan.objects.create(
            name='Micro Plan',
            code='micro',
            max_users=1,
            max_hajis=1,
            storage_limit_mb=50,
        )
        sub = self.company.subscription
        sub.plan = tight_plan
        sub.save()

        # Tenant already has 1 admin user ('tenant_admin'), creating 2nd user must be blocked
        with use_tenant(self.company):
            admin = CustomUser.objects.get(username='tenant_admin')
            pkg = Package.objects.create(
                name='Economy', category=Package.CATEGORY_ECONOMY, duration='30 Days', standard_rate=Decimal('400000.00')
            )
        self.client.force_login(admin)
        resp_user = self.client.post(
            reverse('accounts:user_create'),
            {
                'username': 'second_staff',
                'email': 'second@test.local',
                'role': CustomUser.ROLE_BOOKING_STAFF,
                'password': 'Password123!',
                'confirm_password': 'Password123!',
                'is_active': 'on',
            },
        )
        self.assertEqual(resp_user.status_code, 200)
        self.assertIn('User limit reached', resp_user.content.decode())

        # Create 1 Haji (allowed), 2nd Haji blocked by quota
        with use_tenant(self.company):
            ag = Agent.objects.create(name='Quota Agent', contact_number='+91 9820000999')
            Haji.objects.create(full_name='First', surname='Haji', contact_number='9820000001', city='Mumbai')
        resp_haji = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'Second',
                'surname': 'Haji',
                'contact_number': '9820000002',
                'passport_number': 'Q1234567',
                'pan_number': 'ABCDE9999Q',
                'aadhaar_number': '999988887777',
                'city': 'Mumbai',
                'country': 'India',
                'agent': ag.pk,
                'package': pkg.pk,
                'package_rate': '400000.00',
                'agreement_amount': '400000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': '2026-11-28',
            },
        )
        self.assertEqual(resp_haji.status_code, 200)
        self.assertIn('Haji registration limit reached', resp_haji.content.decode())

    def test_per_tenant_backup_and_restore(self):
        with use_tenant(self.company):
            Haji.objects.create(full_name='Backup', surname='Tester', contact_number='9812345678', city='Mumbai')
            self.assertEqual(Haji.objects.count(), 1)

        backup_rec = backup_tenant_database(self.company, admin_user=self.platform_admin, backup_format='SQLITE')

        # Delete data inside tenant DB, then restore from backup
        with use_tenant(self.company):
            Haji.all_objects.all().delete()
            self.assertEqual(Haji.objects.count(), 0)

        restore_tenant_database(backup_rec, admin_user=self.platform_admin)
        with use_tenant(self.company):
            self.assertEqual(Haji.objects.count(), 1)
            self.assertEqual(Haji.objects.first().full_name, 'Backup')

    def test_production_domain_provisioning_and_full_tenant_haji_workflow(self):
        # Configure platform_domain like production (crm.teamalmuqaddas.tech) & dynamic ALLOWED_HOSTS
        cfg = GlobalPlatformSettings.get_solo()
        cfg.platform_domain = 'crm.teamalmuqaddas.tech'
        cfg.save()

        with override_settings(
            ALLOWED_HOSTS=['localhost', '127.0.0.1', '.localhost', 'crm.teamalmuqaddas.tech', '.crm.teamalmuqaddas.tech']
        ):
            # 1. Super Admin login
            self.client.defaults['HTTP_HOST'] = 'crm.teamalmuqaddas.tech'
            login_resp = self.client.post(
                reverse('platform_admin:login'),
                {'identifier': 'platform_owner', 'password': 'PlatformPass123!'},
            )
            self.assertRedirects(login_resp, reverse('platform_admin:dashboard'))

            # 2. Provision new company -> subdomain should generate safar.crm.teamalmuqaddas.tech
            prov_resp = self.client.post(
                reverse('platform_admin:company_create'),
                {
                    'name': 'Safar-e-Baitullah Tours',
                    'short_name': 'Safar Tours',
                    'slug': 'safar_tours',
                    'subdomain': 'safar',
                    'official_email': 'ops@safar.local',
                    'country': 'India',
                    'plan': self.plan.pk,
                    'subscription_status': CompanySubscription.STATUS_ACTIVE,
                    'primary_color': '#0F3D7A',
                    'secondary_color': '#1E293B',
                    'admin_username': 'safar_admin',
                    'admin_password': 'SafarPassword123!',
                },
            )
            comp = Company.objects.get(slug='safar_tours')
            self.assertRedirects(prov_resp, reverse('platform_admin:company_detail', kwargs={'pk': comp.pk}))

            # 3-6. Verify Master DB registration, physical DB, migrations, domain, & tenant admin
            self.assertEqual(comp.status, Company.STATUS_ACTIVE)
            self.assertEqual(comp.provisioning_status, Company.PROVISION_READY)
            self.assertTrue(
                TenantDomain.objects.filter(
                    company=comp, domain='safar.crm.teamalmuqaddas.tech', is_active=True, is_verified=True
                ).exists()
            )
            with use_tenant(comp):
                self.assertTrue(CustomUser.objects.filter(username='safar_admin', role=CustomUser.ROLE_COMPANY_ADMIN).exists())
                ag = Agent.objects.create(name='Safar Lead Agent', contact_number='+91 9820011223')
                pkg = Package.objects.create(
                    name='Safar Economy',
                    category=Package.CATEGORY_ECONOMY,
                    duration='15 Days',
                    standard_rate=Decimal('250000.00'),
                )

            # 7. Unknown subdomain under .crm.teamalmuqaddas.tech shows clean 404 (not crash)
            self.client.defaults['HTTP_HOST'] = 'missing.crm.teamalmuqaddas.tech'
            missing_res = self.client.get('/')
            self.assertEqual(missing_res.status_code, 404)

            # 8. Open generated subdomain & login as tenant admin
            self.client.defaults['HTTP_HOST'] = 'safar.crm.teamalmuqaddas.tech'
            t_login = self.client.post(
                reverse('accounts:login'),
                {'identifier': 'safar_admin', 'password': 'SafarPassword123!'},
            )
            self.assertRedirects(t_login, reverse('dashboard'))

            # 9. Create a test Haji record on the new subdomain
            haji_res = self.client.post(
                reverse('hajis:create'),
                {
                    'full_name': 'Tariq',
                    'surname': 'Aziz',
                    'contact_number': '+91 9820033445',
                    'city': 'Mumbai',
                    'country': 'India',
                    'passport_number': 'Z7778889',
                    'pan_number': 'TARIQ1234A',
                    'aadhaar_number': '777788889999',
                    'agent': ag.pk,
                    'package': pkg.pk,
                    'package_rate': '250000.00',
                    'agreement_amount': '245000.00',
                    'room_sharing': '4 Sharing (Quad)',
                    'booking_date': '2026-11-30',
                },
            )
            # 10. Confirm stored ONLY in safar_tours tenant DB, NOT in self.company DB
            with use_tenant(comp):
                created = Haji.objects.get(surname='Aziz')
                self.assertEqual(created.assigned_agent.pk, ag.pk)
                created_pk = created.pk
            self.assertRedirects(haji_res, reverse('hajis:detail', kwargs={'pk': created_pk}))
            with use_tenant(self.company):
                self.assertFalse(Haji.objects.filter(surname='Aziz').exists())

    def test_production_proxy_headers_and_no_redirect_loop(self):
        """Verify HTTPS proxy headers (X-Forwarded-Proto, X-Forwarded-Ssl, CF-Visitor) avoid redirect loops and pass CSRF login."""
        import importlib
        import config.settings.production as prod_cfg

        importlib.reload(prod_cfg)
        self.assertFalse(prod_cfg.DEBUG)
        # Production defaults SECURE_SSL_REDIRECT=False so reverse proxies don't trigger ERR_TOO_MANY_REDIRECTS
        self.assertFalse(prod_cfg.SECURE_SSL_REDIRECT)
        self.assertEqual(prod_cfg.SECURE_PROXY_SSL_HEADER, ('HTTP_X_FORWARDED_PROTO', 'https'))

        add_company_domain(
            self.company,
            'deluxe.crm.teamalmuqaddas.tech',
            domain_type=TenantDomain.TYPE_SUBDOMAIN,
            is_primary=False,
            verify=True,
        )
        with use_tenant(self.company):
            CustomUser.objects.create_user(
                username='deluxe_staff',
                email='deluxe@test.local',
                password='StrongPassword123!',
                role=CustomUser.ROLE_BOOKING_STAFF,
            )

        with override_settings(
            ALLOWED_HOSTS=['deluxe.crm.teamalmuqaddas.tech', '.crm.teamalmuqaddas.tech', 'localhost', '127.0.0.1'],
            CSRF_TRUSTED_ORIGINS=['https://deluxe.crm.teamalmuqaddas.tech', 'https://*.crm.teamalmuqaddas.tech'],
            SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'),
            SECURE_SSL_REDIRECT=True,
            SESSION_COOKIE_SECURE=True,
            CSRF_COOKIE_SECURE=True,
        ):
            # Simulate Cloudflare CF-Visitor HTTPS header without HTTP_X_FORWARDED_PROTO: must NOT redirect-loop
            res_cf = self.client.get(
                reverse('accounts:login'),
                HTTP_HOST='deluxe.crm.teamalmuqaddas.tech',
                HTTP_CF_VISITOR='{"scheme":"https"}',
            )
            self.assertEqual(res_cf.status_code, 200)

            # Simulate Apache HTTP_X_FORWARDED_SSL='on': must NOT redirect-loop
            res_ssl = self.client.get(
                reverse('accounts:login'),
                HTTP_HOST='deluxe.crm.teamalmuqaddas.tech',
                HTTP_X_FORWARDED_SSL='on',
            )
            self.assertEqual(res_ssl.status_code, 200)

            # Enforce real CSRF check and sign in over HTTPS proxy header -> 302 to dashboard (never 403)
            from django.test import Client as DjangoClient
            csrf_client = DjangoClient(enforce_csrf_checks=True)
            login_page = csrf_client.get(
                reverse('accounts:login'),
                HTTP_HOST='deluxe.crm.teamalmuqaddas.tech',
                HTTP_X_FORWARDED_PROTO='https',
            )
            self.assertEqual(login_page.status_code, 200)
            csrf_token = csrf_client.cookies['csrftoken'].value
            post_res = csrf_client.post(
                reverse('accounts:login'),
                {
                    'identifier': 'deluxe_staff',
                    'password': 'StrongPassword123!',
                    'csrfmiddlewaretoken': csrf_token,
                },
                HTTP_HOST='deluxe.crm.teamalmuqaddas.tech',
                HTTP_X_FORWARDED_PROTO='https',
                HTTP_REFERER='https://deluxe.crm.teamalmuqaddas.tech/accounts/login/',
            )
            self.assertEqual(post_res.status_code, 302)
            self.assertEqual(post_res['Location'], '/')

    def test_sqlite_safety_guards_prevent_silent_empty_db_creation_and_verify_external_paths(self):
        import io
        import tempfile
        from pathlib import Path
        from django.core.management import call_command
        from platform_core.checks import check_persistent_storage_separation
        from platform_core.database_management import close_tenant_connection, ensure_tenant_connection
        from platform_core.db_safety import DatabaseIntegrityError, verify_runtime_databases, verify_sqlite_file

        # 1. Missing SQLite file must raise DatabaseIntegrityError and NEVER create a 0-byte file
        missing_path = Path(self._tmp_dir) / 'missing_tenant.sqlite3'
        self.assertFalse(missing_path.exists())
        with self.assertRaises(DatabaseIntegrityError):
            verify_sqlite_file(missing_path, label='Missing Tenant DB', run_quick_check=True)
        self.assertFalse(missing_path.exists())

        # 2. Empty 0-byte file must be rejected
        empty_path = Path(self._tmp_dir) / 'empty.sqlite3'
        empty_path.write_bytes(b'')
        with self.assertRaises(DatabaseIntegrityError):
            verify_sqlite_file(empty_path, label='Empty DB')

        # 3. ensure_tenant_connection refuses to open/create a missing READY tenant DB
        db_cfg = self.company.db_config
        alias = db_cfg.db_alias
        actual_file = Path(self._tmp_dir) / f'{db_cfg.db_name}.sqlite3'
        moved_file = Path(self._tmp_dir) / f'{db_cfg.db_name}.sqlite3.bak'
        close_tenant_connection(alias)
        actual_file.rename(moved_file)
        try:
            with self.assertRaises(DatabaseIntegrityError):
                ensure_tenant_connection(self.company)
            self.assertFalse(actual_file.exists())
        finally:
            moved_file.rename(actual_file)
            ensure_tenant_connection(self.company)

        # 4. verify_runtime_databases & verify_databases management command succeed on healthy DBs
        report = verify_runtime_databases(check_tenants=True, run_quick_check=True)
        self.assertEqual(len(report['tenants']), 1)
        out = io.StringIO()
        call_command('verify_databases', '--quick-check', stdout=out)
        self.assertIn('Tenant [testagency] OK', out.getvalue())

        # 5. migrate_tenants command backs up and migrates cleanly
        mig_out = io.StringIO()
        call_command('migrate_tenants', stdout=mig_out)
        self.assertIn('Backed up [testagency]', mig_out.getvalue())
        self.assertIn('Migrated tenant [testagency]', mig_out.getvalue())

        # 6. Deploy check warns if production paths sit inside BASE_DIR, and clears when external
        from django.conf import settings as dj_settings
        with override_settings(
            DEBUG=False,
            ALLOW_IN_REPO_DATA=False,
            MASTER_DB_PATH=dj_settings.BASE_DIR / 'master_db.sqlite3',
            TENANT_DB_DIR=dj_settings.BASE_DIR / 'tenant_dbs',
            MEDIA_ROOT=dj_settings.BASE_DIR / 'media' / 'private',
            LOGS_DIR=dj_settings.BASE_DIR / 'logs',
            BACKUP_DIR=dj_settings.BASE_DIR / 'backups',
        ):
            warns = check_persistent_storage_separation(None)
            self.assertGreaterEqual(len(warns), 4)

        with tempfile.TemporaryDirectory() as ext_root:
            ext = Path(ext_root)
            with override_settings(
                DEBUG=False,
                ALLOW_IN_REPO_DATA=False,
                MASTER_DB_PATH=ext / 'databases' / 'master_db.sqlite3',
                TENANT_DB_DIR=ext / 'databases' / 'tenants',
                MEDIA_ROOT=ext / 'media',
                LOGS_DIR=ext / 'logs',
                BACKUP_DIR=ext / 'backups',
            ):
                self.assertEqual(check_persistent_storage_separation(None), [])
