"""Backend subscription quota & storage limit enforcement for tenant operations."""
import os
from django.conf import settings
from django.core.exceptions import ValidationError


def get_tenant_storage_usage_bytes(company):
    """Calculate total private media bytes stored for a tenant."""
    tenant_dir = os.path.join(str(settings.MEDIA_ROOT), 'tenants', company.slug)
    if not os.path.isdir(tenant_dir):
        return 0
    total = 0
    for root, _, files in os.walk(tenant_dir):
        for fname in files:
            fpath = os.path.join(root, fname)
            try:
                total += os.path.getsize(fpath)
            except OSError:
                pass
    return total


def _get_active_subscription(company):
    if not company:
        return None
    return getattr(company, 'subscription', None)


def enforce_subscription_writable(company):
    sub = _get_active_subscription(company)
    if sub and sub.status in ('EXPIRED', 'SUSPENDED', 'CANCELLED'):
        raise ValidationError(
            f'Subscription status is "{sub.get_status_display()}". '
            'Please renew or reactivate your subscription to add or modify records.'
        )


def enforce_user_quota(company):
    sub = _get_active_subscription(company)
    if not sub:
        return
    enforce_subscription_writable(company)
    from accounts.models import CustomUser

    current_count = CustomUser.objects.filter(is_active=True).count()
    if current_count >= sub.plan.max_users:
        raise ValidationError(
            f'User limit reached ({current_count}/{sub.plan.max_users}) for the "{sub.plan.name}" plan.'
        )


def enforce_haji_quota(company):
    sub = _get_active_subscription(company)
    if not sub:
        return
    enforce_subscription_writable(company)
    from hajis.models import Haji

    current_count = Haji.objects.count()
    if current_count >= sub.plan.max_hajis:
        raise ValidationError(
            f'Haji registration limit reached ({current_count}/{sub.plan.max_hajis}) for the "{sub.plan.name}" plan.'
        )


def enforce_storage_quota(company, incoming_bytes=0):
    sub = _get_active_subscription(company)
    if not sub:
        return
    enforce_subscription_writable(company)
    limit_bytes = sub.plan.storage_limit_mb * 1024 * 1024
    used_bytes = get_tenant_storage_usage_bytes(company)
    if used_bytes + incoming_bytes > limit_bytes:
        raise ValidationError(
            f'Storage limit exceeded ({sub.plan.storage_limit_mb} MB allowed on "{sub.plan.name}" plan).'
        )
