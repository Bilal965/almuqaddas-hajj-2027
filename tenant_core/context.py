"""Template context processor exposing tenant branding or platform settings safely."""
from platform_core.models import GlobalPlatformSettings
from tenant_core.branding import get_tenant_branding
from tenant_core.state import get_current_tenant


def tenant_globals(request):
    platform_cfg = GlobalPlatformSettings.get_solo()
    company = get_current_tenant()

    if company is None:
        return {
            'platform_settings': platform_cfg,
            'current_company': None,
            'tenant_branding': None,
            'company_settings': None,
            'crm_company_name': platform_cfg.platform_name,
            'crm_company_tagline': platform_cfg.support_email or '',
        }

    from accounts.models import CompanySettings

    settings_obj = CompanySettings.get_solo()
    branding = get_tenant_branding(company)
    subscription = getattr(company, 'subscription', None)
    return {
        'platform_settings': platform_cfg,
        'current_company': company,
        'tenant_subscription': subscription,
        'company_settings': settings_obj,
        'tenant_branding': branding,
        'crm_company_name': branding['company_name'],
        'crm_company_tagline': branding['tagline'],
    }
