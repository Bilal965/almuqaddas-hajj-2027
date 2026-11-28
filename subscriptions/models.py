"""SubscriptionPlan, CompanySubscription, and SubscriptionInvoice models (Master DB)."""
from decimal import Decimal
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class SubscriptionPlan(models.Model):
    """Defines capacity limits, pricing, and module entitlements for tenant agencies."""

    name = models.CharField(max_length=120, unique=True)
    code = models.SlugField(max_length=60, unique=True)
    monthly_price = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    annual_price = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    max_users = models.PositiveIntegerField(default=10)
    max_hajis = models.PositiveIntegerField(default=500)
    storage_limit_mb = models.PositiveIntegerField(default=2048)
    available_modules = models.JSONField(
        default=list,
        blank=True,
        help_text='Enabled module keys: hajis, packages, payments, reports, documents, audit',
    )
    duration_days = models.PositiveIntegerField(default=30)
    trial_days = models.PositiveIntegerField(default=14)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['monthly_price', 'name']

    def __str__(self):
        return f'{self.name} ({self.max_users} Users / {self.max_hajis} Hajis)'


class CompanySubscription(models.Model):
    """Tracks each registered company's active SaaS plan and subscription lifecycle."""

    STATUS_TRIAL = 'TRIAL'
    STATUS_ACTIVE = 'ACTIVE'
    STATUS_EXPIRED = 'EXPIRED'
    STATUS_SUSPENDED = 'SUSPENDED'
    STATUS_CANCELLED = 'CANCELLED'

    STATUS_CHOICES = (
        (STATUS_TRIAL, 'Trial'),
        (STATUS_ACTIVE, 'Active'),
        (STATUS_EXPIRED, 'Expired'),
        (STATUS_SUSPENDED, 'Suspended'),
        (STATUS_CANCELLED, 'Cancelled'),
    )

    CYCLE_TRIAL = 'TRIAL'
    CYCLE_MONTHLY = 'MONTHLY'
    CYCLE_ANNUAL = 'ANNUAL'

    BILLING_CYCLE_CHOICES = (
        (CYCLE_TRIAL, 'Trial'),
        (CYCLE_MONTHLY, 'Monthly'),
        (CYCLE_ANNUAL, 'Annual'),
    )

    company = models.OneToOneField(
        'platform_core.Company',
        on_delete=models.CASCADE,
        related_name='subscription',
    )
    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        related_name='subscriptions',
    )
    billing_cycle = models.CharField(max_length=20, choices=BILLING_CYCLE_CHOICES, default=CYCLE_MONTHLY)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_TRIAL, db_index=True)
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(null=True, blank=True)
    trial_end_date = models.DateField(null=True, blank=True)
    auto_renew = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return f'{self.company.name} — {self.plan.name} ({self.get_status_display()})'


class SubscriptionInvoice(models.Model):
    """Tracks platform billing invoices generated for registered tenant companies."""

    STATUS_PENDING = 'PENDING'
    STATUS_PAID = 'PAID'
    STATUS_VOID = 'VOID'

    STATUS_CHOICES = (
        (STATUS_PENDING, 'Pending'),
        (STATUS_PAID, 'Paid'),
        (STATUS_VOID, 'Void'),
    )

    invoice_number = models.CharField(max_length=40, unique=True)
    company = models.ForeignKey(
        'platform_core.Company',
        on_delete=models.CASCADE,
        related_name='invoices',
    )
    subscription = models.ForeignKey(
        CompanySubscription,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='invoices',
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    billing_date = models.DateField(default=timezone.localdate)
    due_date = models.DateField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-billing_date', '-id']

    def __str__(self):
        return f'{self.invoice_number} — {self.company.name} ({self.amount})'
