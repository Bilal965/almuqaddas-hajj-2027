"""PaymentTransaction and PaymentReceipt models."""
import os
import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import Max, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from tenant_core.state import tenant_media_relpath


def receipt_upload_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.pdf'
    return tenant_media_relpath(f'receipts/{uuid.uuid4().hex}{ext}')


class PaymentTransaction(models.Model):
    """Represents a single financial payment entry linked to a Haji booking."""

    MODE_CASH = 'Cash'
    MODE_BANK_TRANSFER = 'Bank Transfer'
    MODE_UPI = 'UPI'
    MODE_CHEQUE = 'Cheque'
    MODE_OTHER = 'Other'

    MODE_CHOICES = (
        (MODE_CASH, 'Cash'),
        (MODE_BANK_TRANSFER, 'Bank Transfer'),
        (MODE_UPI, 'UPI'),
        (MODE_CHEQUE, 'Cheque'),
        (MODE_OTHER, 'Other'),
    )

    STATUS_SUCCESS = 'SUCCESS'
    STATUS_REVERSED = 'REVERSED'

    STATUS_CHOICES = (
        (STATUS_SUCCESS, 'Completed'),
        (STATUS_REVERSED, 'Reversed'),
    )

    sr_no = models.PositiveIntegerField(unique=True, editable=False, db_index=True)
    booking = models.ForeignKey(
        'bookings.Booking',
        on_delete=models.PROTECT,
        related_name='transactions',
    )
    haji = models.ForeignKey(
        'hajis.Haji',
        on_delete=models.PROTECT,
        related_name='transactions',
    )
    payment_mode = models.CharField(max_length=30, choices=MODE_CHOICES, db_index=True)
    transaction_date = models.DateField(default=timezone.localdate, db_index=True)
    reference_no = models.CharField(
        max_length=100,
        blank=True,
        db_index=True,
        help_text='UTR / Cheque / Transaction Reference Number',
    )
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    remarks = models.TextField(blank=True)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_SUCCESS,
        db_index=True,
    )
    reversal_reason = models.TextField(blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reversed_transactions',
    )
    reversed_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_transactions',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_transactions',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-transaction_date', '-sr_no']
        indexes = [
            models.Index(fields=['status', 'transaction_date']),
            models.Index(fields=['haji', 'status']),
            models.Index(fields=['reference_no']),
        ]

    def save(self, *args, **kwargs):
        if self.reference_no:
            self.reference_no = self.reference_no.strip().upper()
        if not self.haji_id and self.booking_id:
            self.haji_id = self.booking.haji_id

        if not self.sr_no:
            with transaction.atomic():
                max_sr = PaymentTransaction.objects.aggregate(max_sr=Max('sr_no'))['max_sr'] or 0
                self.sr_no = max_sr + 1
                super().save(*args, **kwargs)
                return
        super().save(*args, **kwargs)

    def __str__(self):
        return f'TXN #{self.sr_no} - {self.haji.display_name} - ₹{self.amount}'

    @property
    def is_reversed(self):
        return self.status == self.STATUS_REVERSED


class PaymentReceipt(models.Model):
    """Stores receipt metadata and optional uploaded receipt file for a PaymentTransaction."""

    transaction = models.OneToOneField(
        PaymentTransaction,
        on_delete=models.CASCADE,
        related_name='receipt',
    )
    receipt_number = models.CharField(max_length=40, unique=True, editable=False)
    file = models.FileField(upload_to=receipt_upload_path, blank=True, null=True)
    original_filename = models.CharField(max_length=255, blank=True)
    mime_type = models.CharField(max_length=100, blank=True)
    file_size = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_receipts',
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    # Historical payment breakdown snapshot captured at receipt creation (never altered by future payments)
    snapshot_package_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    snapshot_previous_paid = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    snapshot_current_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    snapshot_total_received = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    snapshot_remaining_balance = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ['-uploaded_at']

    def save(self, *args, **kwargs):
        if not self.receipt_number:
            sr = self.transaction.sr_no if self.transaction_id else 0
            yr = timezone.localdate().year
            self.receipt_number = f'AMT-{yr}-{sr:05d}'
        if self.transaction_id and self.snapshot_current_amount is None:
            txn = self.transaction
            booking = txn.booking
            prior_paid = (
                booking.transactions.filter(status='SUCCESS', sr_no__lt=txn.sr_no)
                .aggregate(total=Coalesce(Sum('amount'), Decimal('0.00')))['total']
                or Decimal('0.00')
            )
            curr = txn.amount if txn.status == 'SUCCESS' else Decimal('0.00')
            tot_rec = (prior_paid + curr).quantize(Decimal('0.01'))
            pkg_amt = booking.agreement_amount
            self.snapshot_package_amount = pkg_amt
            self.snapshot_previous_paid = Decimal(prior_paid).quantize(Decimal('0.01'))
            self.snapshot_current_amount = Decimal(txn.amount).quantize(Decimal('0.01'))
            self.snapshot_total_received = tot_rec
            self.snapshot_remaining_balance = (pkg_amt - tot_rec).quantize(Decimal('0.01'))
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Receipt {self.receipt_number}'
