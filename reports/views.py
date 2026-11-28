"""Views for Payment Register exports and all 9 financial reports."""
from decimal import Decimal
from django.db.models import Case, Count, DecimalField, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce, TruncMonth
from django.shortcuts import render
from reportlab.lib.units import mm

from accounts.permissions import permission_check
from bookings.models import Booking
from payments.models import PaymentTransaction
from payments.views import get_filtered_payments
from reports.exports import build_excel_response, build_pdf_response


@permission_check(lambda u: u.can_view_reports, 'You do not have permission to export payment registers.')
def export_payment_register_excel(request):
    qs, total_collection, _ = get_filtered_payments(request)
    headers = [
        'SR NO',
        'NAME',
        'SURNAME',
        'PAYMENT',
        'DATE OF TRANSACTION',
        'REFERENCE NO',
        'AMOUNT',
        'PACKAGE',
        'SHARING',
        'RATE',
        'STATUS',
    ]
    rows = [
        [
            t.sr_no,
            t.haji.full_name,
            t.haji.surname,
            t.payment_mode,
            t.transaction_date.strftime('%d-%m-%Y'),
            t.reference_no or '—',
            t.amount,
            t.booking.package_name_snapshot,
            t.booking.room_sharing,
            t.booking.package_rate_snapshot,
            t.get_status_display(),
        ]
        for t in qs
    ]
    summary = ['TOTAL', '', '', '', '', 'Active Collection:', total_collection, '', '', '', '']
    return build_excel_response(
        'almuqaddas_payment_register',
        'Payment Register',
        headers,
        rows,
        summary_row=summary,
        request=request,
    )


@permission_check(lambda u: u.can_view_reports, 'You do not have permission to export payment registers.')
def export_payment_register_pdf(request):
    qs, total_collection, _ = get_filtered_payments(request)
    headers = [
        'SR NO',
        'NAME',
        'SURNAME',
        'PAYMENT',
        'DATE',
        'REFERENCE NO',
        'AMOUNT (Rs.)',
        'PACKAGE',
        'SHARING',
        'RATE (Rs.)',
        'STATUS',
    ]
    rows = [
        [
            t.sr_no,
            t.haji.full_name,
            t.haji.surname,
            t.payment_mode,
            t.transaction_date.strftime('%d-%m-%Y'),
            t.reference_no or '-',
            t.amount,
            t.booking.package_name_snapshot,
            t.booking.room_sharing,
            t.booking.package_rate_snapshot,
            t.get_status_display(),
        ]
        for t in qs
    ]
    summary = ['TOTAL', '', '', '', '', 'Active Total:', total_collection, '', '', '', '']
    widths = [14*mm, 28*mm, 24*mm, 22*mm, 22*mm, 28*mm, 26*mm, 36*mm, 28*mm, 25*mm, 20*mm]
    return build_pdf_response(
        'almuqaddas_payment_register',
        'Payment Register',
        headers,
        rows,
        summary_row=summary,
        col_widths=widths,
        request=request,
    )


def _compute_report_data(report_type, request):
    """Build headers, rows, summary row, and title for any of the 9 financial reports."""
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()
    q = request.GET.get('q', '').strip()
    mode = request.GET.get('payment_mode', '').strip()

    active_txns = PaymentTransaction.objects.filter(
        status=PaymentTransaction.STATUS_SUCCESS,
        haji__is_deleted=False,
    ).select_related('haji', 'booking')
    if date_from:
        active_txns = active_txns.filter(transaction_date__gte=date_from)
    if date_to:
        active_txns = active_txns.filter(transaction_date__lte=date_to)

    active_bookings = Booking.objects.filter(
        is_active=True,
        haji__is_deleted=False,
    ).select_related('haji', 'package').order_by('-haji__serial_number')

    if report_type == 'daily':
        grouped = (
            active_txns.values('transaction_date')
            .annotate(
                txn_count=Count('id'),
                total_amount=Coalesce(Sum('amount'), Decimal('0.00')),
            )
            .order_by('-transaction_date')
        )
        headers = ['Date', 'Transactions', 'Total Collection (₹)']
        rows = [[g['transaction_date'].strftime('%d-%b-%Y'), g['txn_count'], g['total_amount']] for g in grouped]
        grand_total = sum((g['total_amount'] for g in grouped), Decimal('0.00'))
        total_txns = sum(g['txn_count'] for g in grouped)
        summary = ['TOTAL', total_txns, grand_total]
        return 'Daily Collection Report', headers, rows, summary

    if report_type == 'monthly':
        grouped = (
            active_txns.annotate(month=TruncMonth('transaction_date'))
            .values('month')
            .annotate(
                txn_count=Count('id'),
                total_amount=Coalesce(Sum('amount'), Decimal('0.00')),
            )
            .order_by('-month')
        )
        headers = ['Month', 'Transactions', 'Total Collection (₹)']
        rows = [
            [g['month'].strftime('%B %Y') if g['month'] else '—', g['txn_count'], g['total_amount']]
            for g in grouped
        ]
        grand_total = sum((g['total_amount'] for g in grouped), Decimal('0.00'))
        total_txns = sum(g['txn_count'] for g in grouped)
        summary = ['TOTAL', total_txns, grand_total]
        return 'Monthly Collection Report', headers, rows, summary

    if report_type == 'package':
        grouped = (
            active_bookings.values('package_name_snapshot')
            .annotate(
                booking_count=Count('id'),
                agreed=Coalesce(Sum('agreement_amount'), Decimal('0.00')),
                collected=Coalesce(Sum('total_paid'), Decimal('0.00')),
                pending=Coalesce(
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
            .order_by('-collected')
        )
        headers = ['Package Name', 'Bookings', 'Total Agreement (₹)', 'Total Collected (₹)', 'Total Pending (₹)']
        rows = [
            [g['package_name_snapshot'], g['booking_count'], g['agreed'], g['collected'], g['pending']]
            for g in grouped
        ]
        summary = [
            'TOTAL',
            sum(g['booking_count'] for g in grouped),
            sum((g['agreed'] for g in grouped), Decimal('0.00')),
            sum((g['collected'] for g in grouped), Decimal('0.00')),
            sum((g['pending'] for g in grouped), Decimal('0.00')),
        ]
        return 'Package-wise Collection Report', headers, rows, summary

    if report_type == 'reference':
        txns = active_txns.order_by('-transaction_date', '-sr_no')
        if q:
            txns = txns.filter(
                Q(reference_no__icontains=q)
                | Q(haji__full_name__icontains=q)
                | Q(haji__surname__icontains=q)
            )
        if mode:
            txns = txns.filter(payment_mode=mode)
        headers = ['SR NO', 'Date', 'Reference / UTR No', 'Payment Mode', 'Haji Name', 'Package', 'Amount (₹)']
        rows = [
            [
                t.sr_no,
                t.transaction_date.strftime('%d-%b-%Y'),
                t.reference_no or '—',
                t.payment_mode,
                t.haji.display_name,
                t.booking.package_name_snapshot,
                t.amount,
            ]
            for t in txns
        ]
        total = sum((t.amount for t in txns), Decimal('0.00'))
        summary = ['TOTAL', f'{len(rows)} Txns', '', '', '', '', total]
        return 'Transaction Reference Report', headers, rows, summary

    # Haji-wise & Status-filtered booking reports
    status_titles = {
        'haji': ('Haji-wise Collection Report', None),
        'pending': ('Pending Payment Report', [Booking.STATUS_UNPAID, Booking.STATUS_PARTIALLY_PAID]),
        'fully_paid': ('Fully Paid Haji Report', [Booking.STATUS_FULLY_PAID, Booking.STATUS_OVERPAID]),
        'partially_paid': ('Partially Paid Haji Report', [Booking.STATUS_PARTIALLY_PAID]),
        'unpaid': ('Unpaid Haji Report', [Booking.STATUS_UNPAID]),
    }
    title, status_filter = status_titles.get(report_type, ('Haji-wise Collection Report', None))
    if status_filter is not None:
        active_bookings = active_bookings.filter(payment_status__in=status_filter)
    if date_from:
        active_bookings = active_bookings.filter(booking_date__gte=date_from)
    if date_to:
        active_bookings = active_bookings.filter(booking_date__lte=date_to)
    if q:
        active_bookings = active_bookings.filter(
            Q(haji__full_name__icontains=q)
            | Q(haji__surname__icontains=q)
            | Q(haji__contact_number__icontains=q)
        )

    can_sensitive = request.user.can_view_sensitive_identity
    headers = [
        'Serial No',
        'Haji Name',
        'Mobile',
        'City / Country',
        'PIN Code',
        'Passport No',
        'Passport Expiry',
        'Departure',
        'Arrival',
        'Tentative Dep.',
        'Package',
        'Room Sharing',
        'Agreement (₹)',
        'Paid (₹)',
        'Pending (₹)',
        'Status',
    ]
    rows = [
        [
            b.haji.formatted_serial,
            b.haji.display_name,
            b.haji.contact_number,
            f'{b.haji.city or "—"}, {b.haji.country or "—"}' if can_sensitive else 'Restricted',
            (b.haji.pin_code or '—') if can_sensitive else 'Restricted',
            (b.haji.passport_number or '—') if can_sensitive else b.haji.masked_passport,
            b.haji.passport_expiry_date.strftime('%d-%m-%Y') if (can_sensitive and b.haji.passport_expiry_date) else ('Restricted' if not can_sensitive else '—'),
            b.haji.departure_place or '—',
            b.haji.arrival_place or '—',
            b.haji.tentative_departure_date.strftime('%d-%m-%Y') if b.haji.tentative_departure_date else '—',
            b.package_name_snapshot,
            b.room_sharing,
            b.agreement_amount,
            b.total_paid,
            b.pending_amount,
            b.get_payment_status_display(),
        ]
        for b in active_bookings
    ]
    summary = [
        'TOTAL',
        f'{len(rows)} Hajis',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        sum((b.agreement_amount for b in active_bookings), Decimal('0.00')),
        sum((b.total_paid for b in active_bookings), Decimal('0.00')),
        sum((b.pending_amount for b in active_bookings), Decimal('0.00')),
        '',
    ]
    return title, headers, rows, summary


@permission_check(lambda u: u.can_view_reports, 'You do not have permission to view financial reports.')
def reports_hub_view(request):
    report_type = request.GET.get('type', 'daily').strip()
    valid_types = {'daily', 'monthly', 'package', 'haji', 'pending', 'fully_paid', 'partially_paid', 'unpaid', 'reference'}
    if report_type not in valid_types:
        report_type = 'daily'

    export_fmt = request.GET.get('export', '').strip().lower()
    title, headers, rows, summary = _compute_report_data(report_type, request)

    if export_fmt == 'excel':
        return build_excel_response(
            f'almuqaddas_{report_type}_report',
            title,
            headers,
            rows,
            summary_row=summary,
            request=request,
        )
    if export_fmt == 'pdf':
        pdf_headers = [h.replace('₹', 'Rs.') for h in headers]
        return build_pdf_response(
            f'almuqaddas_{report_type}_report',
            title,
            pdf_headers,
            rows,
            summary_row=summary,
            request=request,
        )

    # Identify numeric columns for right-aligned tabular rendering
    decimal_cols = {
        idx for idx, h in enumerate(headers) if '₹' in h
    }

    report_tabs = [
        ('daily', 'Daily Collection', 'today'),
        ('monthly', 'Monthly Collection', 'calendar_month'),
        ('package', 'Package-wise', 'inventory_2'),
        ('haji', 'Haji-wise', 'groups'),
        ('pending', 'Pending Payments', 'pending_actions'),
        ('fully_paid', 'Fully Paid Hajis', 'verified'),
        ('partially_paid', 'Partially Paid', 'timelapse'),
        ('unpaid', 'Unpaid Hajis', 'error_outline'),
        ('reference', 'Transaction Reference', 'receipt_long'),
    ]

    return render(
        request,
        'reports/reports_hub.html',
        {
            'report_type': report_type,
            'report_title': title,
            'headers': headers,
            'rows': rows,
            'summary_row': summary,
            'decimal_cols': decimal_cols,
            'report_tabs': report_tabs,
            'mode_choices': PaymentTransaction.MODE_CHOICES,
            'filters': {
                'date_from': request.GET.get('date_from', ''),
                'date_to': request.GET.get('date_to', ''),
                'q': request.GET.get('q', ''),
                'payment_mode': request.GET.get('payment_mode', ''),
            },
            'active_nav': 'reports',
        },
    )
