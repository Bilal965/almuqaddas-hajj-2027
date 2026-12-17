"""Tenant-aware middleware resolving verified hostnames to isolated tenant databases."""
import re
from django.http import HttpResponseForbidden, HttpResponseNotFound, JsonResponse
from django.shortcuts import render
from platform_core.database_management import ensure_tenant_connection
from platform_core.domain_management import resolve_company_by_host
from tenant_core.state import clear_current_tenant, set_current_tenant

HOSTNAME_RE = re.compile(r'^[a-z0-9.-]{1,253}$')


class ProxySSLHeaderMiddleware:
    """Normalize Apache X-Forwarded-Ssl / Cloudflare CF-Visitor into HTTP_X_FORWARDED_PROTO before SecurityMiddleware."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.META.get('HTTP_X_FORWARDED_PROTO'):
            xf_ssl = (request.META.get('HTTP_X_FORWARDED_SSL') or '').strip().lower()
            cf_visitor = (request.META.get('HTTP_CF_VISITOR') or '').lower()
            if xf_ssl in ('on', '1', 'true') or '"https"' in cf_visitor:
                request.META['HTTP_X_FORWARDED_PROTO'] = 'https'
        return self.get_response(request)


class TenantResolutionMiddleware:
    """
    Resolves the tenant strictly from verified HTTP_HOST records in the Master DB.
    Never trusts query string or form parameters for tenant selection.
    """

    PLATFORM_PREFIXES = ('/platform/', '/django-admin/', '/static/')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        clear_current_tenant()
        request.tenant = None
        request.tenant_db = None

        path = request.path or '/'
        if any(path.startswith(prefix) for prefix in self.PLATFORM_PREFIXES):
            return self.get_response(request)

        raw_host = request.get_host().split(':')[0].strip().lower()
        if not raw_host or not HOSTNAME_RE.match(raw_host):
            if path.startswith('/api/'):
                return JsonResponse({'detail': 'Invalid portal hostname.'}, status=404)
            return HttpResponseNotFound('Invalid portal hostname.')

        company = resolve_company_by_host(raw_host)
        if company is None:
            if path.startswith('/api/'):
                return JsonResponse({'detail': f'Portal not found for host "{raw_host}".'}, status=404)
            return render(
                request,
                'platform/portal_not_found.html',
                {'requested_host': raw_host},
                status=404,
            )

        if company.status != company.STATUS_ACTIVE:
            if path.startswith('/api/'):
                return JsonResponse({'detail': 'This company portal is currently suspended.'}, status=403)
            return render(
                request,
                'platform/portal_suspended.html',
                {'company': company},
                status=403,
            )

        # Enforce strict session-to-tenant binding so session cookies never cross portals
        session_tenant = request.session.get('_tenant_slug')
        if session_tenant and session_tenant != company.slug:
            request.session.flush()
        if request.session.get('platform_admin_id'):
            # Never reuse a platform admin session inside a tenant portal
            request.session.pop('platform_admin_id', None)

        db_alias = ensure_tenant_connection(company)
        set_current_tenant(company, db_alias)
        request.tenant = company
        request.tenant_db = db_alias

        try:
            response = self.get_response(request)
            if request.user.is_authenticated and request.session.get('_tenant_slug') != company.slug:
                request.session['_tenant_slug'] = company.slug
            return response
        finally:
            clear_current_tenant()
