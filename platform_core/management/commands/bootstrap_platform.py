"""Bootstrap Master DB, Subscription Plans, Platform Admin, and migrate Al-Muqaddas as Tenant #1."""
import os
import shutil
import sqlite3
from decimal import Decimal
from django.conf import settings
from django.core.files import File
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connections

from platform_core.database_management import ensure_tenant_connection
from platform_core.models import Company, GlobalPlatformSettings, PlatformAdmin, TenantDomain
from platform_core.tenant_provisioning import TenantProvisioningService
from subscriptions.models import CompanySubscription, SubscriptionPlan
from tenant_core.state import use_tenant


class Command(BaseCommand):
    help = 'Initialize Master DB, seed subscription plans, and provision Al-Muqaddas Tours & Travels as Tenant #1.'

    def add_arguments(self, parser):
        parser.add_argument('--platform-user', default='platformadmin')
        parser.add_argument('--platform-email', default='platform@almuqaddas-saas.local')
        parser.add_argument('--platform-password', default='')
        parser.add_argument('--company-admin-password', default='')

    def handle(self, *args, **options):
        self.stdout.write('1. Applying Master database migrations...')
        call_command('migrate', database='default', interactive=False, verbosity=1)

        cfg = GlobalPlatformSettings.get_solo()
        configured_domain = (getattr(settings, 'PLATFORM_DOMAIN', '') or 'localhost').strip().lower()
        if configured_domain != 'localhost' and cfg.platform_domain == 'localhost':
            cfg.platform_domain = configured_domain
            cfg.save(update_fields=['platform_domain', 'updated_at'])

        # 2. Seed Subscription Plans
        plans_spec = [
            ('Starter', 'starter', Decimal('2999.00'), Decimal('29990.00'), 10, 500, 2048, 14,
             'Ideal for emerging Hajj & Umrah travel agencies.'),
            ('Professional', 'professional', Decimal('5999.00'), Decimal('59990.00'), 30, 2500, 10240, 14,
             'Full operational suite with audit logs, reports, and custom domain.'),
            ('Enterprise', 'enterprise', Decimal('11999.00'), Decimal('119990.00'), 150, 25000, 51200, 30,
             'Dedicated high-capacity tenant database and priority backups.'),
        ]
        ent_plan = None
        for pname, pcode, mp, ap, mu, mh, sm, td, desc in plans_spec:
            plan, _ = SubscriptionPlan.objects.get_or_create(
                code=pcode,
                defaults={
                    'name': pname,
                    'monthly_price': mp,
                    'annual_price': ap,
                    'max_users': mu,
                    'max_hajis': mh,
                    'storage_limit_mb': sm,
                    'trial_days': td,
                    'description': desc,
                    'available_modules': ['hajis', 'packages', 'payments', 'reports', 'documents', 'audit'],
                },
            )
            if pcode == 'enterprise':
                ent_plan = plan

        # 3. Create Platform Admin if not present
        puser = options['platform_user']
        pemail = options['platform_email']
        ppw = options['platform_password'] or os.environ.get('PLATFORM_ADMIN_PASSWORD', '')
        if not PlatformAdmin.objects.filter(username=puser).exists():
            if not ppw:
                self.stdout.write(
                    self.style.WARNING(
                        f'Skipping PlatformAdmin creation (pass --platform-password or set PLATFORM_ADMIN_PASSWORD).'
                    )
                )
            else:
                pa = PlatformAdmin(username=puser, email=pemail, full_name='Platform Super Admin')
                pa.set_password(ppw)
                pa.save()
                self.stdout.write(self.style.SUCCESS(f'Created PlatformAdmin "{puser}".'))

        # 4. Provision Al-Muqaddas Tours & Travels as Tenant #1 if not yet registered
        if Company.objects.filter(slug='almuqaddas').exists():
            company = Company.objects.get(slug='almuqaddas')
            self.stdout.write(f'Tenant "{company.name}" already registered.')
        else:
            admin_pw = options['company_admin_password'] or ppw or 'AlMuqaddas@2026!'
            company = TenantProvisioningService.provision_company(
                name='Al-Muqaddas Tours & Travels',
                short_name='Al-Muqaddas',
                slug='almuqaddas',
                subdomain='almuqaddas',
                official_email='info@almuqaddastours.com',
                phone='+91 22 0000 0000',
                website='https://almuqaddastours.com',
                country='India',
                plan=ent_plan,
                subscription_status=CompanySubscription.STATUS_ACTIVE,
                primary_color='#0F3D7A',
                secondary_color='#1E293B',
                admin_username='admin',
                admin_full_name='Al-Muqaddas Admin',
                admin_email='admin@almuqaddastours.com',
                admin_password=admin_pw,
                extra_domains=['localhost', '127.0.0.1'],
            )
            self.stdout.write(self.style.SUCCESS(f'Provisioned "{company.name}" with DB "{company.db_config.db_name}".'))

        # Configure Al-Muqaddas logo & branding inside its isolated tenant DB
        alias = ensure_tenant_connection(company)
        logo_src = settings.BASE_DIR / 'static' / 'images' / 'logo.png'
        with use_tenant(company, alias):
            from accounts.models import CompanySettings
            from hajis.models import Haji

            # Migrate legacy records first if tenant DB has no Hajis yet
            legacy_db = settings.BASE_DIR / 'db.sqlite3'
            if legacy_db.exists() and company.db_config.db_engine == 'sqlite':
                if Haji.all_objects.count() == 0:
                    self._copy_legacy_sqlite_if_nonempty(legacy_db, company, alias)

            cs = CompanySettings.get_solo()
            cs.company_name = 'Al-Muqaddas Tours & Travels'
            cs.short_name = 'Al-Muqaddas'
            cs.tagline = 'Registered with Saudi & Indian Governments • Since 1991'
            cs.registered_company_name = 'Al-Muqaddas Tours & Travels'
            if not cs.office_address or cs.office_address == 'Head Office':
                cs.office_address = 'Head Office, Mumbai, Maharashtra, India'
            cs.city = cs.city or 'Mumbai'
            cs.state = cs.state or 'Maharashtra'
            cs.country = cs.country or 'India'
            cs.receipt_footer_note = 'This is a computer-generated payment acknowledgement from Al-Muqaddas Tours & Travels.'
            if logo_src.exists() and not cs.logo:
                with open(logo_src, 'rb') as fh:
                    cs.logo.save('almuqaddas_logo.png', File(fh), save=False)
            cs.save()

        self.stdout.write(self.style.SUCCESS('Platform bootstrap complete.'))

    def _copy_legacy_sqlite_if_nonempty(self, legacy_db_path, company, alias):
        conn = sqlite3.connect(str(legacy_db_path))
        try:
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='hajis_haji'")
            if not cur.fetchone():
                return
            cur.execute('SELECT COUNT(*) FROM hajis_haji')
            haji_count = cur.fetchone()[0]
            cur.execute('SELECT COUNT(*) FROM accounts_customuser')
            user_count = cur.fetchone()[0]
        finally:
            conn.close()

        if haji_count == 0 and user_count == 0:
            return

        # Back up legacy DB first and stage a copy for safe schema upgrade before export
        backup_copy = settings.BACKUP_DIR / 'legacy_pre_saas_db.sqlite3'
        shutil.copy2(legacy_db_path, backup_copy)
        staging_copy = settings.BACKUP_DIR / 'legacy_staging.sqlite3'
        shutil.copy2(legacy_db_path, staging_copy)

        # Register temporary legacy connection, migrate staging copy to latest schema, dumpdata, and loaddata into tenant DB
        connections.databases['legacy_source'] = {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': str(staging_copy),
            'ATOMIC_REQUESTS': False,
            'AUTOCOMMIT': True,
            'CONN_MAX_AGE': 0,
            'CONN_HEALTH_CHECKS': False,
            'OPTIONS': {},
            'TIME_ZONE': None,
            'TEST': {},
        }
        try:
            with use_tenant(company, 'legacy_source'):
                call_command('migrate', database='legacy_source', interactive=False, verbosity=0)
            dump_path = settings.BACKUP_DIR / 'legacy_export.json'
            with open(dump_path, 'w', encoding='utf-8') as out:
                call_command(
                    'dumpdata',
                    'accounts',
                    'packages',
                    'hajis',
                    'bookings',
                    'payments',
                    'documents',
                    'audit',
                    database='legacy_source',
                    indent=2,
                    stdout=out,
                )
            with use_tenant(company, alias):
                call_command('flush', database=alias, interactive=False, verbosity=0)
                call_command('loaddata', str(dump_path), database=alias, verbosity=0)
            self.stdout.write(self.style.SUCCESS(f'Migrated {haji_count} legacy Hajis & {user_count} users into "{alias}".'))
        finally:
            if 'legacy_source' in connections:
                connections['legacy_source'].close()
            connections.databases.pop('legacy_source', None)
            if staging_copy.exists():
                try:
                    staging_copy.unlink()
                except OSError:
                    pass
