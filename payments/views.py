"""Views for Payment Register, Add/Edit/Reverse Payments, and Official Receipts."""
import io
import os
import re
from decimal import Decimal
from urllib.parse import quote
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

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
    if receipt.snapshot_current_amount is None:
        receipt.save()

    from agreements.forms import AgreementShareEmailForm
    from agreements.services import default_receipt_email_body
    from reports.pdf_documents import get_receipt_breakdown

    breakdown = get_receipt_breakdown(txn, receipt)
    upload_form = ReceiptUploadOnlyForm()
    email_form = AgreementShareEmailForm(initial={
        'recipient_email': txn.haji.email or '',
        'subject': f'Payment Receipt {receipt.receipt_number} – Al Muqaddas Tours & Travels',
        'message_body': default_receipt_email_body(txn, receipt),
    })

    wa_digits = re.sub(r'\D', '', txn.haji.normalized_contact or txn.haji.contact_number or '')
    wa_text = (
        f'Assalamu Alaikum {txn.haji.display_name},%0A'
        f'Official Payment Receipt: *{receipt.receipt_number}*%0A'
        f'Date: {txn.transaction_date.strftime("%d-%b-%Y")}%0A'
        f'Package: {txn.booking.package_name_snapshot}%0A'
        f'Current Payment: {format_indian_currency(breakdown["current_payment"])}%0A'
        f'Total Received: {format_indian_currency(breakdown["total_received"])}%0A'
        f'Remaining Balance: {format_indian_currency(breakdown["remaining_balance"])}'
    )
    whatsapp_url = f'https://wa.me/{wa_digits}?text={wa_text}' if wa_digits else f'https://wa.me/?text={wa_text}'

    return render(
        request,
        'payments/payment_receipt.html',
        {
            'txn': txn,
            'receipt': receipt,
            'breakdown': breakdown,
            'amount_words': amount_to_indian_words(txn.amount),
            'upload_form': upload_form,
            'email_form': email_form,
            'whatsapp_url': whatsapp_url,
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
@xframe_options_sameorigin
def payment_receipt_pdf_view(request, pk):
    """Generate an official branded PDF payment receipt with immutable historical payment breakdown."""
    txn = get_object_or_404(
        PaymentTransaction.objects.select_related('haji', 'booking', 'receipt', 'created_by'),
        pk=pk,
    )
    receipt, _ = PaymentReceipt.objects.get_or_create(transaction=txn)
    if receipt.snapshot_current_amount is None:
        receipt.save()

    from reports.pdf_documents import build_payment_receipt_pdf_bytes

    pdf_bytes = build_payment_receipt_pdf_bytes(txn, receipt)
    disposition = 'attachment' if request.GET.get('download') == '1' else 'inline'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'{disposition}; filename="{receipt.receipt_number}.pdf"'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


@login_required
def payment_receipt_preview_view(request, pk):
    txn = get_object_or_404(PaymentTransaction.objects.select_related('haji', 'receipt'), pk=pk)
    receipt, _ = PaymentReceipt.objects.get_or_create(transaction=txn)
    pdf_url = reverse('payments:receipt_pdf', kwargs={'pk': txn.pk})
    return render(
        request,
        'shared/pdf_viewer.html',
        {
            'doc_title': f'Official Payment Receipt — {receipt.receipt_number}',
            'doc_subtitle': f'{txn.haji.display_name} ({txn.haji.formatted_serial}) | TXN #{txn.sr_no}',
            'pdf_url': pdf_url,
            'download_url': f'{pdf_url}?download=1',
            'back_url': reverse('payments:receipt', kwargs={'pk': txn.pk}),
            'active_nav': 'payments',
        },
    )


@permission_check(lambda u: u.can_share_agreements, 'You do not have permission to share payment receipts via email.')
@require_POST
def payment_receipt_email_view(request, pk):
    txn = get_object_or_404(
        PaymentTransaction.objects.select_related('haji', 'booking', 'receipt', 'created_by'),
        pk=pk,
    )
    receipt, _ = PaymentReceipt.objects.get_or_create(transaction=txn)
    if receipt.snapshot_current_amount is None:
        receipt.save()

    from agreements.forms import AgreementShareEmailForm
    from agreements.models import ModelAgreementEmailLog
    from agreements.services import send_receipt_email
    from reports.pdf_documents import build_payment_receipt_pdf_bytes

    form = AgreementShareEmailForm(request.POST)
    if form.is_valid():
        cd = form.cleaned_data
        pdf_bytes = build_payment_receipt_pdf_bytes(txn, receipt)
        log_entry = send_receipt_email(
            txn=txn,
            receipt=receipt,
            pdf_bytes=pdf_bytes,
            recipient_email=cd['recipient_email'],
            cc_list=cd['cc_emails'],
            subject=cd['subject'],
            message_body=cd['message_body'],
            user=request.user,
            request=request,
        )
        if log_entry.status == ModelAgreementEmailLog.STATUS_SENT:
            messages.success(request, f'Receipt {receipt.receipt_number} emailed successfully to {cd["recipient_email"]}.')
        else:
            messages.error(request, f'Receipt email failed: {log_entry.failure_reason}')
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect('payments:receipt', pk=txn.pk)
