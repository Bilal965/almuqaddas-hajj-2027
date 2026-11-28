"""Views for managing Hajj/Umrah travel packages."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import permission_check
from audit.utils import compute_model_diff, log_audit_event
from packages.forms import PackageForm
from packages.models import Package


@login_required
def package_list_view(request):
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()

    packages = Package.objects.annotate(
        booking_count=Count('bookings', filter=Q(bookings__is_active=True, bookings__haji__is_deleted=False))
    )
    if q:
        packages = packages.filter(Q(name__icontains=q) | Q(category__icontains=q) | Q(duration__icontains=q))
    if status_filter == 'active':
        packages = packages.filter(is_active=True)
    elif status_filter == 'inactive':
        packages = packages.filter(is_active=False)

    return render(
        request,
        'packages/package_list.html',
        {
            'packages': packages,
            'q': q,
            'status_filter': status_filter,
            'active_nav': 'packages',
        },
    )


@permission_check(lambda u: u.can_manage_packages, 'Only Super Admin or Manager can add packages.')
def package_create_view(request):
    form = PackageForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        pkg = form.save(commit=False)
        pkg.created_by = request.user
        pkg.save()
        log_audit_event(
            action='CREATE',
            model_name='Package',
            object_id=pkg.pk,
            object_repr=pkg.name,
            notes=f'Standard Rate: {pkg.standard_rate}',
            request=request,
        )
        messages.success(request, f'Package "{pkg.name}" created successfully.')
        return redirect('packages:list')
    return render(
        request,
        'packages/package_form.html',
        {'form': form, 'page_title': 'Add Travel Package', 'active_nav': 'packages'},
    )


@permission_check(lambda u: u.can_manage_packages, 'Only Super Admin or Manager can edit packages.')
def package_edit_view(request, pk):
    pkg = get_object_or_404(Package, pk=pk)
    old_data = {
        'name': pkg.name,
        'category': pkg.category,
        'duration': pkg.duration,
        'standard_rate': pkg.standard_rate,
        'description': pkg.description,
        'is_active': pkg.is_active,
    }
    form = PackageForm(request.POST or None, instance=pkg)
    if request.method == 'POST' and form.is_valid():
        updated = form.save()
        changes = compute_model_diff(
            updated,
            old_data,
            ['name', 'category', 'duration', 'standard_rate', 'description', 'is_active'],
        )
        log_audit_event(
            action='UPDATE',
            model_name='Package',
            object_id=updated.pk,
            object_repr=updated.name,
            changes=changes,
            notes='Existing booking snapshots remain unchanged.',
            request=request,
        )
        messages.success(
            request,
            f'Package "{updated.name}" updated. Existing historical Haji bookings remain unaffected.',
        )
        return redirect('packages:list')
    return render(
        request,
        'packages/package_form.html',
        {'form': form, 'package': pkg, 'page_title': f'Edit Package: {pkg.name}', 'active_nav': 'packages'},
    )


@permission_check(lambda u: u.can_manage_packages, 'Only Super Admin or Manager can toggle package status.')
@require_POST
def package_toggle_status_view(request, pk):
    pkg = get_object_or_404(Package, pk=pk)
    old_status = pkg.is_active
    pkg.is_active = not pkg.is_active
    pkg.save(update_fields=['is_active', 'updated_at'])
    log_audit_event(
        action='UPDATE',
        model_name='Package',
        object_id=pkg.pk,
        object_repr=pkg.name,
        changes={'is_active': {'old': old_status, 'new': pkg.is_active}},
        request=request,
    )
    state_label = 'activated' if pkg.is_active else 'deactivated'
    messages.success(request, f'Package "{pkg.name}" has been {state_label}.')
    return redirect('packages:list')


@login_required
def package_detail_json(request, pk):
    """AJAX endpoint returning standard rate & metadata for auto-filling booking forms."""
    pkg = get_object_or_404(Package, pk=pk)
    return JsonResponse({
        'id': pkg.pk,
        'name': pkg.name,
        'category': pkg.get_category_display(),
        'duration': pkg.duration,
        'standard_rate': str(pkg.standard_rate),
        'is_active': pkg.is_active,
    })
