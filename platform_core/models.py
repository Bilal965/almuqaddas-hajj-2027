"""Master database models: PlatformAdmin, Company, TenantDatabaseConfig, TenantDomain, Logs, Settings, Backups."""
import re
from django.contrib.auth.hashers import check_password, make_password
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone


slug_validator = RegexValidator(
    regex=r'^[a-z0-9_]{2,40}$',
    message='Identifier must contain 2-40 lowercase letters, digits, or underscores only.',
)
db_identifier_validator = RegexValidator(
    regex=r'^tenant_[a-z0-9_]{2,48}$',
    message='Database identifier must start with "tenant_" and use lowercase letters, digits, or underscores.',
)


class PlatformAdmin(models.Model):
    """Independent platform super administrator stored exclusively in the Master DB."""

    username = models.CharField(max_length=150, unique=True, db_index=True)
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=150)
    password = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)
    is_super_platform_admin = models.BooleanField(default=True)
    failed_login_attempts = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    last_login = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['username']

    def __str__(self):
        return f'{self.full_name or self.username} (Platform Admin)'

    def set_password(self, raw_password):
        self.password = make_password(raw_password)

    def check_password(self, raw_password):
        return check_password(raw_password, self.password)

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > timezone.now())


class Company(models.Model):
    """Registered travel agency tenant in the multi-company SaaS platform."""

    STATUS_PENDING = 'PENDING'
    STATUS_ACTIVE = 'ACTIVE'
    STATUS_SUSPENDED = 'SUSPENDED'
    STATUS_INACTIVE = 'INACTIVE'

    STATUS_CHOICES = (
        (STATUS_PENDING, 'Pending Provisioning'),
        (STATUS_ACTIVE, 'Active'),
        (STATUS_SUSPENDED, 'Suspended'),
        (STATUS_INACTIVE, 'Deactivated'),
    )

    PROVISION_PENDING = 'PENDING'
    PROVISION_RUNNING = 'PROVISIONING'
    PROVISION_READY = 'READY'
    PROVISION_FAILED = 'FAILED'

    PROVISION_STATUS_CHOICES = (
        (PROVISION_PENDING, 'Pending'),
        (PROVISION_RUNNING, 'Provisioning'),
        (PROVISION_READY, 'Provisioned & Ready'),
        (PROVISION_FAILED, 'Failed'),
    )

    name = models.CharField(max_length=150)
    short_name = models.CharField(max_length=60, blank=True)
    slug = models.CharField(max_length=40, unique=True, validators=[slug_validator], db_index=True)
    subdomain = models.CharField(max_length=60, unique=True, db_index=True)
    website = models.URLField(blank=True)
    official_email = models.EmailField()
    phone = models.CharField(max_length=30, blank=True)
    country = models.CharField(max_length=100, default='India')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    provisioning_status = models.CharField(
        max_length=20,
        choices=PROVISION_STATUS_CHOICES,
        default=PROVISION_PENDING,
        db_index=True,
    )
    provisioning_error = models.TextField(blank=True)

    created_by = models.ForeignKey(
        PlatformAdmin,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_companies',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Companies'

    def __str__(self):
        return f'{self.name} ({self.slug})'

    def save(self, *args, **kwargs):
        self.slug = re.sub(r'[^a-z0-9_]', '_', (self.slug or '').strip().lower()).strip('_')
        self.subdomain = re.sub(r'[^a-z0-9-]', '-', (self.subdomain or self.slug).strip().lower()).strip('-')
        super().save(*args, **kwargs)


class TenantDatabaseConfig(models.Model):
    """Trusted connection metadata for an isolated company database (credentials encrypted)."""

    ENGINE_POSTGRESQL = 'postgresql'
    ENGINE_SQLITE = 'sqlite'

    ENGINE_CHOICES = (
        (ENGINE_POSTGRESQL, 'PostgreSQL'),
        (ENGINE_SQLITE, 'SQLite (Local Development)'),
    )

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='db_config')
    db_alias = models.CharField(max_length=64, unique=True, validators=[db_identifier_validator])
    db_engine = models.CharField(max_length=20, choices=ENGINE_CHOICES, default=ENGINE_SQLITE)
    db_name = models.CharField(max_length=64, unique=True, validators=[db_identifier_validator])
    db_host = models.CharField(max_length=150, default='127.0.0.1', blank=True)
    db_port = models.CharField(max_length=10, default='5432', blank=True)
    db_user = models.CharField(max_length=100, blank=True)
    encrypted_password = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['db_alias']

    def __str__(self):
        return f'{self.db_alias} ({self.db_engine})'


class TenantDomain(models.Model):
    """Maps verified subdomains and custom domains uniquely to a single Company."""

    TYPE_SUBDOMAIN = 'SUBDOMAIN'
    TYPE_CUSTOM = 'CUSTOM'

    TYPE_CHOICES = (
        (TYPE_SUBDOMAIN, 'Platform Subdomain'),
        (TYPE_CUSTOM, 'Custom Domain'),
    )

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='domains')
    domain = models.CharField(max_length=253, unique=True, db_index=True)
    domain_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default=TYPE_SUBDOMAIN)
    is_primary = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    verification_token = models.CharField(max_length=64, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_primary', 'domain']

    def save(self, *args, **kwargs):
        self.domain = (self.domain or '').strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.domain} -> {self.company.slug}'


class ProvisioningLog(models.Model):
    """Detailed step-by-step audit trail of company database provisioning."""

    STATUS_INFO = 'INFO'
    STATUS_SUCCESS = 'SUCCESS'
    STATUS_ERROR = 'ERROR'

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='provisioning_logs')
    step = models.CharField(max_length=100)
    status = models.CharField(max_length=20, default=STATUS_INFO)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'[{self.company.slug}] {self.step}: {self.status}'


class GlobalPlatformSettings(models.Model):
    """Singleton platform-level configuration."""

    platform_name = models.CharField(max_length=150, default='Al-Muqaddas SaaS Platform')
    platform_domain = models.CharField(max_length=150, default='localhost')
    default_trial_days = models.PositiveIntegerField(default=14)
    support_email = models.EmailField(default='support@platformdomain.com')
    allow_custom_domains = models.BooleanField(default=True)
    enforce_https = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.platform_name

    @classmethod
    def get_solo(cls):
        from django.conf import settings

        default_domain = (getattr(settings, 'PLATFORM_DOMAIN', '') or 'localhost').strip().lower()
        default_name = getattr(settings, 'PLATFORM_NAME', 'Al-Muqaddas SaaS Platform')
        obj, _ = cls.objects.get_or_create(
            pk=1,
            defaults={'platform_domain': default_domain, 'platform_name': default_name},
        )
        return obj


class PlatformAuditLog(models.Model):
    """Platform-level audit log stored in Master DB."""

    admin = models.ForeignKey(PlatformAdmin, on_delete=models.SET_NULL, null=True, blank=True)
    admin_username = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=50, db_index=True)
    target_type = models.CharField(max_length=80, db_index=True)
    target_id = models.CharField(max_length=64, blank=True)
    target_repr = models.CharField(max_length=255, blank=True)
    details = models.TextField(blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-timestamp']


class PlatformBackupRecord(models.Model):
    """Tracks database backups taken per tenant company."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='backups')
    backup_type = models.CharField(max_length=20, default='JSON')
    file_path = models.CharField(max_length=500)
    file_size = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, default='SUCCESS')
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(PlatformAdmin, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
