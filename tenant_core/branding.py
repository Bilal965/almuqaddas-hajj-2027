"""Tenant-aware branding and CompanySettings lookup with tenant-scoped caching."""
from django.core.cache import cache
from django.urls import reverse
from tenant_core.state import get_current_tenant, get_current_tenant_db, tenant_cache_key


def invalidate_tenant_branding_cache():
    cache.delete(tenant_cache_key('branding_dict'))


def get_tenant_branding(company=None):
    """Load white-label branding and settings for the active tenant without hardcoded agency values."""
    active_company = company or get_current_tenant()
    active_db = get_current_tenant_db()
    if not active_company or not active_db:
        return None

    cache_key = tenant_cache_key('branding_dict')
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    from accounts.models import CompanySettings

    settings_obj = CompanySettings.get_solo()
    data = {
        'company_name': settings_obj.company_name or active_company.name,
        'short_name': settings_obj.short_name or active_company.short_name or active_company.name,
        'tagline': settings_obj.tagline,
        'primary_color': settings_obj.primary_color or '#0F3D7A',
        'secondary_color': settings_obj.secondary_color or '#1E293B',
        'login_branding_text': settings_obj.login_branding_text or 'Authorized Staff Portal',
        'website': settings_obj.website or active_company.website,
        'office_address': settings_obj.office_address,
        'city': settings_obj.city,
        'state': settings_obj.state,
        'country': settings_obj.country,
        'pin_code': settings_obj.pin_code,
        'contact_phone': settings_obj.contact_phone,
        'alternate_phone': settings_obj.alternate_phone,
        'official_email': settings_obj.official_email,
        'support_email': settings_obj.support_email,
        'gst_or_reg_no': settings_obj.gst_or_reg_no,
        'registration_number': settings_obj.registration_number,
        'invoice_header': settings_obj.invoice_header,
        'receipt_header': settings_obj.receipt_header,
        'authorized_company_details': settings_obj.authorized_company_details,
        'receipt_footer_note': settings_obj.receipt_footer_note,
        'pdf_branding_note': settings_obj.pdf_branding_note,
        'default_currency': settings_obj.default_currency or '₹',
        'date_format': settings_obj.date_format or 'd-M-Y',
        'time_zone': settings_obj.time_zone or 'Asia/Kolkata',
        'financial_year': settings_obj.financial_year or '2026-2027',
        'default_country': settings_obj.default_country or 'India',
        'max_upload_mb': settings_obj.max_upload_mb or 5,
        'has_logo': bool(settings_obj.logo),
        'has_favicon': bool(settings_obj.favicon),
        'has_login_logo': bool(settings_obj.login_logo or settings_obj.logo),
        'has_receipt_logo': bool(settings_obj.receipt_logo or settings_obj.logo),
        'logo_url': reverse('accounts:brand_asset', kwargs={'kind': 'logo'}) if settings_obj.logo else '',
        'favicon_url': reverse('accounts:brand_asset', kwargs={'kind': 'favicon'}) if settings_obj.favicon else '',
        'login_logo_url': (
            reverse('accounts:brand_asset', kwargs={'kind': 'login_logo'})
            if (settings_obj.login_logo or settings_obj.logo)
            else ''
        ),
    }
    cache.set(cache_key, data, 300)
    return data
