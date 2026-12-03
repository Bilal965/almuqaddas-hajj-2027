"""Automated, atomic-safe multi-database tenant provisioning service with rollback."""
import re
import secrets
from datetime import timedelta
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

from platform_core.crypto import encrypt_secret
from platform_core.database_management import (
    create_physical_tenant_database,
    drop_physical_tenant_database,
    run_tenant_migrations,
)
from platform_core.domain_management import add_company_domain
from platform_core.models import (
    Company,
    GlobalPlatformSettings,
    PlatformAuditLog,
    ProvisioningLog,
    TenantDatabaseConfig,
    TenantDomain,
)
from subscriptions.models import CompanySubscription, SubscriptionPlan
from tenant_core.state import use_tenant


class TenantProvisioningService:
    """Orchestrates end-to-end creation of a brand-new isolated travel agency portal."""

    @staticmethod
    def _log_step(company, step, message, status=ProvisioningLog.STATUS_INFO):
        ProvisioningLog.objects.create(
            company=company,
            step=step,
            status=status,
            message=message,
        )

    @classmethod
    def provision_company(
        cls,
        *,
        name,
        slug,
        subdomain,
        official_email,
        admin_username,
        admin_password,
        admin_email=None,
        admin_full_name='',
        short_name='',
        website='',
        phone='',
        country='India',
        plan=None,
        subscription_status=CompanySubscription.STATUS_TRIAL,
        primary_color='#0F3D7A',
        secondary_color='#1E293B',
        logo_file=None,
        created_by=None,
        extra_domains=None,
    ):
        clean_slug = re.sub(r'[^a-z0-9_]', '_', (slug or '').strip().lower()).strip('_')
        clean_sub = re.sub(r'[^a-z0-9-]', '-', (subdomain or clean_slug).strip().lower()).strip('-')

        if len(clean_slug) < 2:
            raise ValidationError('Company identifier slug must be at least 2 alphanumeric characters.')

        # Clean up any previously failed partial attempt with the same slug/subdomain so retries succeed cleanly
        Company.objects.filter(
            slug=clean_slug, provisioning_status=Company.PROVISION_FAILED
        ).delete()
        Company.objects.filter(
            subdomain=clean_sub, provisioning_status=Company.PROVISION_FAILED
        ).delete()

        if Company.objects.filter(slug=clean_slug).exists():
            raise ValidationError(f'A company with slug "{clean_slug}" already exists.')
        if Company.objects.filter(subdomain=clean_sub).exists():
            raise ValidationError(f'Subdomain "{clean_sub}" is already taken.')

        platform_cfg = GlobalPlatformSettings.get_solo()
        primary_domain = f'{clean_sub}.{platform_cfg.platform_domain.strip().lower()}'
        if TenantDomain.objects.filter(domain__iexact=primary_domain).exists():
            raise ValidationError(f'Domain "{primary_domain}" is already mapped to an existing company.')

        db_identifier = f'tenant_{clean_slug}'
        if TenantDatabaseConfig.objects.filter(db_name=db_identifier).exists():
            raise ValidationError(f'Database identifier "{db_identifier}" is already allocated.')

        if plan is None:
            plan = SubscriptionPlan.objects.filter(is_active=True).order_by('monthly_price').first()
            if plan is None:
                plan = SubscriptionPlan.objects.create(
                    name='Starter Plan',
                    code='starter',
                    max_users=15,
                    max_hajis=1000,
                    storage_limit_mb=4096,
                    available_modules=['hajis', 'agents', 'packages', 'payments', 'reports', 'documents', 'audit'],
                )

        # 1. Register Company in Master DB
        company = Company.objects.create(
            name=name.strip(),
            short_name=(short_name or name).strip()[:60],
            slug=clean_slug,
            subdomain=clean_sub,
            website=website.strip(),
            official_email=official_email.strip(),
            phone=phone.strip(),
            country=country.strip() or 'India',
            status=Company.STATUS_PENDING,
            provisioning_status=Company.PROVISION_RUNNING,
            created_by=created_by,
        )
        cls._log_step(company, 'REGISTER_COMPANY', f'Registered company "{company.name}" in master catalog.')

        configured_tenant_engine = getattr(settings, 'TENANT_DB_ENGINE', '').strip().lower()
        if configured_tenant_engine in ('sqlite', 'sqlite3'):
            db_engine = TenantDatabaseConfig.ENGINE_SQLITE
        elif configured_tenant_engine in ('postgresql', 'postgres'):
            db_engine = TenantDatabaseConfig.ENGINE_POSTGRESQL
        else:
            db_engine = (
                TenantDatabaseConfig.ENGINE_POSTGRESQL
                if settings.DATABASES['default']['ENGINE'].endswith('postgresql')
                else TenantDatabaseConfig.ENGINE_SQLITE
            )
        master_db = settings.DATABASES['default']
        db_user = f'usr_{clean_slug}'[:32] if db_engine == TenantDatabaseConfig.ENGINE_POSTGRESQL else ''
        raw_db_password = secrets.token_urlsafe(18) if db_engine == TenantDatabaseConfig.ENGINE_POSTGRESQL else ''

        db_cfg = None
        physical_db_created = False
        try:
            # 2. Store TenantDatabaseConfig with encrypted credential
            db_cfg = TenantDatabaseConfig.objects.create(
                company=company,
                db_alias=db_identifier,
                db_engine=db_engine,
                db_name=db_identifier,
                db_host=master_db.get('HOST', '127.0.0.1'),
                db_port=str(master_db.get('PORT', '5432')),
                db_user=db_user,
                encrypted_password=encrypt_secret(raw_db_password),
                is_active=True,
            )
            cls._log_step(company, 'DB_CONFIG', f'Allocated isolated database "{db_identifier}" ({db_engine}).')

            # 3. Create physical PostgreSQL/SQLite database
            create_physical_tenant_database(db_cfg, raw_password=raw_db_password)
            physical_db_created = True
            cls._log_step(company, 'CREATE_DATABASE', f'Physical database "{db_identifier}" created.')

            # 4. Run tenant migrations
            alias = run_tenant_migrations(company)
            cls._log_step(company, 'RUN_MIGRATIONS', f'Applied all tenant migrations on "{alias}".')

            # 5. Seed initial CompanySettings & Company Admin user inside the isolated tenant DB
            with use_tenant(company, alias):
                from accounts.models import CompanySettings, CustomUser

                settings_obj = CompanySettings.get_solo()
                settings_obj.company_name = company.name
                settings_obj.short_name = company.short_name
                settings_obj.tagline = f'{company.name} — Pilgrimage Management Portal'
                settings_obj.primary_color = primary_color or '#0F3D7A'
                settings_obj.secondary_color = secondary_color or '#1E293B'
                settings_obj.website = company.website
                settings_obj.official_email = company.official_email
                settings_obj.contact_email = company.official_email
                settings_obj.contact_phone = company.phone
                settings_obj.country = company.country
                settings_obj.default_country = company.country
                settings_obj.receipt_footer_note = f'Computer-generated acknowledgement issued by {company.name}.'
                if logo_file:
                    settings_obj.logo = logo_file
                settings_obj.save()

                if not CustomUser.objects.filter(username=admin_username).exists():
                    name_parts = (admin_full_name or company.short_name).strip().split(' ', 1)
                    first_n = name_parts[0]
                    last_n = name_parts[1] if len(name_parts) > 1 else ''
                    CustomUser.objects.create_user(
                        username=admin_username.strip(),
                        email=(admin_email or official_email).strip(),
                        password=admin_password,
                        first_name=first_n,
                        last_name=last_n,
                        role=CustomUser.ROLE_COMPANY_ADMIN,
                        is_staff=True,
                    )

            cls._log_step(
                company,
                'CREATE_TENANT_ADMIN',
                f'Created initial Company Admin "{admin_username}" & white-label branding.',
            )

            # 6. Register verified portal domain(s)
            add_company_domain(
                company,
                primary_domain,
                domain_type=TenantDomain.TYPE_SUBDOMAIN,
                is_primary=True,
                verify=True,
            )
            for extra in (extra_domains or []):
                if extra:
                    add_company_domain(
                        company,
                        extra,
                        domain_type=TenantDomain.TYPE_CUSTOM,
                        is_primary=False,
                        verify=True,
                    )
            cls._log_step(company, 'CONFIGURE_DOMAIN', f'Mapped portal domain "{primary_domain}".')

            # 7. Create Subscription record
            today = timezone.localdate()
            trial_end = today + timedelta(days=plan.trial_days)
            CompanySubscription.objects.create(
                company=company,
                plan=plan,
                billing_cycle=(
                    CompanySubscription.CYCLE_TRIAL
                    if subscription_status == CompanySubscription.STATUS_TRIAL
                    else CompanySubscription.CYCLE_MONTHLY
                ),
                status=subscription_status,
                start_date=today,
                trial_end_date=trial_end if subscription_status == CompanySubscription.STATUS_TRIAL else None,
                end_date=today + timedelta(days=plan.duration_days),
            )

            # 8. Activate company
            company.provisioning_status = Company.PROVISION_READY
            company.status = Company.STATUS_ACTIVE
            company.save(update_fields=['provisioning_status', 'status', 'updated_at'])

            cls._log_step(
                company,
                'ACTIVATE_TENANT',
                f'Tenant "{company.slug}" activated cleanly.',
                status=ProvisioningLog.STATUS_SUCCESS,
            )

            PlatformAuditLog.objects.create(
                admin=created_by,
                admin_username=created_by.username if created_by else 'system',
                action='PROVISION_COMPANY',
                target_type='Company',
                target_id=str(company.pk),
                target_repr=company.name,
                details=f'Provisioned DB {db_identifier} and portal {primary_domain}',
            )
            return company

        except Exception as exc:
            cls._log_step(company, 'ROLLBACK', f'Provisioning failed: {exc}', status=ProvisioningLog.STATUS_ERROR)
            PlatformAuditLog.objects.create(
                admin=created_by,
                admin_username=created_by.username if created_by else 'system',
                action='PROVISION_FAILED',
                target_type='Company',
                target_id=str(company.pk),
                target_repr=company.name,
                details=str(exc)[:500],
            )
            if physical_db_created and db_cfg is not None:
                try:
                    drop_physical_tenant_database(db_cfg)
                except Exception:
                    pass
            company.domains.all().delete()
            if db_cfg is not None:
                db_cfg.delete()
            company.provisioning_status = Company.PROVISION_FAILED
            company.provisioning_error = str(exc)
            company.status = Company.STATUS_INACTIVE
            company.save(update_fields=['provisioning_status', 'provisioning_error', 'status', 'updated_at'])
            raise
