"""Views for Payment Register, Add/Edit/Reverse Payments, and Official Receipts."""
import io
import os
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from accounts.models import CompanySettings
from accounts.permissions import permission_check
from bookings.models import Booking
from hajis.models import Haji
from hajis.templatetags.crm_filters import format_indian_currency
from packages.models import Package
from payments.forms import (
    PaymentCreateForm,
    PaymentEditForm,
    PaymentReverseForm,
    ReceiptUploadOnlyForm,
)
from payments.models import PaymentReceipt, PaymentTransaction
from payments.services import (
    _sync_receipt_document,
    amount_to_indian_words,
    record_payment,
    reverse_payment,
    update_payment,
)


def get_filtered_payments(request):
    """Shared filter builder used by Payment Register, Print, Excel Export, and PDF Export."""
    q = request.GET.get('q', '').strip()
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()
    haji_id = request.GET.get('haji', '').strip()
    package_id = request.GET.get('package', '').strip()
    payment_mode = request.GET.get('payment_mode', '').strip()
    room_sharing = request.GET.get('room_sharing', '').strip()
    status = request.GET.get('status', '').strip()

    qs = PaymentTransaction.objects.select_related(
        'haji', 'booking', 'booking__package', 'receipt', 'created_by', 'reversed_by'
    ).filter(haji__is_deleted=False)

    if q:
        q_filter = (
            Q(haji__full_name__icontains=q)
            | Q(haji__surname__icontains=q)
            | Q(reference_no__icontains=q)
            | Q(booking__package_name_snapshot__icontains=q)
            | Q(remarks__icontains=q)
        )
        if q.isdigit():
            q_filter |= Q(sr_no=int(q))
        qs = qs.filter(q_filter)

    if date_from:
        qs = qs.filter(transaction_date__gte=date_from)
    if date_to:
        qs = qs.filter(transaction_date__lte=date_to)
    if haji_id:
        qs = qs.filter(haji_id=haji_id)
    if package_id:
        qs = qs.filter(booking__package_id=package_id)
    if payment_mode:
        qs = qs.filter(payment_mode=payment_mode)
    if room_sharing:
        qs = qs.filter(booking__room_sharing=room_sharing)
    if status:
        qs = qs.filter(status=status)

    total_collection = qs.filter(status=PaymentTransaction.STATUS_SUCCESS).aggregate(
        total=Coalesce(Sum('amount'), Decimal('0.00'))
    )['total']

    filters = {
        'q': q,
        'date_from': date_from,
        'date_to': date_to,
        'haji': haji_id,
        'package': package_id,
        'payment_mode': payment_mode,
        'room_sharing': room_sharing,
        'status': status,
    }
    return qs.order_by('-transaction_date', '-sr_no'), total_collection, filters


@login_required
def payment_register_view(request):
    qs, total_collection, filters = get_filtered_payments(request)
    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(
        request,
        'payments/payment_register.html',
        {
            'page_obj': page_obj,
            'total_collection': total_collection,
            'total_count': paginator.count,
            'filters': filters,
            'hajis': Haji.objects.order_by('full_name', 'surname'),
            'packages': Package.objects.order_by('name'),
            'mode_choices': PaymentTransaction.MODE_CHOICES,
            'room_sharing_choices': Booking.ROOM_SHARING_CHOICES,
            'status_choices': PaymentTransaction.STATUS_CHOICES,
            'active_nav': 'payments',
        },
    )


@login_required
def payment_register_print_view(request):
    qs, total_collection, filters = get_filtered_payments(request)
    return render(
        request,
        'payments/payment_register_print.html',
        {
            'transactions': qs,
            'total_collection': total_collection,
            'filters': filters,
        },
    )


@permission_check(lambda u: u.can_manage_payments, 'You do not have permission to record payments.')
def payment_add_view(request):
    preselected_haji = None
    haji_param = request.GET.get('haji')
    if haji_param and haji_param.isdigit():
        preselected_haji = Haji.objects.filter(pk=int(haji_param)).first()

    form = PaymentCreateForm(request.POST or None, request.FILES or None, preselected_haji=preselected_haji)
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        try:
            txn = record_payment(
                booking=cd['booking'],
                payment_mode=cd['payment_mode'],
                transaction_date=cd['transaction_date'],
                amount=cd['amount'],
                user=request.user,
                reference_no=cd.get('reference_no', ''),
                remarks=cd.get('remarks', ''),
                receipt_file=cd.get('receipt_file'),
                receipt_mime=cd.get('receipt_mime'),
                request=request,
            )
            messages.success(
                request,
                f'Payment TXN #{txn.sr_no} ({format_indian_currency(txn.amount)}) recorded for {txn.haji.display_name}.',
            )
            return redirect('hajis:detail', pk=txn.haji_id)
        except ValidationError as exc:
            form.add_error(None, exc.message if hasattr(exc, 'message') else str(exc))

    return render(
        request,
        'payments/payment_form.html',
        {
            'form': form,
            'page_title': 'Add New Payment',
            'is_edit': False,
            'active_nav': 'add_payment',
        },
    )


@permission_check(lambda u: u.can_manage_payments, 'You do not have permission to edit payments.')
def payment_edit_view(request, pk):
    txn = get_object_or_404(
        PaymentTransaction.objects.select_related('haji', 'booking', 'receipt'),
        pk=pk,
    )
    if txn.is_reversed:
        messages.error(request, 'Reversed transactions cannot be edited.')
        return redirect('payments:register')

    initial = {
        'payment_mode': txn.payment_mode,
        'transaction_date': txn.transaction_date,
        'reference_no': txn.reference_no,
        'amount': txn.amount,
        'remarks': txn.remarks,
    }
    form = PaymentEditForm(request.POST or None, request.FILES or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        try:
            update_payment(
                txn=txn,
                payment_mode=cd['payment_mode'],
                transaction_date=cd['transaction_date'],
                amount=cd['amount'],
                user=request.user,
                reference_no=cd.get('reference_no', ''),
                remarks=cd.get('remarks', ''),
                receipt_file=cd.get('receipt_file'),
                receipt_mime=cd.get('receipt_mime'),
                request=request,
            )
            messages.success(request, f'Transaction #{txn.sr_no} updated and booking balance recalculated.')
            return redirect('hajis:detail', pk=txn.haji_id)
        except ValidationError as exc:
            form.add_error(None, exc.message if hasattr(exc, 'message') else str(exc))

    return render(
        request,
        'payments/payment_edit_form.html',
        {
            'form': form,
            'txn': txn,
            'page_title': f'Edit Payment TXN #{txn.sr_no}',
            'active_nav': 'payments',
        },
    )


@permission_check(lambda u: u.can_reverse_payments, 'You do not have permission to reverse transactions.')
def payment_reverse_view(request, pk):
    txn = get_object_or_404(PaymentTransaction.objects.select_related('haji', 'booking'), pk=pk)
    if txn.is_reversed:
        messages.warning(request, 'This transaction is already reversed.')
        return redirect('payments:register')

    form = PaymentReverseForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            reverse_payment(txn, form.cleaned_data['reversal_reason'], request.user, request=request)
            messages.success(
                request,
                f'Transaction #{txn.sr_no} has been reversed and pending balance updated.',
            )
            return redirect('hajis:detail', pk=txn.haji_id)
        except ValidationError as exc:
            form.add_error(None, exc.message if hasattr(exc, 'message') else str(exc))

    return render(
        request,
        'payments/payment_reverse.html',
        {
            'form': form,
            'txn': txn,
            'active_nav': 'payments',
        },
    )


@login_required
def payment_receipt_view(request, pk):
    txn = get_object_or_404(
        PaymentTransaction.objects.select_related('haji', 'booking', 'receipt', 'created_by', 'reversed_by'),
        pk=pk,
    )
    receipt, _ = PaymentReceipt.objects.get_or_create(transaction=txn)
    upload_form = ReceiptUploadOnlyForm()
    return render(
        request,
        'payments/payment_receipt.html',
        {
            'txn': txn,
            'receipt': receipt,
            'amount_words': amount_to_indian_words(txn.amount),
            'upload_form': upload_form,
            'active_nav': 'payments',
        },
    )


@permission_check(lambda u: u.can_manage_payments, 'You do not have permission to upload receipts.')
@require_POST
def payment_receipt_upload_view(request, pk):
    txn = get_object_or_404(PaymentTransaction.objects.select_related('haji'), pk=pk)
    form = ReceiptUploadOnlyForm(request.POST, request.FILES)
    if form.is_valid():
        _sync_receipt_document(
            txn,
            form.cleaned_data['receipt_file'],
            form.cleaned_data.get('receipt_mime'),
            request.user,
        )
        messages.success(request, f'Receipt file attached to TXN #{txn.sr_no}.')
    else:
        for err_list in form.errors.values():
            for err in err_list:
                messages.error(request, err)
    return redirect('payments:receipt', pk=txn.pk)


@login_required
def payment_receipt_file_view(request, pk):
    txn = get_object_or_404(PaymentTransaction.objects.select_related('receipt'), pk=pk)
    receipt = getattr(txn, 'receipt', None)
    if not receipt or not receipt.file or not os.path.exists(receipt.file.path):
        raise Http404('No uploaded receipt file found for this transaction.')
    download = request.GET.get('download') == '1'
    disposition = 'attachment' if download else 'inline'
    safe_name = os.path.basename(receipt.original_filename or f'receipt_{txn.sr_no}.pdf').replace('"', '')
    response = FileResponse(
        open(receipt.file.path, 'rb'),
        content_type=receipt.mime_type or 'application/octet-stream',
    )
    response['Content-Disposition'] = f'{disposition}; filename="{safe_name}"'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
def payment_receipt_pdf_view(request, pk):
    """Generate a clean official PDF payment acknowledgement using ReportLab."""
    txn = get_object_or_404(
        PaymentTransaction.objects.select_related('haji', 'booking', 'receipt'),
        pk=pk,
    )
    receipt, _ = PaymentReceipt.objects.get_or_create(transaction=txn)
    company = CompanySettings.get_solo()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'CompanyTitle',
        parent=styles['Heading1'],
        fontSize=16,
        textColor=colors.HexColor('#0F3D7A'),
        spaceAfter=2,
    )
    sub_style = ParagraphStyle(
        'SubStyle',
        parent=styles['Normal'],
        fontSize=9,
        textColor=colors.HexColor('#475569'),
        spaceAfter=6,
    )
    label_style = ParagraphStyle(
        'LabelStyle',
        parent=styles['Normal'],
        fontSize=9.5,
        textColor=colors.HexColor('#1E293B'),
    )

    elements = [
        Paragraph(company.company_name, title_style),
        Paragraph(company.tagline or '', sub_style),
        Paragraph(f'{company.office_address} | Tel: {company.contact_phone or "—"}', sub_style),
        Spacer(1, 6),
        Paragraph(
            f'<b>{company.receipt_header or "PAYMENT ACKNOWLEDGEMENT RECEIPT"}</b> &nbsp;&nbsp;|&nbsp;&nbsp; Receipt No: <b>{receipt.receipt_number}</b> &nbsp;&nbsp;|&nbsp;&nbsp; TXN SR NO: <b>#{txn.sr_no}</b>',
            label_style,
        ),
        Spacer(1, 10),
    ]

    status_label = 'REVERSED' if txn.is_reversed else 'COMPLETED'
    rows = [
        ['Haji Serial No.', txn.haji.formatted_serial, 'Transaction Date', txn.transaction_date.strftime('%d-%b-%Y')],
        ['Haji Full Name', txn.haji.display_name, 'Payment Mode', txn.payment_mode],
        ['Contact Number', txn.haji.contact_number, 'Reference / UTR No.', txn.reference_no or '—'],
        ['Package Name', txn.booking.package_name_snapshot, 'Room Sharing', txn.booking.room_sharing],
        ['Package Rate', format_indian_currency(txn.booking.package_rate_snapshot).replace('₹', 'Rs. '), 'Agreement Amount', format_indian_currency(txn.booking.agreement_amount).replace('₹', 'Rs. ')],
        ['Amount Received', format_indian_currency(txn.amount).replace('₹', 'Rs. '), 'Transaction Status', status_label],
        ['Total Paid Till Date', format_indian_currency(txn.booking.total_paid).replace('₹', 'Rs. '), 'Remaining Balance', format_indian_currency(txn.booking.pending_amount).replace('₹', 'Rs. ')],
    ]
    tbl = Table(rows, colWidths=[38 * mm, 52 * mm, 38 * mm, 46 * mm])
    tbl.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#F1F5F9')),
        ('BACKGROUND', (2, 0), (2, -1), colors.HexColor('#F1F5F9')),
        ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#0F172A')),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    elements.append(tbl)
    elements.append(Spacer(1, 10))
    elements.append(Paragraph(f'<b>Amount in Words:</b> {amount_to_indian_words(txn.amount)}', label_style))
    if txn.remarks:
        elements.append(Spacer(1, 4))
        elements.append(Paragraph(f'<b>Remarks:</b> {txn.remarks}', label_style))
    if txn.is_reversed:
        elements.append(Spacer(1, 6))
        elements.append(Paragraph(f'<b>REVERSAL REASON:</b> {txn.reversal_reason}', label_style))

    elements.append(Spacer(1, 20))
    elements.append(Paragraph('Authorized Signatory ______________________________', label_style))
    elements.append(Spacer(1, 8))
    elements.append(Paragraph(company.receipt_footer_note, sub_style))

    doc.build(elements)
    buf.seek(0)
    resp = HttpResponse(buf.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{receipt.receipt_number}.pdf"'
    return resp
