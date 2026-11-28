"""Haji pilgrim model with serial number generation, passport/travel details, soft delete, and privacy masking."""
import os
import uuid
from datetime import timedelta
from django.conf import settings
from django.db import models, transaction
from django.db.models import Max, Q
from django.utils import timezone


def haji_photo_upload_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.jpg'
    return f'photos/{uuid.uuid4().hex}{ext}'


class ActiveHajiManager(models.Manager):
    """Default manager returning only non-deleted Haji records."""

    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class Haji(models.Model):
    """Registered Haji pilgrim with personal and identity details."""

    serial_number = models.PositiveIntegerField(unique=True, editable=False, db_index=True)
    photo = models.ImageField(upload_to=haji_photo_upload_path, blank=True, null=True)
    full_name = models.CharField(max_length=150, db_index=True)
    surname = models.CharField(max_length=100, db_index=True)
    date_of_birth = models.DateField(null=True, blank=True)
    place_of_birth = models.CharField(max_length=150, blank=True)
    contact_number = models.CharField(max_length=20, db_index=True)
    emergency_contact_number = models.CharField(max_length=20, blank=True)
    full_address = models.TextField()

    # Identity & Passport Details
    passport_number = models.CharField(max_length=30, blank=True, db_index=True)
    passport_issue_date = models.DateField(null=True, blank=True)
    passport_issue_place = models.CharField(max_length=150, blank=True)
    passport_expiry_date = models.DateField(null=True, blank=True, db_index=True)
    pan_number = models.CharField(max_length=15, blank=True)
    aadhaar_number = models.CharField(max_length=16, blank=True, db_index=True)

    # Tentative Travel & Flight Information
    departure_place = models.CharField(max_length=150, blank=True, db_index=True)
    arrival_place = models.CharField(max_length=150, blank=True, db_index=True)
    tentative_departure_date = models.DateField(null=True, blank=True, db_index=True)
    tentative_arrival_date = models.DateField(null=True, blank=True, db_index=True)

    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='deleted_hajis',
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_hajis',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_hajis',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ActiveHajiManager()
    all_objects = models.Manager()

    class Meta:
        ordering = ['-serial_number']
        verbose_name = 'Haji'
        verbose_name_plural = 'Hajis'
        indexes = [
            models.Index(fields=['full_name', 'surname']),
            models.Index(fields=['is_deleted', 'serial_number']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['passport_number'],
                condition=Q(is_deleted=False) & ~Q(passport_number=''),
                name='unique_active_haji_passport',
            ),
        ]

    def save(self, *args, **kwargs):
        if self.passport_number:
            self.passport_number = self.passport_number.strip().upper()
        if self.pan_number:
            self.pan_number = self.pan_number.strip().upper()
        if self.aadhaar_number:
            self.aadhaar_number = ''.join(ch for ch in self.aadhaar_number if ch.isdigit())

        if not self.serial_number:
            with transaction.atomic():
                max_sr = Haji.all_objects.aggregate(max_sr=Max('serial_number'))['max_sr'] or 0
                self.serial_number = max_sr + 1
                super().save(*args, **kwargs)
                return
        super().save(*args, **kwargs)

    def __str__(self):
        return f'#{self.serial_number:04d} - {self.display_name}'

    @property
    def display_name(self):
        return f'{self.full_name} {self.surname}'.strip()

    @property
    def initials(self):
        parts = [p for p in [self.full_name, self.surname] if p]
        letters = ''.join(p[0].upper() for p in parts[:2])
        return letters or 'H'

    @property
    def formatted_serial(self):
        return f'HM-{self.serial_number:04d}'

    @staticmethod
    def _mask_value(val, visible=4):
        if not val:
            return '—'
        if len(val) <= visible:
            return 'X' * len(val)
        return ('X' * (len(val) - visible)) + val[-visible:]

    @property
    def masked_passport(self):
        return self._mask_value(self.passport_number, 3)

    @property
    def masked_aadhaar(self):
        return self._mask_value(self.aadhaar_number, 4)

    @property
    def masked_pan(self):
        return self._mask_value(self.pan_number, 4)

    @property
    def passport_status_info(self):
        """Evaluate passport validity and expiry warning windows (expired / 3M / 6M / valid / missing)."""
        today = timezone.localdate()
        if not self.passport_number or not self.passport_expiry_date:
            return {
                'code': 'MISSING',
                'label': 'Incomplete Passport Info',
                'badge_class': 'badge-neutral',
                'is_warning': True,
                'days_remaining': None,
            }
        days_left = (self.passport_expiry_date - today).days
        if days_left < 0:
            return {
                'code': 'EXPIRED',
                'label': f'Expired ({abs(days_left)}d ago)',
                'badge_class': 'badge-unpaid',
                'is_warning': True,
                'days_remaining': days_left,
            }
        if days_left <= 90:
            return {
                'code': 'EXPIRING_3M',
                'label': f'Expiring in {days_left}d (<3M)',
                'badge_class': 'badge-unpaid',
                'is_warning': True,
                'days_remaining': days_left,
            }
        if days_left <= 180:
            return {
                'code': 'EXPIRING_6M',
                'label': f'Expiring in {days_left}d (<6M)',
                'badge_class': 'badge-partial',
                'is_warning': True,
                'days_remaining': days_left,
            }
        return {
            'code': 'VALID',
            'label': 'Valid Passport',
            'badge_class': 'badge-paid',
            'is_warning': False,
            'days_remaining': days_left,
        }

    @property
    def primary_booking(self):
        """Returns the latest active booking without triggering extra queries when prefetched."""
        if hasattr(self, '_prefetched_objects_cache') and 'bookings' in self._prefetched_objects_cache:
            active = [b for b in self._prefetched_objects_cache['bookings'] if b.is_active]
            active.sort(key=lambda b: (b.booking_date, b.id), reverse=True)
            return active[0] if active else None
        return self.bookings.filter(is_active=True).select_related('package').order_by('-booking_date', '-id').first()

    def soft_delete(self, user=None):
        self.is_deleted = True
        self.deleted_at = timezone.now()
        self.deleted_by = user
        self.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by', 'updated_at'])
