"""CustomUser and CompanySettings models for Al-Muqaddas CRM."""
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class CustomUser(AbstractUser):
    """Enterprise user model with strict role-based access control and lockout tracking."""

    ROLE_SUPER_ADMIN = 'SUPER_ADMIN'
    ROLE_MANAGER = 'MANAGER'
    ROLE_BOOKING_STAFF = 'BOOKING_STAFF'
    ROLE_ACCOUNTS_STAFF = 'ACCOUNTS_STAFF'

    ROLE_CHOICES = (
        (ROLE_SUPER_ADMIN, 'Super Admin'),
        (ROLE_MANAGER, 'Manager'),
        (ROLE_BOOKING_STAFF, 'Booking Staff'),
        (ROLE_ACCOUNTS_STAFF, 'Accounts Staff'),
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
    def is_super_admin(self):
        return self.is_superuser or self.role == self.ROLE_SUPER_ADMIN

    @property
    def is_manager(self):
        return self.role == self.ROLE_MANAGER

    @property
    def is_booking_staff(self):
        return self.role == self.ROLE_BOOKING_STAFF

    @property
    def is_accounts_staff(self):
        return self.role == self.ROLE_ACCOUNTS_STAFF

    # Granular permission checks enforced on backend
    @property
    def can_manage_users(self):
        return self.is_super_admin

    @property
    def can_view_audit_logs(self):
        return self.is_super_admin

    @property
    def can_manage_settings(self):
        return self.is_super_admin

    @property
    def can_manage_hajis(self):
        return self.is_super_admin or self.role in (self.ROLE_MANAGER, self.ROLE_BOOKING_STAFF)

    @property
    def can_delete_hajis(self):
        return self.is_super_admin or self.role == self.ROLE_MANAGER

    @property
    def can_manage_packages(self):
        return self.is_super_admin or self.role == self.ROLE_MANAGER

    @property
    def can_manage_payments(self):
        return self.is_super_admin or self.role in (self.ROLE_MANAGER, self.ROLE_ACCOUNTS_STAFF)

    @property
    def can_reverse_payments(self):
        return self.is_super_admin or self.role in (self.ROLE_MANAGER, self.ROLE_ACCOUNTS_STAFF)

    @property
    def can_view_reports(self):
        return self.is_super_admin or self.role in (self.ROLE_MANAGER, self.ROLE_ACCOUNTS_STAFF)

    @property
    def can_view_sensitive_identity(self):
        """Accounts staff do not need access to raw passport/Aadhaar/PAN numbers or ID docs."""
        return self.is_super_admin or self.role in (self.ROLE_MANAGER, self.ROLE_BOOKING_STAFF)

    @property
    def can_upload_identity_docs(self):
        return self.is_super_admin or self.role in (self.ROLE_MANAGER, self.ROLE_BOOKING_STAFF)

    def can_access_document_type(self, doc_type):
        """Enforce document-level authorization."""
        if self.can_view_sensitive_identity:
            return True
        # Accounts staff can access payment receipts and identification photo only
        if self.is_accounts_staff:
            return doc_type in ('PAYMENT_RECEIPT', 'PHOTO')
        return False


class CompanySettings(models.Model):
    """Singleton configuration for company details printed on receipts and reports."""

    company_name = models.CharField(max_length=150, default='Al-Muqaddas Tours & Travels')
    tagline = models.CharField(
        max_length=200,
        default='Registered with Saudi & Indian Governments • Since 1991',
    )
    office_address = models.TextField(
        default='Head Office, Mumbai, Maharashtra, India',
        blank=True,
    )
    contact_phone = models.CharField(max_length=50, default='+91 22 0000 0000', blank=True)
    contact_email = models.EmailField(default='info@almuqaddastours.com', blank=True)
    gst_or_reg_no = models.CharField(max_length=100, blank=True)
    bank_details = models.TextField(
        blank=True,
        help_text='Optional bank account / UPI details printed on payment acknowledgements.',
    )
    receipt_footer_note = models.CharField(
        max_length=255,
        default='This is a computer-generated payment acknowledgement from Al-Muqaddas Tours & Travels.',
    )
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
