"""CustomUser (with 6 tenant roles) and White-Label CompanySettings models."""
import os
import uuid
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone
from tenant_core.state import tenant_media_relpath


def brand_upload_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.png'
    return tenant_media_relpath(f'branding/{uuid.uuid4().hex}{ext}')


class CustomUser(AbstractUser):
    """Tenant-scoped CRM user model with strict role-based access control."""

    ROLE_COMPANY_ADMIN = 'COMPANY_ADMIN'
    ROLE_SUPER_ADMIN = 'SUPER_ADMIN'  # Legacy alias treated identically to Company Admin
    ROLE_MANAGER = 'MANAGER'
    ROLE_BOOKING_STAFF = 'BOOKING_STAFF'
    ROLE_ACCOUNTS_STAFF = 'ACCOUNTS_STAFF'
    ROLE_OPERATIONS_STAFF = 'OPERATIONS_STAFF'
    ROLE_READ_ONLY = 'READ_ONLY'

    ROLE_CHOICES = (
        (ROLE_COMPANY_ADMIN, 'Company Admin'),
        (ROLE_SUPER_ADMIN, 'Super Admin'),
        (ROLE_MANAGER, 'Manager'),
        (ROLE_BOOKING_STAFF, 'Booking Staff'),
        (ROLE_ACCOUNTS_STAFF, 'Accounts Staff'),
        (ROLE_OPERATIONS_STAFF, 'Operations Staff'),
        (ROLE_READ_ONLY, 'Read-Only Staff'),
    )

    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default=ROLE_BOOKING_STAFF,
        db_index=True,
    )
    phone = models.CharField(max_length=20, blank=True)
    branch = models.CharField(max_length=100, default='Head Office', blank=True)
    failed_login_attempts = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['first_name', 'username']
        verbose_name = 'CRM User'
        verbose_name_plural = 'CRM Users'

    def __str__(self):
        full = self.get_full_name().strip()
        return f'{full or self.username} ({self.get_role_display()})'

    @property
    def display_name(self):
        return self.get_full_name().strip() or self.username

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > timezone.now())

    # Role convenience helpers
    @property
    def is_company_admin(self):
        return self.is_superuser or self.role in (self.ROLE_COMPANY_ADMIN, self.ROLE_SUPER_ADMIN)

    @property
    def is_super_admin(self):
        return self.is_company_admin

    @property
    def is_manager(self):
        return self.role == self.ROLE_MANAGER

    @property
    def is_booking_staff(self):
        return self.role == self.ROLE_BOOKING_STAFF

    @property
    def is_accounts_staff(self):
        return self.role == self.ROLE_ACCOUNTS_STAFF

    @property
    def is_operations_staff(self):
        return self.role == self.ROLE_OPERATIONS_STAFF

    @property
    def is_read_only(self):
        return self.role == self.ROLE_READ_ONLY

    # Granular permission checks enforced on backend
    @property
    def can_manage_users(self):
        return self.is_company_admin

    @property
    def can_view_audit_logs(self):
        return self.is_company_admin

    @property
    def can_manage_settings(self):
        return self.is_company_admin

    @property
    def can_manage_hajis(self):
        return self.is_company_admin or self.role in (self.ROLE_MANAGER, self.ROLE_BOOKING_STAFF)

    @property
    def can_bulk_import(self):
        return self.can_manage_hajis

    @property
    def can_view_agreements(self):
        return True

    @property
    def can_manage_agreements(self):
        return self.is_company_admin or self.role in (self.ROLE_MANAGER, self.ROLE_BOOKING_STAFF)

    @property
    def can_delete_agreements(self):
        return self.is_company_admin or self.role == self.ROLE_MANAGER

    @property
    def can_share_agreements(self):
        return self.can_manage_agreements or self.can_manage_payments

    @property
    def can_manage_operations(self):
        """Allows updating travel schedules, Aadhaar/PAN verification, vaccination, and welcome kit."""
        return self.is_company_admin or self.role in (
            self.ROLE_MANAGER,
            self.ROLE_BOOKING_STAFF,
            self.ROLE_OPERATIONS_STAFF,
        )

    @property
    def can_delete_hajis(self):
        return self.is_company_admin or self.role == self.ROLE_MANAGER

    @property
    def can_manage_packages(self):
        return self.is_company_admin or self.role == self.ROLE_MANAGER

    @property
    def can_manage_agents(self):
        return self.is_company_admin or self.role == self.ROLE_MANAGER

    @property
    def can_view_agents(self):
        return True

    @property
    def can_assign_inactive_agent(self):
        return self.is_company_admin or self.role == self.ROLE_MANAGER

    @property
    def can_manage_payments(self):
        return self.is_company_admin or self.role in (self.ROLE_MANAGER, self.ROLE_ACCOUNTS_STAFF)

    @property
    def can_reverse_payments(self):
        return self.is_company_admin or self.role in (self.ROLE_MANAGER, self.ROLE_ACCOUNTS_STAFF)

    @property
    def can_view_reports(self):
        return self.is_company_admin or self.role in (self.ROLE_MANAGER, self.ROLE_ACCOUNTS_STAFF)

    @property
    def can_view_sensitive_identity(self):
        return self.is_company_admin or self.role in (self.ROLE_MANAGER, self.ROLE_BOOKING_STAFF)

    @property
    def can_upload_identity_docs(self):
        return self.is_company_admin or self.role in (self.ROLE_MANAGER, self.ROLE_BOOKING_STAFF)

    def can_access_document_type(self, doc_type):
        if self.can_view_sensitive_identity:
            return True
        if self.is_accounts_staff:
            return doc_type in ('PAYMENT_RECEIPT', 'PHOTO', 'AGREEMENT')
        if self.is_operations_staff:
            return doc_type in ('VACCINATION', 'PHOTO', 'VISA', 'FLIGHT_TICKET', 'INSURANCE')
        return False

    @property
    def can_verify_welcome_kit(self):
        return self.is_company_admin or self.role in (
            self.ROLE_MANAGER,
            self.ROLE_BOOKING_STAFF,
            self.ROLE_OPERATIONS_STAFF,
        )

    @property
    def can_view_welcome_kit_reports(self):
        return self.is_company_admin or self.role in (
            self.ROLE_MANAGER,
            self.ROLE_BOOKING_STAFF,
            self.ROLE_OPERATIONS_STAFF,
        )

    @property
    def can_authorize_welcome_kit_exception(self):
        return self.is_company_admin


class CompanySettings(models.Model):
    """White-label company branding, details, invoice/receipt, and system settings per tenant."""

    # A. Company Branding
    company_name = models.CharField(max_length=150, default='Travel Agency CRM')
    short_name = models.CharField(max_length=60, default='Agency CRM', blank=True)
    tagline = models.CharField(max_length=200, default='Pilgrimage & Travel Management Portal', blank=True)
    logo = models.ImageField(upload_to=brand_upload_path, blank=True, null=True)
    favicon = models.ImageField(upload_to=brand_upload_path, blank=True, null=True)
    login_logo = models.ImageField(upload_to=brand_upload_path, blank=True, null=True)
    login_branding_text = models.CharField(max_length=200, default='Authorized Staff Portal', blank=True)
    primary_color = models.CharField(max_length=20, default='#0F3D7A')
    secondary_color = models.CharField(max_length=20, default='#1E293B')
    website = models.URLField(blank=True)

    # B. Company Details
    registered_company_name = models.CharField(max_length=180, blank=True)
    office_address = models.TextField(default='Head Office', blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, default='India', blank=True)
    pin_code = models.CharField(max_length=20, blank=True)
    contact_phone = models.CharField(max_length=50, blank=True)
    alternate_phone = models.CharField(max_length=50, blank=True)
    contact_email = models.EmailField(blank=True)
    official_email = models.EmailField(blank=True)
    support_email = models.EmailField(blank=True)
    gst_or_reg_no = models.CharField(max_length=100, blank=True)
    registration_number = models.CharField(max_length=100, blank=True)

    # C. Document & Invoice Settings
    invoice_logo = models.ImageField(upload_to=brand_upload_path, blank=True, null=True)
    receipt_logo = models.ImageField(upload_to=brand_upload_path, blank=True, null=True)
    invoice_header = models.CharField(max_length=200, default='TAX INVOICE / BOOKING CONFIRMATION', blank=True)
    receipt_header = models.CharField(max_length=200, default='PAYMENT ACKNOWLEDGEMENT RECEIPT', blank=True)
    authorized_company_details = models.TextField(blank=True)
    bank_details = models.TextField(blank=True)
    receipt_footer_note = models.CharField(
        max_length=255,
        default='This is a computer-generated payment acknowledgement.',
        blank=True,
    )
    pdf_branding_note = models.CharField(max_length=255, blank=True)

    # D. System Settings
    default_currency = models.CharField(max_length=10, default='₹')
    date_format = models.CharField(max_length=30, default='d-M-Y')
    time_zone = models.CharField(max_length=60, default='Asia/Kolkata')
    financial_year = models.CharField(max_length=20, default='2026-2027')
    default_country = models.CharField(max_length=100, default='India')
    max_upload_mb = models.PositiveIntegerField(default=5)
    max_bulk_import_rows = models.PositiveIntegerField(default=2000)

    # E. Passport Validation Settings
    passport_strict_validation = models.BooleanField(default=True)
    passport_allow_old_format = models.BooleanField(default=True)
    passport_allow_new_format = models.BooleanField(default=True)
    passport_custom_patterns = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text='Optional comma-separated regex patterns (e.g. ^[A-Z]{2}[0-9]{6}$)',
    )

    # F. Welcome Kit OTP & SMS Settings
    welcome_kit_otp_expiry_minutes = models.PositiveIntegerField(default=5)
    welcome_kit_otp_max_attempts = models.PositiveIntegerField(default=5)
    welcome_kit_otp_resend_cooldown_seconds = models.PositiveIntegerField(default=45)
    welcome_kit_otp_rate_limit_window_minutes = models.PositiveIntegerField(default=60)
    welcome_kit_otp_max_requests_per_window = models.PositiveIntegerField(default=5)
    welcome_kit_sms_sender_id = models.CharField(max_length=20, blank=True, default='')
    welcome_kit_sms_template_id = models.CharField(max_length=100, blank=True, default='')

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Company Settings'
        verbose_name_plural = 'Company Settings'

    def __str__(self):
        return self.company_name

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
