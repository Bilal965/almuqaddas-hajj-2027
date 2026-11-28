"""Audit log viewer restricted to Super Admin."""
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render
from accounts.permissions import permission_check
from audit.models import AuditLog


@permission_check(lambda u: u.can_view_audit_logs, 'Only Super Admin can view audit logs.')
def audit_log_list_view(request):
    q = request.GET.get('q', '').strip()
    action = request.GET.get('action', '').strip()
    model_name = request.GET.get('model_name', '').strip()
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()

    logs = AuditLog.objects.select_related('user').all()
    if q:
        logs = logs.filter(
            Q(username_snapshot__icontains=q)
            | Q(object_repr__icontains=q)
            | Q(notes__icontains=q)
            | Q(ip_address__icontains=q)
        )
    if action:
        logs = logs.filter(action=action)
    if model_name:
        logs = logs.filter(model_name__iexact=model_name)
    if date_from:
        logs = logs.filter(timestamp__date__gte=date_from)
    if date_to:
        logs = logs.filter(timestamp__date__lte=date_to)

    paginator = Paginator(logs, 30)
    page_obj = paginator.get_page(request.GET.get('page'))

    model_names = (
        AuditLog.objects.values_list('model_name', flat=True).distinct().order_by('model_name')
    )

    return render(
        request,
        'audit/audit_log_list.html',
        {
            'page_obj': page_obj,
            'q': q,
            'action': action,
            'model_name': model_name,
            'date_from': date_from,
            'date_to': date_to,
            'action_choices': AuditLog.ACTION_CHOICES,
            'model_names': model_names,
            'active_nav': 'audit',
        },
    )
