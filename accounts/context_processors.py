"""Global template context processor for CRM branding and role navigation flags."""
from accounts.models import CompanySettings


def crm_globals(request):
    company = CompanySettings.get_solo()
    return {
        'company_settings': company,
        'crm_company_name': company.company_name,
        'crm_company_tagline': company.tagline,
    }
