"""Tenant-bound JWT authentication for standalone native mobile clients."""
import hashlib
import secrets
from datetime import timedelta
import jwt
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework import authentication, exceptions

from .models import MobileRefreshToken


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()


def _client_ip(request):
    if request is None:
        return None
    xff = (request.META.get('HTTP_X_FORWARDED_FOR') or '').split(',')[0].strip()
    return xff or request.META.get('REMOTE_ADDR') or None


def encode_access_token(user, tenant) -> tuple[str, int]:
    """Create a short-lived JWT access token strictly bound to user + tenant."""
    ttl_minutes = getattr(settings, 'MOBILE_JWT_ACCESS_MINUTES', 60)
    now = timezone.now()
    exp = now + timedelta(minutes=ttl_minutes)
    payload = {
        'type': 'access',
        'sub': str(user.pk),
        'uid': user.pk,
        'username': user.username,
        'role': user.role,
        'tenant_id': tenant.pk if tenant else None,
        'tenant_slug': tenant.slug if tenant else '',
        'iat': int(now.timestamp()),
        'exp': int(exp.timestamp()),
    }
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm='HS256')
    if isinstance(token, bytes):
        token = token.decode('utf-8')
    return token, ttl_minutes * 60


def issue_token_pair(user, tenant, request=None, device_name='', platform='') -> dict:
    """Issue access JWT + persisted single-use/rotatable refresh token in tenant DB."""
    access_token, expires_in = encode_access_token(user, tenant)
    raw_refresh = f'mref_{secrets.token_urlsafe(48)}'
    refresh_days = getattr(settings, 'MOBILE_JWT_REFRESH_DAYS', 30)
    MobileRefreshToken.objects.create(
        user=user,
        token_hash=_hash_token(raw_refresh),
        device_name=(device_name or '')[:120],
        platform=(platform or '')[:20],
        ip_address=_client_ip(request),
        expires_at=timezone.now() + timedelta(days=refresh_days),
    )
    return {
        'access': access_token,
        'refresh': raw_refresh,
        'expires_in': expires_in,
        'token_type': 'Bearer',
    }


def rotate_refresh_token(raw_refresh: str, tenant, request=None) -> tuple[object, dict]:
    """Verify refresh token, revoke old record, and issue a fresh token pair atomically."""
    if not raw_refresh:
        raise exceptions.AuthenticationFailed('Refresh token is required.')
    token_hash = _hash_token(raw_refresh.strip())
    with transaction.atomic():
        record = (
            MobileRefreshToken.objects.select_for_update()
            .select_related('user')
            .filter(token_hash=token_hash)
            .first()
        )
        if not record:
            raise exceptions.AuthenticationFailed('Invalid refresh token.')
        if record.revoked_at is not None:
            raise exceptions.AuthenticationFailed('Refresh token has been revoked.')
        if record.expires_at <= timezone.now():
            raise exceptions.AuthenticationFailed('Refresh token has expired.')
        user = record.user
        if not user.is_active or user.is_locked:
            raise exceptions.AuthenticationFailed('User account is inactive or locked.')
        now = timezone.now()
        record.revoked_at = now
        record.last_used_at = now
        record.save(update_fields=['revoked_at', 'last_used_at'])
        pair = issue_token_pair(
            user,
            tenant,
            request=request,
            device_name=record.device_name,
            platform=record.platform,
        )
    return user, pair


def revoke_refresh_token(raw_refresh: str, user=None):
    if not raw_refresh:
        return
    qs = MobileRefreshToken.objects.filter(token_hash=_hash_token(raw_refresh.strip()), revoked_at__isnull=True)
    if user is not None:
        qs = qs.filter(user=user)
    qs.update(revoked_at=timezone.now())


class TenantJWTAuthentication(authentication.BaseAuthentication):
    """
    Authenticates Bearer JWT tokens strictly against the resolved request.tenant DB.
    Rejects tokens issued for another tenant portal.
    """

    keyword = 'Bearer'

    def authenticate(self, request):
        auth_header = authentication.get_authorization_header(request).decode('utf-8', errors='ignore')
        if not auth_header:
            return None
        parts = auth_header.split()
        if len(parts) != 2 or parts[0].lower() != self.keyword.lower():
            return None

        raw_token = parts[1].strip()
        try:
            payload = jwt.decode(raw_token, settings.SECRET_KEY, algorithms=['HS256'])
        except jwt.ExpiredSignatureError:
            raise exceptions.AuthenticationFailed('Access token has expired.')
        except jwt.InvalidTokenError:
            raise exceptions.AuthenticationFailed('Invalid access token.')

        if payload.get('type') != 'access':
            raise exceptions.AuthenticationFailed('Invalid token type.')

        tenant = getattr(request, 'tenant', None)
        if not tenant:
            raise exceptions.AuthenticationFailed('Tenant context could not be resolved for this host.')
        if payload.get('tenant_slug') != tenant.slug or payload.get('tenant_id') != tenant.pk:
            raise exceptions.AuthenticationFailed('Token does not belong to this tenant portal.')

        User = get_user_model()
        user = User.objects.filter(pk=payload.get('uid')).first()
        if not user:
            raise exceptions.AuthenticationFailed('User account not found.')
        if not user.is_active:
            raise exceptions.AuthenticationFailed('User account is disabled.')
        if user.is_locked:
            raise exceptions.AuthenticationFailed('Account is temporarily locked.')

        return (user, payload)

    def authenticate_header(self, request):
        return 'Bearer realm="api"'
