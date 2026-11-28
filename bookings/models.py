"""Booking model storing package snapshots, negotiated agreement amounts, and atomic balances."""
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone


class Booking(models.Model):
    """Links a Haji to a Package with historical rate & negotiated agreement amount."""

    ROOM_SHARING_CHOICES = (
        ('Single', 'Single (1 Bed)'),
        ('2 Sharing (Double)', '2 Sharing (Double)'),
        ('3 Sharing (Triple)', '3 Sharing (Triple)'),
        ('4 Sharing (Quad)', '4 Sharing (Quad)'),
        ('5 Sharing (Quint)', '5 Sharing (Quint)'),
        ('Family Suite', 'Family Suite'),
        ('Custom / Sharing', 'Custom / Sharing'),
    )

    STATUS_UNPAID = 'UNPAID'
    STATUS_PARTIALLY_PAID = 'PARTIALLY_PAID'
    STATUS_FULLY_PAID = 'FULLY_PAID'
    STATUS_OVERPAID = 'OVERPAID'

    PAYMENT_STATUS_CHOICES = (
        (STATUS_UNPAID, 'Unpaid'),
        (STATUS_PARTIALLY_PAID, 'Partially Paid'),
        (STATUS_FULLY_PAID, 'Fully Paid'),
        (STATUS_OVERPAID, 'Overpaid'),
    )

    haji = models.ForeignKey(
        'hajis.Haji',
        on_delete=models.CASCADE,
        related_name='bookings',
    )
    package = models.ForeignKey(
        'packages.Package',
        on_delete=models.PROTECT,
        related_name='bookings',
    )
    agent = models.ForeignKey(
        'agents.Agent',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='bookings',
    )
    agent_assigned_at = models.DateTimeField(null=True, blank=True)

    # Historical snapshots so package master rate updates never alter past bookings
    package_name_snapshot = models.CharField(max_length=150, db_index=True)
    package_rate_snapshot = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    agreement_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    room_sharing = models.CharField(
        max_length=50,
        choices=ROOM_SHARING_CHOICES,
        default='4 Sharing (Quad)',
        db_index=True,
    )
    booking_date = models.DateField(default=timezone.localdate, db_index=True)
    booking_remarks = models.TextField(blank=True)

    # Materialized financial totals maintained atomically on every payment/booking mutation
    total_paid = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    pending_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    payment_status = models.CharField(
        max_length=20,
        choices=PAYMENT_STATUS_CHOICES,
        default=STATUS_UNPAID,
        db_index=True,
    )

    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_bookings',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_bookings',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-booking_date', '-id']
        indexes = [
            models.Index(fields=['is_active', 'payment_status']),
            models.Index(fields=['booking_date', 'package_name_snapshot']),
        ]

    def __str__(self):
        return f'{self.haji.display_name} — {self.package_name_snapshot} ({self.room_sharing})'

    def save(self, *args, **kwargs):
        if self.package_id:
            if not self.package_name_snapshot:
                self.package_name_snapshot = self.package.name
            if self.package_rate_snapshot is None:
                self.package_rate_snapshot = self.package.standard_rate
        if not self.pk and self.pending_amount == Decimal('0.00') and self.total_paid == Decimal('0.00'):
            self.pending_amount = self.agreement_amount
            self.payment_status = (
                self.STATUS_FULLY_PAID if self.agreement_amount == Decimal('0.00') else self.STATUS_UNPAID
            )
        super().save(*args, **kwargs)

    def recalculate_financials(self, save=True):
        """Recompute total_paid, pending_amount, and payment_status from successful transactions."""
        paid = self.transactions.filter(status='SUCCESS').aggregate(
            total=Coalesce(Sum('amount'), Decimal('0.00'))
        )['total'] or Decimal('0.00')

        self.total_paid = Decimal(paid).quantize(Decimal('0.01'))
        self.pending_amount = (self.agreement_amount - self.total_paid).quantize(Decimal('0.01'))

        if self.total_paid <= Decimal('0.00') and self.agreement_amount > Decimal('0.00'):
            self.payment_status = self.STATUS_UNPAID
        elif self.total_paid < self.agreement_amount:
            self.payment_status = self.STATUS_PARTIALLY_PAID
        elif self.total_paid == self.agreement_amount:
            self.payment_status = self.STATUS_FULLY_PAID
        else:
            self.payment_status = self.STATUS_OVERPAID

        if save and self.pk:
            self.save(update_fields=['total_paid', 'pending_amount', 'payment_status', 'updated_at'])

    @property
    def pending_receivable(self):
        return max(self.pending_amount, Decimal('0.00'))

    @property
    def overpayment_amount(self):
        return max(-self.pending_amount, Decimal('0.00'))

    @property
    def status_badge_class(self):
        mapping = {
            self.STATUS_UNPAID: 'badge-unpaid',
            self.STATUS_PARTIALLY_PAID: 'badge-partial',
            self.STATUS_FULLY_PAID: 'badge-paid',
            self.STATUS_OVERPAID: 'badge-overpaid',
        }
        return mapping.get(self.payment_status, 'badge-unpaid')
