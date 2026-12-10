"""Haji pilgrim model with serial number generation, passport/travel details, soft delete, and privacy masking."""
import os
import uuid
from datetime import timedelta
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Max, Q
from django.utils import timezone
from platform_core.crypto import decrypt_secret, encrypt_secret
from tenant_core.state import tenant_media_relpath
from .validators import (
    compute_sensitive_hash,
    normalize_aadhaar,
    normalize_pan,
    normalize_passport,
    normalize_phone_number,
)


def haji_photo_upload_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.jpg'
    return tenant_media_relpath(f'photos/{uuid.uuid4().hex}{ext}')


class ActiveHajiManager(models.Manager):
    """Default manager returning only non-deleted Haji records."""

    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class Haji(models.Model):
    """Registered Haji pilgrim with personal, structured address, passport, travel, and operational status."""

    VERIFY_PENDING = 'PENDING'
    VERIFY_YES = 'YES'
    VERIFY_NO = 'NO'

    VERIFICATION_STATUS_CHOICES = (
        (VERIFY_PENDING, 'Pending Verification'),
        (VERIFY_YES, 'Verified / Yes'),
        (VERIFY_NO, 'Not Linked / No'),
    )

    serial_number = models.PositiveIntegerField(unique=True, editable=False, db_index=True)
    photo = models.ImageField(upload_to=haji_photo_upload_path, blank=True, null=True)
    full_name = models.CharField(max_length=150, db_index=True)
    given_name = models.CharField(max_length=150, blank=True)
    surname = models.CharField(max_length=100, db_index=True)
    date_of_birth = models.DateField(null=True, blank=True)
    place_of_birth = models.CharField(max_length=150, blank=True)
    gender = models.CharField(max_length=20, blank=True)
    nationality = models.CharField(max_length=100, blank=True)
    father_name = models.CharField(max_length=150, blank=True)
    parent_spouse_name = models.CharField(max_length=150, blank=True)
    contact_number = models.CharField(max_length=20, db_index=True)
    normalized_contact = models.CharField(max_length=25, blank=True, db_index=True)
    emergency_contact_number = models.CharField(max_length=20, blank=True)
    email = models.EmailField(max_length=254, blank=True, db_index=True)

    # Structured Address Management
    house_number = models.CharField(max_length=100, blank=True)
    floor_number = models.CharField(max_length=50, blank=True)
    street_building = models.CharField(max_length=200, blank=True)
    area_locality = models.CharField(max_length=150, blank=True)
    city = models.CharField(max_length=100, blank=True, db_index=True)
    district = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True, db_index=True)
    pin_code = models.CharField(max_length=20, blank=True, db_index=True)
    country = models.CharField(max_length=100, blank=True, default='India')
    full_address = models.TextField(blank=True)

    # Identity & Passport Details
    passport_number = models.CharField(max_length=30, blank=True)
    passport_hash = models.CharField(max_length=64, blank=True, db_index=True)
    passport_holder_name = models.CharField(max_length=200, blank=True)
    mother_name = models.CharField(max_length=200, blank=True)
    passport_type = models.CharField(max_length=40, blank=True)
    passport_issuing_authority = models.CharField(max_length=150, blank=True)
    passport_issue_date = models.DateField(null=True, blank=True)
    passport_issue_place = models.CharField(max_length=150, blank=True)
    passport_expiry_date = models.DateField(null=True, blank=True, db_index=True)
    passport_front_ref = models.CharField(max_length=500, blank=True)
    passport_back_ref = models.CharField(max_length=500, blank=True)
    pan_number = models.CharField(max_length=15, blank=True)
    pan_hash = models.CharField(max_length=64, blank=True, db_index=True)
    pan_holder_name = models.CharField(max_length=200, blank=True)
    pan_father_name = models.CharField(max_length=200, blank=True)
    pan_dob = models.DateField(null=True, blank=True)
    pan_verification_status = models.CharField(max_length=40, blank=True)
    pan_doc_ref = models.CharField(max_length=500, blank=True)
    aadhaar_number = models.CharField(max_length=16, blank=True)
    aadhaar_hash = models.CharField(max_length=64, blank=True, db_index=True)
    aadhaar_encrypted = models.TextField(blank=True)
    aadhaar_last4 = models.CharField(max_length=4, blank=True)
    aadhaar_holder_name = models.CharField(max_length=200, blank=True)
    aadhaar_dob = models.DateField(null=True, blank=True)
    aadhaar_year_of_birth = models.CharField(max_length=4, blank=True)
    aadhaar_gender = models.CharField(max_length=20, blank=True)
    aadhaar_address = models.TextField(blank=True)
    aadhaar_verification_status = models.CharField(max_length=40, blank=True)
    aadhaar_doc_front_ref = models.CharField(max_length=500, blank=True)
    aadhaar_doc_back_ref = models.CharField(max_length=500, blank=True)

    # Document Verification & Operational Status Checklist
    aadhaar_linked_status = models.CharField(
        max_length=15,
        choices=VERIFICATION_STATUS_CHOICES,
        default=VERIFY_PENDING,
        db_index=True,
    )
    pan_linked_status = models.CharField(
        max_length=15,
        choices=VERIFICATION_STATUS_CHOICES,
        default=VERIFY_PENDING,
        db_index=True,
    )
    is_vaccinated = models.BooleanField(default=False, db_index=True)
    vaccination_date = models.DateField(null=True, blank=True)
    vaccination_remarks = models.TextField(blank=True)

    welcome_kit_received = models.BooleanField(default=False, db_index=True)
    welcome_kit_date = models.DateField(null=True, blank=True)
    welcome_kit_handed_by = models.CharField(max_length=150, blank=True)
    welcome_kit_remarks = models.TextField(blank=True)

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
                fields=['normalized_contact'],
                condition=Q(is_deleted=False) & ~Q(normalized_contact=''),
                name='unique_active_haji_contact',
            ),
            models.UniqueConstraint(
                fields=['pan_hash'],
                condition=Q(is_deleted=False) & ~Q(pan_hash=''),
                name='unique_active_haji_pan_hash',
            ),
            models.UniqueConstraint(
                fields=['aadhaar_hash'],
                condition=Q(is_deleted=False) & ~Q(aadhaar_hash=''),
                name='unique_active_haji_aadhaar_hash',
            ),
            models.UniqueConstraint(
                fields=['passport_hash'],
                condition=Q(is_deleted=False) & ~Q(passport_hash=''),
                name='unique_active_haji_passport_hash',
            ),
        ]

    def save(self, *args, **kwargs):
        country = self.country or 'India'
        if self.contact_number:
            self.contact_number = self.contact_number.strip()
            try:
                self.normalized_contact = normalize_phone_number(
                    self.contact_number,
                    default_country=country,
                )
            except ValidationError:
                digits = ''.join(ch for ch in self.contact_number if ch.isdigit())
                self.normalized_contact = f'+{digits}' if digits else self.contact_number
        else:
            self.normalized_contact = ''

        if self.passport_number:
            try:
                norm_passport = normalize_passport(self.passport_number, country=country)
            except ValidationError:
                norm_passport = ''.join(ch for ch in self.passport_number.upper() if ch.isalnum())
            self.passport_number = norm_passport
            self.passport_hash = compute_sensitive_hash(norm_passport) if norm_passport else ''
        else:
            self.passport_hash = ''

        if self.pan_number:
            try:
                norm_pan = normalize_pan(self.pan_number)
            except ValidationError:
                norm_pan = ''.join(ch for ch in self.pan_number.upper() if ch.isalnum())
            self.pan_number = norm_pan
            self.pan_hash = compute_sensitive_hash(norm_pan) if norm_pan else ''
        else:
            self.pan_hash = ''

        raw_aadhaar = (self.aadhaar_number or '').strip()
        if raw_aadhaar and not raw_aadhaar.upper().startswith('X'):
            try:
                norm_aadhaar = normalize_aadhaar(raw_aadhaar)
            except ValidationError:
                norm_aadhaar = ''.join(ch for ch in raw_aadhaar if ch.isdigit())
            if norm_aadhaar:
                self.aadhaar_hash = compute_sensitive_hash(norm_aadhaar)
                self.aadhaar_encrypted = encrypt_secret(norm_aadhaar)
                self.aadhaar_last4 = norm_aadhaar[-4:]
                self.aadhaar_number = (
                    ('X' * max(0, len(norm_aadhaar) - 4)) + self.aadhaar_last4
                )
        elif not raw_aadhaar:
            self.aadhaar_hash = ''
            self.aadhaar_encrypted = ''
            self.aadhaar_last4 = ''

        # Keep full_address synchronized from structured fields when provided
        computed_addr = self.build_formatted_address()
        if computed_addr:
            self.full_address = computed_addr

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

    def build_formatted_address(self):
        """Format structured address into multi-line standard postal layout."""
        line1_parts = [p.strip() for p in [self.house_number, self.floor_number, self.street_building] if p and p.strip()]
        line2_parts = [p.strip() for p in [self.area_locality, self.city] if p and p.strip()]
        district_str = (self.district or '').strip()
        if district_str and district_str.lower() not in [p.lower() for p in line2_parts]:
            line2_parts.append(district_str)
        state_str = (self.state or '').strip()
        pin_str = (self.pin_code or '').strip()
        country_str = (self.country or '').strip()

        state_pin = f'{state_str} - {pin_str}' if (state_str and pin_str) else (state_str or pin_str)
        line3_parts = [p for p in [state_pin, country_str] if p]

        lines = []
        if line1_parts:
            lines.append(', '.join(line1_parts) + (',' if (line2_parts or line3_parts) else ''))
        if line2_parts:
            lines.append(', '.join(line2_parts) + (',' if line3_parts else ''))
        if line3_parts:
            lines.append(', '.join(line3_parts) + '.')
        return '\n'.join(lines)

    @property
    def formatted_address(self):
        return self.build_formatted_address() or (self.full_address or '—')

    @staticmethod
    def _verification_badge(status_code):
        if status_code == 'YES':
            return 'badge-paid'
        if status_code == 'NO':
            return 'badge-unpaid'
        return 'badge-partial'

    @property
    def aadhaar_badge_class(self):
        return self._verification_badge(self.aadhaar_linked_status)

    @property
    def pan_badge_class(self):
        return self._verification_badge(self.pan_linked_status)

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
    def decrypted_aadhaar(self):
        """Return plaintext Aadhaar for authorized edit forms via Fernet decryption."""
        if self.aadhaar_encrypted:
            return decrypt_secret(self.aadhaar_encrypted)
        if self.aadhaar_number and not self.aadhaar_number.upper().startswith('X'):
            return normalize_aadhaar(self.aadhaar_number)
        return ''

    @property
    def masked_aadhaar(self):
        if self.aadhaar_last4:
            return f'XXXXXXXX{self.aadhaar_last4}'
        return self._mask_value(self.aadhaar_number, 4)

    @property
    def assigned_agent_booking(self):
        """Return the primary active booking holding agent assignment for this Haji."""
        return (
            self.bookings.filter(is_active=True)
            .select_related('agent')
            .order_by('-booking_date', '-id')
            .first()
        )

    @property
    def assigned_agent(self):
        booking = self.assigned_agent_booking
        return booking.agent if booking else None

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


class HajiRegistrationDraft(models.Model):
    """Encrypted temporary registration draft saving partial form inputs, OCR state, and verification status."""

    draft_key = models.CharField(max_length=64, unique=True, db_index=True)
    title = models.CharField(max_length=150, blank=True)
    encrypted_form_json = models.TextField(blank=True)
    verification_state = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='haji_drafts',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def set_form_data(self, payload_dict):
        import json

        self.encrypted_form_json = encrypt_secret(json.dumps(payload_dict or {}, default=str))

    def get_form_data(self):
        import json

        if not self.encrypted_form_json:
            return {}
        raw = decrypt_secret(self.encrypted_form_json)
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except ValueError:
            return {}

    def __str__(self):
        return self.title or f'Draft {self.draft_key[:8]}'
