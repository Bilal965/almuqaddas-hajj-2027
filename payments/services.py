"""Atomic financial services for payment creation, editing, reversal, and Indian word conversion."""
import os
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.utils import compute_model_diff, log_audit_event
from bookings.models import Booking
from documents.models import HajiDocument
from payments.models import PaymentReceipt, PaymentTransaction


def _validate_unique_reference(reference_no, payment_mode, exclude_pk=None):
    ref = (reference_no or '').strip().upper()
    if not ref:
        return ''
    qs = PaymentTransaction.objects.filter(
        status=PaymentTransaction.STATUS_SUCCESS,
        reference_no__iexact=ref,
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    if qs.exists():
        raise ValidationError(
            f'Reference/UTR number "{ref}" already exists on an active transaction.'
        )
    return ref


def _sync_receipt_document(txn, receipt_file, mime_type, user):
    """Store uploaded receipt file on PaymentReceipt and mirror in HajiDocument vault."""
    if not receipt_file:
        return None
    receipt_file.seek(0)
    receipt, _ = PaymentReceipt.objects.get_or_create(transaction=txn)
    if receipt.file:
        receipt.file.delete(save=False)
    receipt.file = receipt_file
    receipt.original_filename = os.path.basename(receipt_file.name)
    receipt.mime_type = mime_type or 'application/octet-stream'
    receipt.file_size = receipt_file.size
    receipt.uploaded_by = user
    receipt.save()

    # Also register in HajiDocument vault so it appears under Profile -> Documents
    receipt_file.seek(0)
    HajiDocument.objects.create(
        haji=txn.haji,
        document_type=HajiDocument.TYPE_PAYMENT_RECEIPT,
        title=f'Receipt {receipt.receipt_number} (TXN #{txn.sr_no})',
        file=receipt_file,
        original_filename=os.path.basename(receipt_file.name),
        mime_type=mime_type or 'application/octet-stream',
        file_size=receipt_file.size,
        uploaded_by=user,
    )
    return receipt


@transaction.atomic
def record_payment(
    booking,
    payment_mode,
    transaction_date,
    amount,
    user,
    reference_no='',
    remarks='',
    receipt_file=None,
    receipt_mime=None,
    request=None,
):
    """Record a payment transaction atomically and update booking financials."""
    locked_booking = Booking.objects.select_for_update().select_related('haji').get(pk=booking.pk)
    if locked_booking.haji.is_deleted or not locked_booking.is_active:
        raise ValidationError('Cannot record payment against an inactive or deleted booking.')

    amount_dec = Decimal(str(amount)).quantize(Decimal('0.01'))
    if amount_dec <= Decimal('0.00'):
        raise ValidationError('Payment amount must be greater than zero.')

    clean_ref = _validate_unique_reference(reference_no, payment_mode)

    txn = PaymentTransaction.objects.create(
        booking=locked_booking,
        haji=locked_booking.haji,
        payment_mode=payment_mode,
        transaction_date=transaction_date,
        reference_no=clean_ref,
        amount=amount_dec,
        remarks=(remarks or '').strip(),
        status=PaymentTransaction.STATUS_SUCCESS,
        created_by=user,
        updated_by=user,
    )

    receipt = PaymentReceipt.objects.create(transaction=txn, uploaded_by=user)
    if receipt_file:
        _sync_receipt_document(txn, receipt_file, receipt_mime, user)

    locked_booking.recalculate_financials()

    log_audit_event(
        action='PAYMENT_ADD',
        model_name='PaymentTransaction',
        object_id=txn.pk,
        object_repr=f'TXN #{txn.sr_no} ({locked_booking.haji.display_name})',
        user=user,
        changes={
            'amount': {'old': None, 'new': str(txn.amount)},
            'payment_mode': {'old': None, 'new': txn.payment_mode},
            'reference_no': {'old': None, 'new': txn.reference_no},
            'booking_status': {'old': None, 'new': locked_booking.payment_status},
        },
        notes=f'Receipt {receipt.receipt_number}. New pending balance: {locked_booking.pending_amount}',
        request=request,
    )
    return txn


@transaction.atomic
def update_payment(
    txn,
    payment_mode,
    transaction_date,
    amount,
    user,
    reference_no='',
    remarks='',
    receipt_file=None,
    receipt_mime=None,
    request=None,
):
    """Edit an active payment transaction atomically with full field-level audit diff."""
    locked_txn = PaymentTransaction.objects.select_for_update().get(pk=txn.pk)
    if locked_txn.is_reversed:
        raise ValidationError('Reversed transactions cannot be edited.')

    locked_booking = Booking.objects.select_for_update().select_related('haji').get(pk=locked_txn.booking_id)

    amount_dec = Decimal(str(amount)).quantize(Decimal('0.01'))
    if amount_dec <= Decimal('0.00'):
        raise ValidationError('Payment amount must be greater than zero.')

    clean_ref = _validate_unique_reference(reference_no, payment_mode, exclude_pk=locked_txn.pk)

    old_data = {
        'payment_mode': locked_txn.payment_mode,
        'transaction_date': locked_txn.transaction_date,
        'reference_no': locked_txn.reference_no,
        'amount': locked_txn.amount,
        'remarks': locked_txn.remarks,
    }

    locked_txn.payment_mode = payment_mode
    locked_txn.transaction_date = transaction_date
    locked_txn.reference_no = clean_ref
    locked_txn.amount = amount_dec
    locked_txn.remarks = (remarks or '').strip()
    locked_txn.updated_by = user
    locked_txn.save()

    if receipt_file:
        _sync_receipt_document(locked_txn, receipt_file, receipt_mime, user)

    locked_booking.recalculate_financials()

    changes = compute_model_diff(
        locked_txn,
        old_data,
        ['payment_mode', 'transaction_date', 'reference_no', 'amount', 'remarks'],
    )
    log_audit_event(
        action='PAYMENT_EDIT',
        model_name='PaymentTransaction',
        object_id=locked_txn.pk,
        object_repr=f'TXN #{locked_txn.sr_no} ({locked_booking.haji.display_name})',
        user=user,
        changes=changes,
        notes=f'Updated pending balance: {locked_booking.pending_amount}',
        request=request,
    )
    return locked_txn


@transaction.atomic
def reverse_payment(txn, reason, user, request=None):
    """Reverse an erroneous payment transaction without deleting the ledger record."""
    clean_reason = (reason or '').strip()
    if not clean_reason:
        raise ValidationError('A reversal reason is mandatory.')

    locked_txn = PaymentTransaction.objects.select_for_update().get(pk=txn.pk)
    if locked_txn.is_reversed:
        raise ValidationError('This transaction has already been reversed.')

    locked_booking = Booking.objects.select_for_update().select_related('haji').get(pk=locked_txn.booking_id)

    locked_txn.status = PaymentTransaction.STATUS_REVERSED
    locked_txn.reversal_reason = clean_reason
    locked_txn.reversed_by = user
    locked_txn.reversed_at = timezone.now()
    locked_txn.updated_by = user
    locked_txn.save(
        update_fields=[
            'status',
            'reversal_reason',
            'reversed_by',
            'reversed_at',
            'updated_by',
            'updated_at',
        ]
    )

    locked_booking.recalculate_financials()

    log_audit_event(
        action='PAYMENT_REVERSE',
        model_name='PaymentTransaction',
        object_id=locked_txn.pk,
        object_repr=f'TXN #{locked_txn.sr_no} ({locked_booking.haji.display_name})',
        user=user,
        changes={'status': {'old': 'SUCCESS', 'new': 'REVERSED'}},
        notes=f'Reason: {clean_reason}. New pending balance: {locked_booking.pending_amount}',
        request=request,
    )
    return locked_txn


def amount_to_indian_words(amount):
    """Convert a Decimal INR amount into readable Indian currency words."""
    ones = [
        '', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
        'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen',
        'Seventeen', 'Eighteen', 'Nineteen',
    ]
    tens = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']

    def two_digits(n):
        if n < 20:
            return ones[n]
        return (tens[n // 10] + (' ' + ones[n % 10] if n % 10 else '')).strip()

    def convert_int(n):
        if n == 0:
            return 'Zero'
        parts = []
        crore = n // 10000000
        n %= 10000000
        lakh = n // 100000
        n %= 100000
        thousand = n // 1000
        n %= 1000
        hundred = n // 100
        rest = n % 100

        if crore:
            parts.append(f'{convert_int(crore)} Crore')
        if lakh:
            parts.append(f'{two_digits(lakh)} Lakh')
        if thousand:
            parts.append(f'{two_digits(thousand)} Thousand')
        if hundred:
            parts.append(f'{ones[hundred]} Hundred')
        if rest:
            parts.append(two_digits(rest))
        return ' '.join(parts).strip()

    dec = Decimal(str(amount)).quantize(Decimal('0.01'))
    rupees = int(dec)
    paise = int((dec - rupees) * 100)
    words = f'Rupees {convert_int(rupees)}'
    if paise:
        words += f' and {two_digits(paise)} Paise'
    return words + ' Only'
