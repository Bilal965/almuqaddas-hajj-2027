"""Verified tenant hostname resolution and duplicate-safe domain management."""
import re
import secrets
from django.core.exceptions import ValidationError
from django.utils import timezone
from platform_core.models import GlobalPlatformSettings, TenantDomain

DOMAIN_RE = re.compile(r'^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')


def normalize_hostname(raw_host):
    host = (raw_host or '').split(':')[0].strip().lower()
    if not host or not DOMAIN_RE.match(host):
        raise ValidationError('Invalid domain hostname format.')
    return host


def resolve_company_by_host(host):
    """
    Resolve Company strictly from verified & active TenantDomain records in Master DB.
    Falls back to verified subdomain matching `<subdomain>.<platform_domain>`.
    """
    from django.conf import settings

    clean_host = (host or '').split(':')[0].strip().lower()
    if not clean_host:
        return None

    domain_rec = (
        TenantDomain.objects.select_related(
            'company',
            'company__db_config',
            'company__subscription',
            'company__subscription__plan',
        )
        .filter(domain__iexact=clean_host, is_active=True, is_verified=True)
        .first()
    )
    if domain_rec:
        return domain_rec.company

    # Check platform subdomain fallback (e.g., agency2.crm.teamalmuqaddas.tech)
    # Only fall back if no explicit inactive/unverified TenantDomain blocks this exact hostname.
    if TenantDomain.objects.filter(domain__iexact=clean_host).exists():
        return None

    platform_domain = GlobalPlatformSettings.get_solo().platform_domain.strip().lower()
    base_domains = [platform_domain]
    cfg_domain = (getattr(settings, 'PLATFORM_DOMAIN', '') or '').strip().lower()
    if cfg_domain and cfg_domain not in base_domains:
        base_domains.append(cfg_domain)
    if getattr(settings, 'DEBUG', False):
        for dev_base in ('localhost', 'crm.teamalmuqaddas.tech'):
            if dev_base not in base_domains:
                base_domains.append(dev_base)

    for base_dom in base_domains:
        suffix = f'.{base_dom}'
        if base_dom and clean_host.endswith(suffix):
            sub = clean_host[:-len(suffix)]
            if sub and '.' not in sub:
                from platform_core.models import Company

                comp = (
                    Company.objects.select_related('db_config', 'subscription', 'subscription__plan')
                    .filter(subdomain__iexact=sub, provisioning_status=Company.PROVISION_READY)
                    .first()
                )
                if comp:
                    return comp
    return None


def add_company_domain(company, domain_name, domain_type=TenantDomain.TYPE_CUSTOM, is_primary=False, verify=False):
    clean = normalize_hostname(domain_name)
    if TenantDomain.objects.filter(domain__iexact=clean).exists():
        raise ValidationError(f'Domain "{clean}" is already registered to another portal.')

    if is_primary:
        company.domains.update(is_primary=False)

    return TenantDomain.objects.create(
        company=company,
        domain=clean,
        domain_type=domain_type,
        is_primary=is_primary,
        is_verified=verify,
        is_active=True,
        verification_token=secrets.token_hex(16),
        verified_at=timezone.now() if verify else None,
    )
