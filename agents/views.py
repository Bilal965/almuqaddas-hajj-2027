"""Views for Agent CRUD, Agent Details, Agent Performance Reports, Exports, and JSON lookup."""
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Case, Count, DecimalField, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import permission_check
from agents.forms import AgentForm
from agents.models import Agent
from audit.utils import compute_model_diff, log_audit_event
from bookings.models import Booking
from hajis.models import Haji
from reports.exports import build_excel_response, build_pdf_response
from tenant_core.state import get_current_tenant_slug


@login_required
def agent_list_view(request):
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    export_fmt = request.GET.get('export', '').strip().lower()

    agents = Agent.objects.annotate(
        booking_count=Count(
            'bookings',
            filter=Q(bookings__is_active=True, bookings__haji__is_deleted=False),
            distinct=True,
        ),
        haji_count=Count(
            'bookings__haji_id',
            filter=Q(bookings__is_active=True, bookings__haji__is_deleted=False),
            distinct=True,
        ),
    )

    if q:
        agents = agents.filter(
            Q(agent_id__icontains=q)
            | Q(name__icontains=q)
            | Q(contact_number__icontains=q)
            | Q(agency_name__icontains=q)
            | Q(email__icontains=q)
        )
    if status_filter == 'active':
        agents = agents.filter(is_active=True)
    elif status_filter == 'inactive':
        agents = agents.filter(is_active=False)

    agents = agents.order_by('-is_active', 'name')

    if export_fmt in ('excel', 'pdf'):
        headers = ['Agent ID', 'Name', 'Contact Number', 'Alternate Contact', 'Email', 'Agency Name', 'Status', 'Assigned Hajis']
        rows = [
            [
                a.agent_id,
                a.name,
                a.contact_number,
                a.alternate_contact_number or '—',
                a.email or '—',
                a.agency_name or '—',
                'Active' if a.is_active else 'Inactive',
                a.haji_count,
            ]
            for a in agents
        ]
        slug = get_current_tenant_slug() or 'crm'
        if export_fmt == 'excel':
            return build_excel_response(f'{slug}_agents', 'Agent Directory', headers, rows, request=request)
        return build_pdf_response(f'{slug}_agents', 'Agent Directory', headers, rows, request=request)

    return render(
        request,
        'agents/agent_list.html',
        {
            'agents': agents,
            'q': q,
            'status_filter': status_filter,
            'active_nav': 'agents',
        },
    )


@permission_check(lambda u: u.can_manage_agents, 'You do not have permission to add agents.')
def agent_create_view(request):
    form = AgentForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        agent = form.save(commit=False)
        agent.created_by = request.user
        agent.updated_by = request.user
        agent.save()
        log_audit_event(
            action='CREATE',
            model_name='Agent',
            object_id=agent.pk,
            object_repr=str(agent),
            notes=f'Created agent {agent.agent_id} ({agent.name})',
            request=request,
        )
        messages.success(request, f'Agent {agent.agent_id} — {agent.name} created successfully.')
        return redirect('agents:detail', pk=agent.pk)

    return render(
        request,
        'agents/agent_form.html',
        {'form': form, 'page_title': 'Add New Agent', 'active_nav': 'add_agent'},
    )


@login_required
def agent_detail_view(request, pk):
    agent = get_object_or_404(Agent, pk=pk)
    bookings = (
        Booking.objects.filter(agent=agent, is_active=True, haji__is_deleted=False)
        .select_related('haji', 'package')
        .order_by('-booking_date', '-id')
    )
    agg = bookings.aggregate(
        total_agreed=Coalesce(Sum('agreement_amount'), Decimal('0.00')),
        total_collected=Coalesce(Sum('total_paid'), Decimal('0.00')),
        total_pending=Coalesce(
            Sum(
                Case(
                    When(pending_amount__gt=Decimal('0.00'), then=F('pending_amount')),
                    default=Value(Decimal('0.00')),
                    output_field=DecimalField(max_digits=12, decimal_places=2),
                )
            ),
            Decimal('0.00'),
        ),
    )
    assigned_hajis = Haji.objects.filter(bookings__agent=agent, bookings__is_active=True).distinct().order_by('-serial_number')

    return render(
        request,
        'agents/agent_detail.html',
        {
            'agent': agent,
            'bookings': bookings,
            'assigned_hajis': assigned_hajis,
            'total_bookings': bookings.count(),
            'total_agreed': agg['total_agreed'],
            'total_collected': agg['total_collected'],
            'total_pending': agg['total_pending'],
            'active_nav': 'agents',
        },
    )


@permission_check(lambda u: u.can_manage_agents, 'You do not have permission to edit agents.')
def agent_edit_view(request, pk):
    agent = get_object_or_404(Agent, pk=pk)
    old_data = {
        'name': agent.name,
        'contact_number': agent.contact_number,
        'alternate_contact_number': agent.alternate_contact_number,
        'email': agent.email,
        'address': agent.address,
        'agency_name': agent.agency_name,
        'is_active': agent.is_active,
        'remarks': agent.remarks,
    }
    form = AgentForm(request.POST or None, instance=agent)
    if request.method == 'POST' and form.is_valid():
        updated = form.save(commit=False)
        updated.updated_by = request.user
        updated.save()
        changes = compute_model_diff(updated, old_data, list(old_data.keys()))
        log_audit_event(
            action='UPDATE',
            model_name='Agent',
            object_id=updated.pk,
            object_repr=str(updated),
            changes=changes,
            request=request,
        )
        messages.success(request, f'Agent {updated.agent_id} updated successfully.')
        return redirect('agents:detail', pk=updated.pk)

    return render(
        request,
        'agents/agent_form.html',
        {'form': form, 'agent': agent, 'page_title': f'Edit Agent: {agent.agent_id}', 'active_nav': 'agents'},
    )


@permission_check(lambda u: u.can_manage_agents, 'You do not have permission to activate/deactivate agents.')
@require_POST
def agent_toggle_status_view(request, pk):
    agent = get_object_or_404(Agent, pk=pk)
    old_status = agent.is_active
    agent.is_active = not agent.is_active
    agent.updated_by = request.user
    agent.save(update_fields=['is_active', 'updated_by', 'updated_at'])
    log_audit_event(
        action='UPDATE',
        model_name='Agent',
        object_id=agent.pk,
        object_repr=str(agent),
        changes={'is_active': {'old': old_status, 'new': agent.is_active}},
        notes='Toggled agent active status.',
        request=request,
    )
    state_label = 'activated' if agent.is_active else 'deactivated'
    messages.success(request, f'Agent {agent.agent_id} ({agent.name}) {state_label}. Existing Haji assignments preserved.')
    return redirect('agents:detail', pk=agent.pk)


@login_required
def agent_reports_view(request):
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()
    agent_id_filter = request.GET.get('agent', '').strip()
    export_fmt = request.GET.get('export', '').strip().lower()

    booking_filter = Q(bookings__is_active=True, bookings__haji__is_deleted=False)
    if date_from:
        booking_filter &= Q(bookings__booking_date__gte=date_from)
    if date_to:
        booking_filter &= Q(bookings__booking_date__lte=date_to)

    agents_qs = Agent.objects.all()
    if agent_id_filter and agent_id_filter.isdigit():
        agents_qs = agents_qs.filter(pk=int(agent_id_filter))

    agent_rows = agents_qs.annotate(
        haji_count=Count('bookings__haji_id', filter=booking_filter, distinct=True),
        booking_count=Count('bookings', filter=booking_filter, distinct=True),
        booking_amount=Coalesce(Sum('bookings__agreement_amount', filter=booking_filter), Decimal('0.00')),
        collected_amount=Coalesce(Sum('bookings__total_paid', filter=booking_filter), Decimal('0.00')),
        pending_amount=Coalesce(
            Sum(
                Case(
                    When(
                        booking_filter & Q(bookings__pending_amount__gt=Decimal('0.00')),
                        then=F('bookings__pending_amount'),
                    ),
                    default=Value(Decimal('0.00')),
                    output_field=DecimalField(max_digits=12, decimal_places=2),
                )
            ),
            Decimal('0.00'),
        ),
    ).order_by('-booking_amount', 'name')

    total_active_agents = Agent.objects.filter(is_active=True).count()
    total_inactive_agents = Agent.objects.filter(is_active=False).count()
    total_hajis_registered = Haji.objects.count()

    grand_booking = sum((a.booking_amount for a in agent_rows), Decimal('0.00'))
    grand_collected = sum((a.collected_amount for a in agent_rows), Decimal('0.00'))
    grand_pending = sum((a.pending_amount for a in agent_rows), Decimal('0.00'))
    grand_hajis = sum(a.haji_count for a in agent_rows)

    if export_fmt in ('excel', 'pdf'):
        headers = [
            'Agent ID',
            'Agent Name',
            'Contact Number',
            'Status',
            'Hajis',
            'Bookings',
            'Booking Amount (Rs.)',
            'Collected (Rs.)',
            'Pending (Rs.)',
        ]
        rows = [
            [
                a.agent_id,
                a.name,
                a.contact_number,
                'Active' if a.is_active else 'Inactive',
                a.haji_count,
                a.booking_count,
                a.booking_amount,
                a.collected_amount,
                a.pending_amount,
            ]
            for a in agent_rows
        ]
        summary = ['TOTAL', '', '', '', grand_hajis, '', grand_booking, grand_collected, grand_pending]
        slug = get_current_tenant_slug() or 'crm'
        if export_fmt == 'excel':
            return build_excel_response(
                f'{slug}_agent_performance', 'Agent Performance Report', headers, rows, summary_row=summary, request=request
            )
        return build_pdf_response(
            f'{slug}_agent_performance', 'Agent Performance Report', headers, rows, summary_row=summary, request=request
        )

    return render(
        request,
        'agents/agent_reports.html',
        {
            'agent_rows': agent_rows,
            'all_agents': Agent.objects.order_by('name'),
            'total_active_agents': total_active_agents,
            'total_inactive_agents': total_inactive_agents,
            'total_hajis_registered': total_hajis_registered,
            'grand_hajis': grand_hajis,
            'grand_booking': grand_booking,
            'grand_collected': grand_collected,
            'grand_pending': grand_pending,
            'filters': {'date_from': date_from, 'date_to': date_to, 'agent': agent_id_filter},
            'active_nav': 'agent_reports',
        },
    )


@login_required
def agent_info_json(request, pk):
    """AJAX endpoint returning Agent contact and agency details directly from the Agent DB record."""
    agent = get_object_or_404(Agent, pk=pk)
    return JsonResponse({
        'id': agent.pk,
        'agent_id': agent.agent_id,
        'name': agent.name,
        'contact_number': agent.contact_number,
        'agency_name': agent.agency_name,
        'is_active': agent.is_active,
    })
