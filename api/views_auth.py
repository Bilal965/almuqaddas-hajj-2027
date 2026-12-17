"""Authentication, Tenant Branding, User Profile & Password Reset API endpoints."""
from datetime import timedelta
from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.forms import PasswordResetForm
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from audit.models import AuditLog
from audit.utils import log_audit_event
from .authentication import (
    _client_ip,
    issue_token_pair,
    revoke_refresh_token,
    rotate_refresh_token,
)
from .models import DevicePushToken
from .serializers import serialize_tenant_branding, serialize_user


@api_view(['GET'])
@permission_classes([AllowAny])
def tenant_info_api(request):
    """Return resolved white-label company branding for the current portal hostname."""
    tenant = getattr(request, 'tenant', None)
    if not tenant:
        return Response({'detail': 'Tenant portal not found.'}, status=status.HTTP_404_NOT_FOUND)
    return Response({'tenant': serialize_tenant_branding(tenant, request=request)})


@api_view(['POST'])
@permission_classes([AllowAny])
def login_api(request):
    """Authenticate an existing Django tenant user and issue tenant-bound JWT tokens."""
    tenant = getattr(request, 'tenant', None)
    if not tenant:
        return Response({'detail': 'Tenant portal not found.'}, status=status.HTTP_404_NOT_FOUND)

    username = (request.data.get('username') or request.data.get('email') or '').strip()
    password = request.data.get('password') or ''
    device_name = (request.data.get('device_name') or '').strip()
    platform = (request.data.get('platform') or '').strip()

    if not username or not password:
        return Response({'detail': 'Username/email and password are required.'}, status=status.HTTP_400_BAD_REQUEST)

    User = get_user_model()
    candidate = User.objects.filter(username__iexact=username).first() or User.objects.filter(email__iexact=username).first()
    if candidate and candidate.is_locked:
        return Response(
            {'detail': 'Account temporarily locked due to repeated failed attempts. Please try again later.'},
            status=status.HTTP_423_LOCKED,
        )

    user = authenticate(request, username=username, password=password)
    if user is None:
        if candidate:
            max_attempts = getattr(settings, 'LOGIN_MAX_ATTEMPTS', 5)
            lock_mins = getattr(settings, 'LOGIN_LOCKOUT_MINUTES', 15)
            candidate.failed_login_attempts += 1
            if candidate.failed_login_attempts >= max_attempts:
                candidate.locked_until = timezone.now() + timedelta(minutes=lock_mins)
            candidate.save(update_fields=['failed_login_attempts', 'locked_until'])
        return Response({'detail': 'Invalid username/email or password.'}, status=status.HTTP_401_UNAUTHORIZED)

    if not user.is_active:
        return Response({'detail': 'This user account is disabled.'}, status=status.HTTP_403_FORBIDDEN)

    if user.failed_login_attempts or user.locked_until:
        user.failed_login_attempts = 0
        user.locked_until = None
        user.save(update_fields=['failed_login_attempts', 'locked_until'])

    user.last_login = timezone.now()
    user.save(update_fields=['last_login'])

    tokens = issue_token_pair(user, tenant, request=request, device_name=device_name, platform=platform)
    log_audit_event(
        'LOGIN_SUCCESS',
        user=user,
        model_name='MobileSession',
        object_id=user.pk,
        object_repr=user.username,
        notes=f'Mobile JWT login ({platform or "unknown"})',
        request=request,
    )
    return Response(
        {
            **tokens,
            'user': serialize_user(user),
            'tenant': serialize_tenant_branding(tenant, request=request),
        }
    )


@api_view(['POST'])
@permission_classes([AllowAny])
def refresh_api(request):
    """Rotate a valid mobile refresh token into a new access+refresh pair."""
    tenant = getattr(request, 'tenant', None)
    if not tenant:
        return Response({'detail': 'Tenant portal not found.'}, status=status.HTTP_404_NOT_FOUND)
    raw_refresh = (request.data.get('refresh') or '').strip()
    user, tokens = rotate_refresh_token(raw_refresh, tenant, request=request)
    return Response(
        {
            **tokens,
            'user': serialize_user(user),
            'tenant': serialize_tenant_branding(tenant, request=request),
        }
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def logout_api(request):
    """Revoke refresh token and deactivate device push token if supplied."""
    raw_refresh = (request.data.get('refresh') or '').strip()
    push_token = (request.data.get('expo_push_token') or '').strip()
    if raw_refresh:
        revoke_refresh_token(raw_refresh, user=request.user)
    if push_token:
        DevicePushToken.objects.filter(user=request.user, expo_push_token=push_token).update(is_active=False)
    log_audit_event(
        'LOGOUT',
        user=request.user,
        model_name='MobileSession',
        object_id=request.user.pk,
        object_repr=request.user.username,
        notes='Mobile JWT logout',
        request=request,
    )
    return Response({'detail': 'Logged out successfully.'})


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def me_api(request):
    """Get or update the logged-in user's own basic profile details."""
    tenant = getattr(request, 'tenant', None)
    if request.method == 'PATCH':
        for field in ('first_name', 'last_name', 'phone', 'branch'):
            if field in request.data:
                setattr(request.user, field, str(request.data.get(field) or '').strip()[:150])
        request.user.save()
    return Response(
        {
            'user': serialize_user(request.user),
            'tenant': serialize_tenant_branding(tenant, request=request),
        }
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def password_change_api(request):
    """Change authenticated user's password after verifying current password."""
    old_pw = request.data.get('current_password') or ''
    new_pw = request.data.get('new_password') or ''
    if not old_pw or not new_pw:
        return Response({'detail': 'Current and new passwords are required.'}, status=status.HTTP_400_BAD_REQUEST)
    if not request.user.check_password(old_pw):
        return Response({'detail': 'Current password is incorrect.'}, status=status.HTTP_400_BAD_REQUEST)
    if len(new_pw) < 8:
        return Response({'detail': 'New password must be at least 8 characters long.'}, status=status.HTTP_400_BAD_REQUEST)
    request.user.set_password(new_pw)
    request.user.save(update_fields=['password'])
    log_audit_event(
        'PASSWORD_CHANGE',
        user=request.user,
        model_name='CustomUser',
        object_id=request.user.pk,
        object_repr=request.user.username,
        notes='Password changed from mobile app',
        request=request,
    )
    return Response({'detail': 'Password updated successfully.'})


@api_view(['POST'])
@permission_classes([AllowAny])
def password_reset_api(request):
    """Trigger Django PasswordResetForm email for an active tenant user."""
    email = (request.data.get('email') or '').strip()
    if not email:
        return Response({'detail': 'Email address is required.'}, status=status.HTTP_400_BAD_REQUEST)
    form = PasswordResetForm({'email': email})
    if form.is_valid():
        form.save(
            request=request,
            use_https=request.is_secure(),
            email_template_name='registration/password_reset_email.html',
        )
    return Response(
        {'detail': 'If an active account matches that email, password reset instructions have been sent.'}
    )
