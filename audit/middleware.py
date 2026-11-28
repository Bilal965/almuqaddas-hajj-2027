"""Middleware capturing current request metadata for thread-safe audit logging."""
from threading import local

_request_state = local()


def get_current_request():
    return getattr(_request_state, 'request', None)


def get_client_ip(request):
    if not request:
        return None
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        return x_forwarded_for.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


class AuditRequestMiddleware:
    """Stores the active HTTP request in thread-local storage for audit logging."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _request_state.request = request
        try:
            response = self.get_response(request)
        finally:
            _request_state.request = None
        return response
