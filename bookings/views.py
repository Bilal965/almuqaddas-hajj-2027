"""Booking views and JSON lookup APIs."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin

from accounts.permissions import permission_check
from audit.utils import compute_model_diff, log_audit_event
from bookings.forms import BookingForm
from bookings.models import Booking
from hajis.models import Haji


@permission_check(lambda u: u.can_manage_hajis, 'You do not have permission to create bookings.')
def booking_create_view(request, haji_id):
    haji = get_object_or_404(Haji, pk=haji_id)
    form = BookingForm(request.POST or None, user=request.user)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            booking = form.save(commit=False)
            booking.haji = haji
            booking.package_name_snapshot = booking.package.name
            if booking.package_rate_snapshot is None:
                booking.package_rate_snapshot = booking.package.standard_rate
            if booking.agent_id:
                booking.agent_assigned_at = timezone.now()
            booking.created_by = request.user
            booking.updated_by = request.user
            booking.save()
            booking.recalculate_financials()

        log_audit_event(
            action='CREATE',
            model_name='Booking',
            object_id=booking.pk,
            object_repr=str(booking),
            notes=(
                f'Agent: {booking.agent.name if booking.agent_id else "None"}, '
                f'Agreement: {booking.agreement_amount}, Sharing: {booking.room_sharing}'
            ),
            request=request,
        )
        messages.success(request, f'New package booking added for {haji.display_name}.')
        return redirect('hajis:detail', pk=haji.pk)

    return render(
        request,
        'bookings/booking_form.html',
        {
            'form': form,
            'haji': haji,
            'page_title': f'Add Booking for {haji.display_name}',
            'active_nav': 'hajis',
        },
    )


@permission_check(lambda u: u.can_manage_hajis, 'You do not have permission to edit bookings.')
def booking_edit_view(request, pk):
    booking = get_object_or_404(Booking.objects.select_related('haji', 'package', 'agent'), pk=pk)
    old_agent_id = booking.agent_id
    old_data = {
        'agent': str(booking.agent) if booking.agent_id else '',
        'package_name_snapshot': booking.package_name_snapshot,
        'package_rate_snapshot': booking.package_rate_snapshot,
        'agreement_amount': booking.agreement_amount,
        'room_sharing': booking.room_sharing,
        'booking_date': booking.booking_date,
        'booking_remarks': booking.booking_remarks,
    }
    form = BookingForm(request.POST or None, instance=booking, user=request.user)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            locked = Booking.objects.select_for_update().get(pk=booking.pk)
            updated = form.save(commit=False)
            updated.package_name_snapshot = updated.package.name
            if updated.agent_id and updated.agent_id != old_agent_id:
                updated.agent_assigned_at = timezone.now()
            updated.updated_by = request.user
            updated.save()
            updated.recalculate_financials()

        changes = compute_model_diff(
            updated,
            old_data,
            [
                'package_name_snapshot',
                'package_rate_snapshot',
                'agreement_amount',
                'room_sharing',
                'booking_date',
                'booking_remarks',
            ],
        )
        new_agent_repr = str(updated.agent) if updated.agent_id else ''
        if old_data['agent'] != new_agent_repr:
            changes['agent'] = {'from': old_data['agent'], 'to': new_agent_repr}
        log_audit_event(
            action='UPDATE',
            model_name='Booking',
            object_id=updated.pk,
            object_repr=str(updated),
            changes=changes,
            request=request,
        )
        messages.success(request, 'Booking details updated and financial balance recalculated.')
        return redirect('hajis:detail', pk=booking.haji_id)

    return render(
        request,
        'bookings/booking_form.html',
        {
            'form': form,
            'haji': booking.haji,
            'booking': booking,
            'page_title': f'Edit Booking — {booking.haji.display_name}',
            'active_nav': 'hajis',
        },
    )


@login_required
def haji_booking_info_json(request, haji_id):
    """AJAX endpoint used by Add Payment form to populate Haji, Package, Sharing, Rate, and Balances."""
    haji = get_object_or_404(Haji, pk=haji_id)
    bookings = (
        haji.bookings.filter(is_active=True)
        .select_related('package')
        .order_by('-booking_date', '-id')
    )
    booking_list = [
        {
            'id': b.pk,
            'package_name': b.package_name_snapshot,
            'room_sharing': b.room_sharing,
            'package_rate': str(b.package_rate_snapshot),
            'agreement_amount': str(b.agreement_amount),
            'total_paid': str(b.total_paid),
            'pending_amount': str(b.pending_amount),
            'payment_status': b.get_payment_status_display(),
            'booking_date': b.booking_date.isoformat(),
        }
        for b in bookings
    ]
    return JsonResponse({
        'haji_id': haji.pk,
        'serial_number': haji.formatted_serial,
        'full_name': haji.full_name,
        'surname': haji.surname,
        'bookings': booking_list,
    })


@login_required
@xframe_options_sameorigin
def booking_confirmation_pdf_view(request, pk):
    """Generate official Booking Confirmation PDF using shared branded ReportLab builder."""
    booking = get_object_or_404(
        Booking.objects.select_related('haji', 'package', 'agent'),
        pk=pk,
        haji__is_deleted=False,
    )
    from reports.pdf_documents import build_booking_confirmation_pdf_bytes

    pdf_bytes = build_booking_confirmation_pdf_bytes(booking, request.user)
    disposition = 'attachment' if request.GET.get('download') == '1' else 'inline'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'{disposition}; filename="BKG-{booking.pk:05d}_Confirmation.pdf"'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp
