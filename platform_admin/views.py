"""Views for the separate Platform Super Admin Panel (/platform/...)."""
import os
import uuid
from datetime import timedelta
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from platform_admin.forms import (
    CompanyEditForm,
    CompanyProvisionForm,
    CompanySubscriptionManageForm,
    GlobalPlatformSettingsForm,
    PlatformLoginForm,
    ResetCompanyAdminPasswordForm,
    SubscriptionInvoiceForm,
    SubscriptionPlanForm,
    TenantDomainForm,
)
from platform_core.database_management import (
    backup_tenant_database,
    ensure_tenant_connection,
    restore_tenant_database,
    run_tenant_migrations,
)
from platform_core.domain_management import add_company_domain
from platform_core.middleware import platform_login_required
from platform_core.models import (
    Company,
    GlobalPlatformSettings,
    PlatformAdmin,
    PlatformAuditLog,
    PlatformBackupRecord,
    ProvisioningLog,
    TenantDatabaseConfig,
    TenantDomain,
)
from platform_core.services import get_platform_dashboard_metrics, log_platform_event
from platform_core.tenant_provisioning import TenantProvisioningService
from subscriptions.models import CompanySubscription, SubscriptionInvoice, SubscriptionPlan
from tenant_core.permissions import get_tenant_storage_usage_bytes
from tenant_core.state import use_tenant


def platform_login_view(request):
    if getattr(request, 'platform_admin', None):
        return redirect('platform_admin:dashboard')

    form = PlatformLoginForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        ident = form.cleaned_data['identifier'].strip()
        pw = form.cleaned_data['password']
        admin_obj = PlatformAdmin.objects.filter(
            Q(username__iexact=ident) | Q(email__iexact=ident)
        ).first()

        if admin_obj and admin_obj.is_locked:
            messages.error(request, 'Platform Admin account temporarily locked. Try again later.')
            return render(request, 'platform/login.html', {'form': form})

        if admin_obj and admin_obj.is_active and admin_obj.check_password(pw):
            admin_obj.failed_login_attempts = 0
            admin_obj.locked_until = None
            admin_obj.last_login = timezone.now()
            admin_obj.save(update_fields=['failed_login_attempts', 'locked_until', 'last_login'])

            request.session.flush()
            request.session['platform_admin_id'] = admin_obj.pk
            request.session.set_expiry(8 * 60 * 60)

            log_platform_event(
                admin_obj, 'PLATFORM_LOGIN', 'PlatformAdmin', admin_obj.pk, admin_obj.username, request=request
            )
            return redirect('platform_admin:dashboard')

        if admin_obj:
            admin_obj.failed_login_attempts += 1
            if admin_obj.failed_login_attempts >= 5:
                admin_obj.locked_until = timezone.now() + timedelta(minutes=15)
            admin_obj.save(update_fields=['failed_login_attempts', 'locked_until'])
        log_platform_event(None, 'PLATFORM_LOGIN_FAILED', 'PlatformAdmin', target_repr=ident, request=request)
        messages.error(request, 'Invalid Platform Admin credentials.')

    return render(request, 'platform/login.html', {'form': form})


@platform_login_required
@require_POST
def platform_logout_view(request):
    log_platform_event(
        request.platform_admin,
        'PLATFORM_LOGOUT',
        'PlatformAdmin',
        request.platform_admin.pk,
        request.platform_admin.username,
        request=request,
    )
    request.session.pop('platform_admin_id', None)
    messages.info(request, 'Signed out from Platform Super Admin Panel.')
    return redirect('platform_admin:login')


@platform_login_required
def platform_dashboard_view(request):
    metrics = get_platform_dashboard_metrics()
    recent_companies = Company.objects.select_related('db_config', 'subscription', 'subscription__plan').order_by('-created_at')[:6]
    recent_logs = PlatformAuditLog.objects.order_by('-timestamp')[:8]
    return render(
        request,
        'platform/dashboard.html',
        {
            **metrics,
            'recent_companies': recent_companies,
            'recent_logs': recent_logs,
            'active_pnav': 'dashboard',
        },
    )


@platform_login_required
def company_list_view(request):
    q = request.GET.get('q', '').strip()
    status_f = request.GET.get('status', '').strip()
    companies = Company.objects.select_related('db_config', 'subscription', 'subscription__plan').prefetch_related('domains')
    if q:
        companies = companies.filter(Q(name__icontains=q) | Q(slug__icontains=q) | Q(official_email__icontains=q))
    if status_f:
        companies = companies.filter(status=status_f)

    return render(
        request,
        'platform/company_list.html',
        {
            'companies': companies,
            'q': q,
            'status_f': status_f,
            'status_choices': Company.STATUS_CHOICES,
            'active_pnav': 'companies',
        },
    )


@platform_login_required
def company_create_view(request):
    form = CompanyProvisionForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        try:
            extra_domains = [cd['custom_domain'].strip()] if cd.get('custom_domain') else []
            company = TenantProvisioningService.provision_company(
                name=cd['name'],
                short_name=cd.get('short_name') or cd['name'],
                slug=cd['slug'],
                subdomain=cd['subdomain'],
                official_email=cd['official_email'],
                phone=cd.get('phone', ''),
                website=cd.get('website', ''),
                country=cd.get('country') or 'India',
                plan=cd.get('plan'),
                subscription_status=cd['subscription_status'],
                primary_color=cd.get('primary_color') or '#0F3D7A',
                secondary_color=cd.get('secondary_color') or '#1E293B',
                logo_file=cd.get('logo'),
                admin_username=cd['admin_username'],
                admin_full_name=cd.get('admin_full_name', ''),
                admin_email=cd.get('admin_email') or cd['official_email'],
                admin_password=cd['admin_password'],
                created_by=request.platform_admin,
                extra_domains=extra_domains,
            )
            messages.success(
                request,
                f'Company "{company.name}" provisioned with isolated database "{company.db_config.db_name}".',
            )
            return redirect('platform_admin:company_detail', pk=company.pk)
        except Exception as exc:
            form.add_error(None, str(exc))

    return render(
        request,
        'platform/company_create.html',
        {'form': form, 'active_pnav': 'add_company'},
    )


@platform_login_required
def company_detail_view(request, pk):
    company = get_object_or_404(
        Company.objects.select_related('db_config', 'subscription', 'subscription__plan').prefetch_related('domains', 'provisioning_logs', 'backups'),
        pk=pk,
    )
    tenant_stats = {'users': 0, 'hajis': 0, 'storage_mb': 0.0, 'admin_usernames': []}
    if company.provisioning_status == Company.PROVISION_READY:
        try:
            alias = ensure_tenant_connection(company)
            with use_tenant(company, alias):
                from accounts.models import CustomUser
                from hajis.models import Haji

                tenant_stats['users'] = CustomUser.objects.count()
                tenant_stats['hajis'] = Haji.objects.count()
                tenant_stats['admin_usernames'] = list(
                    CustomUser.objects.filter(role__in=[CustomUser.ROLE_COMPANY_ADMIN, CustomUser.ROLE_SUPER_ADMIN])
                    .values_list('username', flat=True)
                )
            tenant_stats['storage_mb'] = round(get_tenant_storage_usage_bytes(company) / (1024 * 1024), 2)
        except Exception as exc:
            tenant_stats['error'] = str(exc)

    reset_form = ResetCompanyAdminPasswordForm(
        initial={'username': tenant_stats['admin_usernames'][0] if tenant_stats['admin_usernames'] else 'admin'}
    )
    sub_form = CompanySubscriptionManageForm(instance=getattr(company, 'subscription', None))

    return render(
        request,
        'platform/company_detail.html',
        {
            'company': company,
            'tenant_stats': tenant_stats,
            'reset_form': reset_form,
            'sub_form': sub_form,
            'active_pnav': 'companies',
        },
    )


@platform_login_required
def company_edit_view(request, pk):
    company = get_object_or_404(Company, pk=pk)
    form = CompanyEditForm(request.POST or None, instance=company)
    if request.method == 'POST' and form.is_valid():
        updated = form.save()
        log_platform_event(
            request.platform_admin,
            'UPDATE_COMPANY',
            'Company',
            updated.pk,
            updated.name,
            details=f'Status={updated.status}',
            request=request,
        )
        messages.success(request, f'Company "{updated.name}" updated.')
        return redirect('platform_admin:company_detail', pk=updated.pk)
    return render(request, 'platform/company_edit.html', {'form': form, 'company': company, 'active_pnav': 'companies'})


@platform_login_required
@require_POST
def company_status_action_view(request, pk):
    company = get_object_or_404(Company, pk=pk)
    action = request.POST.get('status_action')
    mapping = {
        'activate': Company.STATUS_ACTIVE,
        'suspend': Company.STATUS_SUSPENDED,
        'deactivate': Company.STATUS_INACTIVE,
    }
    if action in mapping:
        company.status = mapping[action]
        company.save(update_fields=['status', 'updated_at'])
        log_platform_event(
            request.platform_admin,
            f'COMPANY_{action.upper()}',
            'Company',
            company.pk,
            company.name,
            request=request,
        )
        messages.success(request, f'Company "{company.name}" status changed to {company.get_status_display()}.')
    return redirect('platform_admin:company_detail', pk=company.pk)


@platform_login_required
@require_POST
def company_reset_admin_password_view(request, pk):
    company = get_object_or_404(Company, pk=pk)
    form = ResetCompanyAdminPasswordForm(request.POST)
    if form.is_valid():
        uname = form.cleaned_data['username'].strip()
        new_pw = form.cleaned_data['new_password']
        alias = ensure_tenant_connection(company)
        with use_tenant(company, alias):
            from accounts.models import CustomUser

            user = CustomUser.objects.filter(username__iexact=uname).first()
            if not user:
                messages.error(request, f'No tenant user found with username "{uname}".')
                return redirect('platform_admin:company_detail', pk=company.pk)
            user.set_password(new_pw)
            user.failed_login_attempts = 0
            user.locked_until = None
            user.save()
        log_platform_event(
            request.platform_admin,
            'RESET_TENANT_ADMIN_PASSWORD',
            'Company',
            company.pk,
            company.name,
            details=f'Reset password for tenant user "{uname}"',
            request=request,
        )
        messages.success(request, f'Password reset for "{uname}" in {company.name}.')
    else:
        messages.error(request, 'Invalid password reset input (minimum 8 characters).')
    return redirect('platform_admin:company_detail', pk=company.pk)


@platform_login_required
@require_POST
def company_update_subscription_view(request, pk):
    company = get_object_or_404(Company, pk=pk)
    sub = getattr(company, 'subscription', None)
    form = CompanySubscriptionManageForm(request.POST, instance=sub)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.company = company
        obj.save()
        log_platform_event(
            request.platform_admin,
            'UPDATE_SUBSCRIPTION',
            'CompanySubscription',
            obj.pk,
            company.name,
            details=f'Plan={obj.plan.name}, Status={obj.status}',
            request=request,
        )
        messages.success(request, f'Subscription updated for {company.name}.')
    return redirect('platform_admin:company_detail', pk=company.pk)


@platform_login_required
def tenant_management_view(request):
    companies = Company.objects.select_related('db_config', 'subscription', 'subscription__plan').prefetch_related('domains')
    rows = []
    for c in companies:
        info = {'company': c, 'users': 0, 'hajis': 0, 'storage_mb': 0.0}
        if c.provisioning_status == Company.PROVISION_READY:
            try:
                alias = ensure_tenant_connection(c)
                with use_tenant(c, alias):
                    from accounts.models import CustomUser
                    from hajis.models import Haji

                    info['users'] = CustomUser.objects.count()
                    info['hajis'] = Haji.objects.count()
                info['storage_mb'] = round(get_tenant_storage_usage_bytes(c) / (1024 * 1024), 2)
            except Exception as exc:
                info['error'] = str(exc)
        rows.append(info)
    return render(request, 'platform/tenant_management.html', {'rows': rows, 'active_pnav': 'tenants'})


@platform_login_required
def database_management_view(request):
    configs = TenantDatabaseConfig.objects.select_related('company').order_by('db_alias')
    return render(request, 'platform/database_management.html', {'configs': configs, 'active_pnav': 'databases'})


@platform_login_required
@require_POST
def database_migrate_tenant_view(request, pk):
    company = get_object_or_404(Company, pk=pk)
    try:
        alias = run_tenant_migrations(company)
        log_platform_event(
            request.platform_admin,
            'RUN_TENANT_MIGRATIONS',
            'TenantDatabaseConfig',
            company.db_config.pk,
            alias,
            request=request,
        )
        messages.success(request, f'Migrations verified/applied cleanly on "{alias}".')
    except Exception as exc:
        messages.error(request, f'Migration failed for {company.name}: {exc}')
    return redirect('platform_admin:databases')


@platform_login_required
def subscription_plan_list_view(request):
    plans = SubscriptionPlan.objects.all()
    return render(request, 'platform/plan_list.html', {'plans': plans, 'active_pnav': 'plans'})


@platform_login_required
def subscription_plan_create_view(request):
    form = SubscriptionPlanForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        plan = form.save()
        log_platform_event(request.platform_admin, 'CREATE_PLAN', 'SubscriptionPlan', plan.pk, plan.name, request=request)
        messages.success(request, f'Subscription plan "{plan.name}" created.')
        return redirect('platform_admin:plans')
    return render(request, 'platform/plan_form.html', {'form': form, 'page_title': 'Add Subscription Plan', 'active_pnav': 'plans'})


@platform_login_required
def subscription_plan_edit_view(request, pk):
    plan = get_object_or_404(SubscriptionPlan, pk=pk)
    form = SubscriptionPlanForm(request.POST or None, instance=plan)
    if request.method == 'POST' and form.is_valid():
        updated = form.save()
        log_platform_event(request.platform_admin, 'UPDATE_PLAN', 'SubscriptionPlan', updated.pk, updated.name, request=request)
        messages.success(request, f'Subscription plan "{updated.name}" updated.')
        return redirect('platform_admin:plans')
    return render(request, 'platform/plan_form.html', {'form': form, 'page_title': f'Edit Plan: {plan.name}', 'active_pnav': 'plans'})


@platform_login_required
def billing_management_view(request):
    form = SubscriptionInvoiceForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        inv = form.save(commit=False)
        inv.invoice_number = f'INV-{timezone.localdate():%Y%m}-{uuid.uuid4().hex[:6].upper()}'
        inv.subscription = getattr(inv.company, 'subscription', None)
        if inv.status == SubscriptionInvoice.STATUS_PAID:
            inv.paid_at = timezone.now()
        inv.save()
        log_platform_event(request.platform_admin, 'CREATE_INVOICE', 'SubscriptionInvoice', inv.pk, inv.invoice_number, request=request)
        messages.success(request, f'Invoice {inv.invoice_number} created.')
        return redirect('platform_admin:billing')

    subscriptions = CompanySubscription.objects.select_related('company', 'plan').order_by('company__name')
    invoices = SubscriptionInvoice.objects.select_related('company', 'subscription').order_by('-created_at')[:30]
    return render(
        request,
        'platform/billing.html',
        {
            'form': form,
            'subscriptions': subscriptions,
            'invoices': invoices,
            'active_pnav': 'billing',
        },
    )


@platform_login_required
@require_POST
def mark_invoice_paid_view(request, pk):
    inv = get_object_or_404(SubscriptionInvoice, pk=pk)
    inv.status = SubscriptionInvoice.STATUS_PAID
    inv.paid_at = timezone.now()
    inv.save(update_fields=['status', 'paid_at'])
    log_platform_event(request.platform_admin, 'MARK_INVOICE_PAID', 'SubscriptionInvoice', inv.pk, inv.invoice_number, request=request)
    messages.success(request, f'Invoice {inv.invoice_number} marked as Paid.')
    return redirect('platform_admin:billing')


@platform_login_required
def domain_management_view(request):
    form = TenantDomainForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        try:
            dom = add_company_domain(
                cd['company'],
                cd['domain'],
                domain_type=cd['domain_type'],
                is_primary=cd['is_primary'],
                verify=cd['is_verified'],
            )
            log_platform_event(request.platform_admin, 'ADD_DOMAIN', 'TenantDomain', dom.pk, dom.domain, request=request)
            messages.success(request, f'Domain "{dom.domain}" added for {cd["company"].name}.')
            return redirect('platform_admin:domains')
        except ValidationError as exc:
            form.add_error('domain', exc.message if hasattr(exc, 'message') else str(exc))

    domains = TenantDomain.objects.select_related('company').order_by('company__name', '-is_primary')
    return render(request, 'platform/domain_management.html', {'form': form, 'domains': domains, 'active_pnav': 'domains'})


@platform_login_required
@require_POST
def domain_toggle_verify_view(request, pk):
    dom = get_object_or_404(TenantDomain, pk=pk)
    dom.is_verified = not dom.is_verified
    dom.verified_at = timezone.now() if dom.is_verified else None
    dom.save(update_fields=['is_verified', 'verified_at'])
    log_platform_event(request.platform_admin, 'VERIFY_DOMAIN', 'TenantDomain', dom.pk, dom.domain, details=f'verified={dom.is_verified}', request=request)
    messages.success(request, f'Domain "{dom.domain}" verification set to {dom.is_verified}.')
    return redirect('platform_admin:domains')


@platform_login_required
def global_settings_view(request):
    cfg = GlobalPlatformSettings.get_solo()
    form = GlobalPlatformSettingsForm(request.POST or None, instance=cfg)
    if request.method == 'POST' and form.is_valid():
        form.save()
        log_platform_event(request.platform_admin, 'UPDATE_GLOBAL_SETTINGS', 'GlobalPlatformSettings', cfg.pk, cfg.platform_name, request=request)
        messages.success(request, 'Global platform settings saved.')
        return redirect('platform_admin:global_settings')
    return render(request, 'platform/global_settings.html', {'form': form, 'active_pnav': 'global_settings'})


@platform_login_required
def platform_audit_logs_view(request):
    q = request.GET.get('q', '').strip()
    logs = PlatformAuditLog.objects.all()
    if q:
        logs = logs.filter(Q(admin_username__icontains=q) | Q(action__icontains=q) | Q(target_repr__icontains=q) | Q(details__icontains=q))
    paginator = Paginator(logs, 30)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'platform/audit_logs.html', {'page_obj': page_obj, 'q': q, 'active_pnav': 'audit_logs'})


@platform_login_required
def backup_management_view(request):
    companies = Company.objects.filter(provisioning_status=Company.PROVISION_READY).order_by('name')
    backups = PlatformBackupRecord.objects.select_related('company', 'created_by').order_by('-created_at')[:40]
    return render(request, 'platform/backup_management.html', {'companies': companies, 'backups': backups, 'active_pnav': 'backups'})


@platform_login_required
@require_POST
def trigger_backup_view(request, company_id):
    company = get_object_or_404(Company, pk=company_id)
    fmt = request.POST.get('format', 'auto')
    try:
        rec = backup_tenant_database(company, admin_user=request.platform_admin, backup_format=fmt)
        messages.success(request, f'Backup created for {company.name}: {os.path.basename(rec.file_path)}')
    except Exception as exc:
        messages.error(request, f'Backup failed for {company.name}: {exc}')
    return redirect('platform_admin:backups')


@platform_login_required
def download_backup_view(request, backup_id):
    rec = get_object_or_404(PlatformBackupRecord, pk=backup_id)
    if not os.path.exists(rec.file_path):
        raise Http404('Backup file missing on disk.')
    resp = FileResponse(open(rec.file_path, 'rb'), as_attachment=True, filename=os.path.basename(rec.file_path))
    return resp


@platform_login_required
@require_POST
def restore_backup_view(request, backup_id):
    rec = get_object_or_404(PlatformBackupRecord.objects.select_related('company'), pk=backup_id)
    try:
        restore_tenant_database(rec, admin_user=request.platform_admin)
        messages.success(request, f'Database for {rec.company.name} restored from {os.path.basename(rec.file_path)}.')
    except Exception as exc:
        messages.error(request, f'Restore failed: {exc}')
    return redirect('platform_admin:backups')
