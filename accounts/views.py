"""Views for authentication, password management, user RBAC administration, and settings."""
import io
import os
import sqlite3
import tempfile
from datetime import timedelta
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.management import call_command
from django.db.models import Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.forms import (
    CompanySettingsForm,
    LoginForm,
    StyledPasswordChangeForm,
    UserCreateForm,
    UserEditForm,
)
from accounts.models import CompanySettings
from accounts.permissions import permission_check
from audit.middleware import get_client_ip
from audit.utils import compute_model_diff, log_audit_event

CustomUser = get_user_model()


def _find_user_by_identifier(identifier):
    return CustomUser.objects.filter(
        Q(username__iexact=identifier) | Q(email__iexact=identifier)
    ).first()


def login_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')

    form = LoginForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        identifier = form.cleaned_data['identifier'].strip()
        password = form.cleaned_data['password']
        remember_me = form.cleaned_data['remember_me']
        ip = get_client_ip(request) or 'unknown'
        ip_cache_key = f'login_fail_ip_{ip}'
        ip_fails = cache.get(ip_cache_key, 0)

        max_attempts = getattr(settings, 'LOGIN_MAX_ATTEMPTS', 5)
        lockout_minutes = getattr(settings, 'LOGIN_LOCKOUT_MINUTES', 15)

        if ip_fails >= max_attempts * 3:
            messages.error(
                request,
                f'Too many failed login attempts from this network. Please try again after {lockout_minutes} minutes.',
            )
            return render(request, 'accounts/login.html', {'form': form})

        candidate = _find_user_by_identifier(identifier)
        if candidate and candidate.is_locked:
            remaining = max(1, int((candidate.locked_until - timezone.now()).total_seconds() // 60) + 1)
            log_audit_event(
                action='LOGIN_LOCKED',
                model_name='CustomUser',
                object_id=candidate.pk,
                object_repr=candidate.username,
                user=candidate,
                notes=f'Blocked login attempt while locked ({remaining} min left).',
                request=request,
            )
            messages.error(
                request,
                f'Account temporarily locked due to multiple failed attempts. Try again in {remaining} minute(s).',
            )
            return render(request, 'accounts/login.html', {'form': form})

        user = authenticate(request, username=identifier, password=password)
        if user is not None:
            user.failed_login_attempts = 0
            user.locked_until = None
            user.save(update_fields=['failed_login_attempts', 'locked_until'])
            cache.delete(ip_cache_key)

            login(request, user)
            if remember_me:
                request.session.set_expiry(14 * 24 * 60 * 60)  # 14 days
            else:
                request.session.set_expiry(0)  # Expire on browser close

            log_audit_event(
                action='LOGIN_SUCCESS',
                model_name='CustomUser',
                object_id=user.pk,
                object_repr=user.username,
                user=user,
                notes=f'Logged in (remember_me={remember_me}).',
                request=request,
            )

            next_url = request.POST.get('next') or request.GET.get('next')
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                return redirect(next_url)
            return redirect('dashboard')

        # Failed login handling
        cache.set(ip_cache_key, ip_fails + 1, lockout_minutes * 60)
        if candidate:
            candidate.failed_login_attempts += 1
            if candidate.failed_login_attempts >= max_attempts:
                candidate.locked_until = timezone.now() + timedelta(minutes=lockout_minutes)
                candidate.save(update_fields=['failed_login_attempts', 'locked_until'])
                log_audit_event(
                    action='LOGIN_LOCKED',
                    model_name='CustomUser',
                    object_id=candidate.pk,
                    object_repr=candidate.username,
                    user=candidate,
                    notes=f'Locked after {candidate.failed_login_attempts} failed attempts.',
                    request=request,
                )
                messages.error(
                    request,
                    f'Too many failed login attempts. Account locked for {lockout_minutes} minutes.',
                )
            else:
                candidate.save(update_fields=['failed_login_attempts'])
                log_audit_event(
                    action='LOGIN_FAILED',
                    model_name='CustomUser',
                    object_id=candidate.pk,
                    object_repr=candidate.username,
                    user=candidate,
                    notes=f'Failed attempt #{candidate.failed_login_attempts}.',
                    request=request,
                )
                messages.error(request, 'Invalid username/email or password.')
        else:
            log_audit_event(
                action='LOGIN_FAILED',
                model_name='CustomUser',
                object_repr=identifier,
                notes='Failed login for unknown username/email.',
                request=request,
            )
            messages.error(request, 'Invalid username/email or password.')

    return render(request, 'accounts/login.html', {'form': form})


@login_required
@require_POST
def logout_view(request):
    log_audit_event(
        action='LOGOUT',
        model_name='CustomUser',
        object_id=request.user.pk,
        object_repr=request.user.username,
        user=request.user,
        request=request,
    )
    logout(request)
    messages.info(request, 'You have been signed out securely.')
    return redirect('accounts:login')


@login_required
def password_change_view(request):
    form = StyledPasswordChangeForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        log_audit_event(
            action='PASSWORD_CHANGE',
            model_name='CustomUser',
            object_id=user.pk,
            object_repr=user.username,
            user=user,
            request=request,
        )
        messages.success(request, 'Your password has been updated successfully.')
        return redirect('accounts:password_change')
    return render(request, 'accounts/password_change.html', {'form': form, 'active_nav': 'settings'})


@permission_check(lambda u: u.can_manage_users, 'Only Super Admin can manage CRM users.')
def user_list_view(request):
    q = request.GET.get('q', '').strip()
    role_filter = request.GET.get('role', '').strip()
    users = CustomUser.objects.all()
    if q:
        users = users.filter(
            Q(username__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
            | Q(phone__icontains=q)
        )
    if role_filter:
        users = users.filter(role=role_filter)
    return render(
        request,
        'accounts/user_list.html',
        {
            'users': users,
            'q': q,
            'role_filter': role_filter,
            'role_choices': CustomUser.ROLE_CHOICES,
            'active_nav': 'users',
        },
    )


@permission_check(lambda u: u.can_manage_users, 'Only Super Admin can create CRM users.')
def user_create_view(request):
    form = UserCreateForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user_obj = form.save()
        log_audit_event(
            action='CREATE',
            model_name='CustomUser',
            object_id=user_obj.pk,
            object_repr=str(user_obj),
            notes=f'Created user with role {user_obj.get_role_display()}',
            request=request,
        )
        messages.success(request, f'User "{user_obj.username}" created successfully.')
        return redirect('accounts:user_list')
    return render(
        request,
        'accounts/user_form.html',
        {'form': form, 'page_title': 'Create New User', 'active_nav': 'users'},
    )


@permission_check(lambda u: u.can_manage_users, 'Only Super Admin can edit CRM users.')
def user_edit_view(request, pk):
    target_user = get_object_or_404(CustomUser, pk=pk)
    old_data = {
        'username': target_user.username,
        'email': target_user.email,
        'first_name': target_user.first_name,
        'last_name': target_user.last_name,
        'role': target_user.role,
        'phone': target_user.phone,
        'branch': target_user.branch,
        'is_active': target_user.is_active,
    }
    form = UserEditForm(request.POST or None, instance=target_user)
    if request.method == 'POST' and form.is_valid():
        if target_user.pk == request.user.pk and not form.cleaned_data.get('is_active'):
            messages.error(request, 'You cannot deactivate your own active Super Admin account.')
        else:
            updated = form.save()
            changes = compute_model_diff(
                updated,
                old_data,
                ['username', 'email', 'first_name', 'last_name', 'role', 'phone', 'branch', 'is_active'],
            )
            if form.cleaned_data.get('new_password'):
                changes['password'] = {'old': '***', 'new': 'Reset by Super Admin'}
            log_audit_event(
                action='UPDATE',
                model_name='CustomUser',
                object_id=updated.pk,
                object_repr=str(updated),
                changes=changes,
                request=request,
            )
            messages.success(request, f'User "{updated.username}" updated successfully.')
            return redirect('accounts:user_list')
    return render(
        request,
        'accounts/user_form.html',
        {
            'form': form,
            'target_user': target_user,
            'page_title': f'Edit User: {target_user.username}',
            'active_nav': 'users',
        },
    )


@permission_check(lambda u: u.can_manage_settings, 'Only Super Admin can manage system settings.')
def settings_view(request):
    company = CompanySettings.get_solo()
    form = CompanySettingsForm(request.POST or None, instance=company)
    if request.method == 'POST' and form.is_valid():
        updated = form.save()
        log_audit_event(
            action='UPDATE',
            model_name='CompanySettings',
            object_id=updated.pk,
            object_repr=updated.company_name,
            notes='Updated company CRM settings.',
            request=request,
        )
        messages.success(request, 'System & company settings saved successfully.')
        return redirect('accounts:settings')

    db_engine = settings.DATABASES['default']['ENGINE']
    is_sqlite = 'sqlite3' in db_engine
    return render(
        request,
        'accounts/settings.html',
        {
            'form': form,
            'is_sqlite': is_sqlite,
            'db_engine': db_engine,
            'active_nav': 'settings',
        },
    )


@permission_check(lambda u: u.can_manage_settings, 'Only Super Admin can download database backups.')
def backup_download_view(request):
    backup_type = request.GET.get('type', 'json')
    timestamp = timezone.localtime().strftime('%Y%m%d_%H%M%S')

    if backup_type == 'sqlite' and 'sqlite3' in settings.DATABASES['default']['ENGINE']:
        db_path = str(settings.DATABASES['default']['NAME'])
        tmp_fd, tmp_path = tempfile.mkstemp(suffix='.sqlite3')
        os.close(tmp_fd)
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(tmp_path)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()

        log_audit_event(
            action='BACKUP',
            model_name='Database',
            object_repr=f'sqlite_backup_{timestamp}.sqlite3',
            notes='Downloaded SQLite database snapshot.',
            request=request,
        )
        with open(tmp_path, 'rb') as fh:
            data = fh.read()
        os.remove(tmp_path)
        resp = HttpResponse(data, content_type='application/x-sqlite3')
        resp['Content-Disposition'] = f'attachment; filename="almuqaddas_crm_backup_{timestamp}.sqlite3"'
        return resp

    # Portable JSON fixture backup (works on both SQLite and PostgreSQL)
    buf = io.StringIO()
    call_command(
        'dumpdata',
        'accounts',
        'packages',
        'hajis',
        'bookings',
        'payments',
        'documents',
        'audit',
        indent=2,
        stdout=buf,
    )
    log_audit_event(
        action='BACKUP',
        model_name='Database',
        object_repr=f'json_backup_{timestamp}.json',
        notes='Downloaded portable JSON database backup.',
        request=request,
    )
    resp = HttpResponse(buf.getvalue(), content_type='application/json; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="almuqaddas_crm_backup_{timestamp}.json"'
    return resp
