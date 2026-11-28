"""Controlled, audited platform metrics & administration utilities."""
from decimal import Decimal
from django.db.models import Sum
from django.db.models.functions import Coalesce

from platform_core.database_management import ensure_tenant_connection
from platform_core.models import Company, PlatformAuditLog, TenantDatabaseConfig
from subscriptions.models import SubscriptionInvoice
from tenant_core.state import use_tenant


def log_platform_event(admin_user, action, target_type, target_id='', target_repr='', details='', request=None):
    ip = None
    if request:
        xff = request.META.get('HTTP_X_FORWARDED_FOR')
        ip = xff.split(',')[0].strip() if xff else request.META.get('REMOTE_ADDR')
    PlatformAuditLog.objects.create(
        admin=admin_user,
        admin_username=admin_user.username if admin_user else 'system',
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id != '' else '',
        target_repr=(target_repr or '')[:255],
        details=details,
        ip_address=ip,
    )


def get_platform_dashboard_metrics():
    """Aggregate platform-wide statistics safely across Master & ready Tenant DBs."""
    companies = list(Company.objects.select_related('db_config', 'subscription', 'subscription__plan'))
    total_companies = len(companies)
    active_companies = sum(1 for c in companies if c.status == Company.STATUS_ACTIVE)
    suspended_companies = sum(1 for c in companies if c.status == Company.STATUS_SUSPENDED)
    total_tenant_dbs = TenantDatabaseConfig.objects.filter(is_active=True).count()

    total_users = 0
    total_hajis = 0
    for comp in companies:
        if comp.provisioning_status != Company.PROVISION_READY:
            continue
        try:
            alias = ensure_tenant_connection(comp)
            with use_tenant(comp, alias):
                from accounts.models import CustomUser
                from hajis.models import Haji

                total_users += CustomUser.objects.count()
                total_hajis += Haji.objects.count()
        except Exception:
            pass

    revenue = SubscriptionInvoice.objects.filter(status=SubscriptionInvoice.STATUS_PAID).aggregate(
        total=Coalesce(Sum('amount'), Decimal('0.00'))
    )['total']

    return {
        'total_companies': total_companies,
        'active_companies': active_companies,
        'suspended_companies': suspended_companies,
        'total_tenant_dbs': total_tenant_dbs,
        'total_users_across_platform': total_users,
        'total_hajis_across_platform': total_hajis,
        'subscription_revenue': revenue,
    }
