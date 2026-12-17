"""Tenant-isolated models for mobile JWT sessions, push notifications, and idempotent mutations."""
import uuid
from django.conf import settings
from django.db import models


class MobileRefreshToken(models.Model):
    """Stores SHA-256 hashes of mobile refresh tokens inside the active tenant DB."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='mobile_refresh_tokens',
    )
    token_id = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True)
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    device_name = models.CharField(max_length=120, blank=True)
    platform = models.CharField(max_length=20, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user.username} ({self.platform or "mobile"})'


class DevicePushToken(models.Model):
    """Expo Push Token registration scoped to a tenant user & device."""

    PLATFORM_IOS = 'ios'
    PLATFORM_ANDROID = 'android'
    PLATFORM_WEB = 'web'
    PLATFORM_CHOICES = (
        (PLATFORM_IOS, 'iOS'),
        (PLATFORM_ANDROID, 'Android'),
        (PLATFORM_WEB, 'Web'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='push_tokens',
    )
    expo_push_token = models.CharField(max_length=255, unique=True, db_index=True)
    platform = models.CharField(max_length=20, choices=PLATFORM_CHOICES, default=PLATFORM_ANDROID)
    device_name = models.CharField(max_length=120, blank=True)
    app_version = models.CharField(max_length=32, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-last_seen_at']

    def __str__(self):
        return f'{self.user.username} -> {self.platform}'


class NotificationPreference(models.Model):
    """Per-user push notification preferences inside a tenant database."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notification_preference',
    )
    push_enabled = models.BooleanField(default=True)
    haji_updates = models.BooleanField(default=True)
    payment_alerts = models.BooleanField(default=True)
    document_expiry_alerts = models.BooleanField(default=True)
    welcome_kit_alerts = models.BooleanField(default=True)
    agreement_alerts = models.BooleanField(default=True)
    departure_alerts = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Preferences for {self.user.username}'

    @classmethod
    def get_for_user(cls, user):
        pref, _ = cls.objects.get_or_create(user=user)
        return pref


class MobileNotification(models.Model):
    """Role-filtered, tenant-isolated notifications with deep-link metadata."""

    EVENT_HAJI_ASSIGNED = 'HAJI_ASSIGNED'
    EVENT_PAYMENT_RECEIVED = 'PAYMENT_RECEIVED'
    EVENT_PAYMENT_PENDING = 'PAYMENT_PENDING'
    EVENT_UPCOMING_DEPARTURE = 'UPCOMING_DEPARTURE'
    EVENT_PASSPORT_EXPIRY = 'PASSPORT_EXPIRY'
    EVENT_VISA_EXPIRY = 'VISA_EXPIRY'
    EVENT_INSURANCE_EXPIRY = 'INSURANCE_EXPIRY'
    EVENT_AGREEMENT_UPLOADED = 'AGREEMENT_UPLOADED'
    EVENT_WELCOME_KIT_DELIVERED = 'WELCOME_KIT_DELIVERED'
    EVENT_SYSTEM = 'SYSTEM'

    EVENT_CHOICES = (
        (EVENT_HAJI_ASSIGNED, 'New Haji Assigned'),
        (EVENT_PAYMENT_RECEIVED, 'Payment Received'),
        (EVENT_PAYMENT_PENDING, 'Pending Payment Reminder'),
        (EVENT_UPCOMING_DEPARTURE, 'Upcoming Departure'),
        (EVENT_PASSPORT_EXPIRY, 'Passport Expiry Alert'),
        (EVENT_VISA_EXPIRY, 'Visa Expiry Alert'),
        (EVENT_INSURANCE_EXPIRY, 'Insurance Expiry Alert'),
        (EVENT_AGREEMENT_UPLOADED, 'Agreement Uploaded'),
        (EVENT_WELCOME_KIT_DELIVERED, 'Welcome Kit Delivered'),
        (EVENT_SYSTEM, 'System Notification'),
    )

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='mobile_notifications',
    )
    event_type = models.CharField(max_length=40, choices=EVENT_CHOICES, default=EVENT_SYSTEM, db_index=True)
    title = models.CharField(max_length=160)
    body = models.CharField(max_length=500)
    deep_link = models.CharField(max_length=255, blank=True)
    haji_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    resource_type = models.CharField(max_length=40, blank=True)
    resource_id = models.PositiveIntegerField(null=True, blank=True)
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    pushed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.recipient.username}: {self.title}'


class IdempotencyRecord(models.Model):
    """Prevents duplicate mutations (e.g. double-tapped mobile payments) on retries."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='api_idempotency_records',
    )
    key = models.CharField(max_length=120, db_index=True)
    endpoint = models.CharField(max_length=180, db_index=True)
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField(default=200)
    response_body = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'key', 'endpoint')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.endpoint} [{self.key}]'
