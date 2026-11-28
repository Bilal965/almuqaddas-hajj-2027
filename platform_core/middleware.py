"""Platform administrator authentication middleware & decorators (Master DB only)."""
from functools import wraps
from django.shortcuts import redirect
from platform_core.models import PlatformAdmin


class PlatformAuthMiddleware:
    """Loads `request.platform_admin` exclusively for /platform/ routes from Master DB."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.platform_admin = None
        if request.path.startswith('/platform/'):
            admin_id = request.session.get('platform_admin_id')
            if admin_id:
                admin_obj = PlatformAdmin.objects.filter(pk=admin_id, is_active=True).first()
                if admin_obj:
                    request.platform_admin = admin_obj
                else:
                    request.session.pop('platform_admin_id', None)
        return self.get_response(request)


def platform_login_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not getattr(request, 'platform_admin', None):
            return redirect('platform_admin:login')
        return view_func(request, *args, **kwargs)

    return _wrapped
