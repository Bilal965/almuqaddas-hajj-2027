"""HajiDocument and DocumentExtraction models stored in tenant-isolated private media storage."""
import json
import os
import uuid
from django.conf import settings
from django.db import models
from platform_core.crypto import decrypt_secret, encrypt_secret
from tenant_core.state import tenant_media_relpath


def document_upload_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.bin'
    return tenant_media_relpath(f'documents/{uuid.uuid4().hex}{ext}')


class HajiDocument(models.Model):
    """Stores identity, OCR-scanned, vaccination, and supporting documents linked to a Haji or registration draft."""

    TYPE_PHOTO = 'PHOTO'
    TYPE_PASSPORT = 'PASSPORT'
    TYPE_PASSPORT_FRONT = 'PASSPORT_FRONT'
    TYPE_PASSPORT_BACK = 'PASSPORT_BACK'
    TYPE_PAN_CARD = 'PAN_CARD'
    TYPE_AADHAAR = 'AADHAAR'
    TYPE_AADHAAR_FRONT = 'AADHAAR_FRONT'
    TYPE_AADHAAR_BACK = 'AADHAAR_BACK'
    TYPE_VISA = 'VISA'
    TYPE_FLIGHT_TICKET = 'FLIGHT_TICKET'
    TYPE_INSURANCE = 'INSURANCE'
    TYPE_AGREEMENT = 'AGREEMENT'
    TYPE_VACCINATION = 'VACCINATION'
    TYPE_PAYMENT_RECEIPT = 'PAYMENT_RECEIPT'
    TYPE_OTHER = 'OTHER'

    DOCUMENT_TYPE_CHOICES = (
        (TYPE_PASSPORT_FRONT, 'Passport Front Page'),
        (TYPE_PASSPORT_BACK, 'Passport Back Page'),
        (TYPE_PAN_CARD, 'PAN Card'),
        (TYPE_AADHAAR_FRONT, 'Aadhaar Front Side'),
        (TYPE_AADHAAR_BACK, 'Aadhaar Back Side'),
        (TYPE_VISA, 'Visa Document'),
        (TYPE_FLIGHT_TICKET, 'Flight Ticket'),
        (TYPE_INSURANCE, 'Travel Insurance Certificate'),
        (TYPE_AGREEMENT, 'Model Agreement PDF'),
        (TYPE_PHOTO, 'Photograph'),
        (TYPE_PASSPORT, 'Passport Copy (Legacy)'),
        (TYPE_AADHAAR, 'Aadhaar Copy (Legacy)'),
        (TYPE_VACCINATION, 'Vaccination Certificate'),
        (TYPE_PAYMENT_RECEIPT, 'Payment Receipt'),
        (TYPE_OTHER, 'Other Supporting Document'),
    )

    OCR_DOCUMENT_TYPES = {
        TYPE_PASSPORT_FRONT,
        TYPE_PASSPORT_BACK,
        TYPE_PAN_CARD,
        TYPE_AADHAAR_FRONT,
        TYPE_AADHAAR_BACK,
        TYPE_VISA,
        TYPE_FLIGHT_TICKET,
        TYPE_INSURANCE,
        TYPE_AGREEMENT,
        TYPE_PASSPORT,
        TYPE_AADHAAR,
    }

    PROC_UPLOADED = 'UPLOADED'
    PROC_PROCESSING = 'PROCESSING'
    PROC_COMPLETED = 'COMPLETED'
    PROC_NEEDS_REVIEW = 'NEEDS_REVIEW'
    PROC_FAILED = 'FAILED'

    PROCESSING_STATUS_CHOICES = (
        (PROC_UPLOADED, 'Uploaded'),
        (PROC_PROCESSING, 'Processing'),
        (PROC_COMPLETED, 'Extraction Completed'),
        (PROC_NEEDS_REVIEW, 'Needs Review'),
        (PROC_FAILED, 'Processing Failed'),
    )

    OCR_PENDING = 'PENDING'
    OCR_PROCESSING = 'PROCESSING'
    OCR_COMPLETED = 'COMPLETED'
    OCR_NEEDS_REVIEW = 'NEEDS_REVIEW'
    OCR_FAILED = 'FAILED'

    OCR_STATUS_CHOICES = (
        (OCR_PENDING, 'Pending'),
        (OCR_PROCESSING, 'Processing'),
        (OCR_COMPLETED, 'Extraction Completed'),
        (OCR_NEEDS_REVIEW, 'Needs Review'),
        (OCR_FAILED, 'Processing Failed'),
    )

    haji = models.ForeignKey(
        'hajis.Haji',
        on_delete=models.CASCADE,
        related_name='documents',
        null=True,
        blank=True,
    )
    draft_key = models.CharField(max_length=64, blank=True, db_index=True)
    document_type = models.CharField(
        max_length=30,
        choices=DOCUMENT_TYPE_CHOICES,
        db_index=True,
    )
    title = models.CharField(max_length=150, blank=True)
    file = models.FileField(upload_to=document_upload_path)
    original_filename = models.CharField(max_length=255)
    mime_type = models.CharField(max_length=100)
    file_size = models.PositiveIntegerField(default=0)
    file_sha256 = models.CharField(max_length=64, blank=True, db_index=True)

    processing_status = models.CharField(
        max_length=25,
        choices=PROCESSING_STATUS_CHOICES,
        default=PROC_UPLOADED,
        db_index=True,
    )
    ocr_status = models.CharField(
        max_length=25,
        choices=OCR_STATUS_CHOICES,
        default=OCR_PENDING,
        db_index=True,
    )
    ocr_error = models.TextField(blank=True)
    is_masked_stored = models.BooleanField(default=False)

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_documents',
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at']
        indexes = [
            models.Index(fields=['haji', 'document_type']),
            models.Index(fields=['draft_key', 'document_type']),
        ]

    def __str__(self):
        owner = self.haji.display_name if self.haji_id else f'Draft ({self.draft_key[:8]})'
        return f'{owner} - {self.get_document_type_display()}'

    @property
    def private_file(self):
        return self.file

    @property
    def is_image(self):
        return self.mime_type.startswith('image/')

    @property
    def is_pdf(self):
        return self.mime_type == 'application/pdf'

    @property
    def display_title(self):
        return self.title or self.get_document_type_display()

    @property
    def latest_extraction(self):
        return self.extractions.order_by('-created_at', '-id').first()


class DocumentExtraction(models.Model):
    """Stores structured OCR extraction history, confidence scores, and staff verification."""

    VERIFY_PENDING_REVIEW = 'PENDING_REVIEW'
    VERIFY_VERIFIED = 'VERIFIED'
    VERIFY_CONFIRMED = 'CONFIRMED'
    VERIFY_CORRECTED_MANUALLY = 'CORRECTED_MANUALLY'
    VERIFY_REJECTED = 'REJECTED'
    VERIFY_FAILED = 'FAILED'

    VERIFICATION_STATUS_CHOICES = (
        (VERIFY_PENDING_REVIEW, 'Pending Review'),
        (VERIFY_CONFIRMED, 'Confirmed'),
        (VERIFY_CORRECTED_MANUALLY, 'Corrected Manually'),
        (VERIFY_VERIFIED, 'Reviewed & Verified'),
        (VERIFY_REJECTED, 'Rejected'),
        (VERIFY_FAILED, 'Extraction Failed'),
    )

    document = models.ForeignKey(
        HajiDocument,
        on_delete=models.CASCADE,
        related_name='extractions',
    )
    detected_document_type = models.CharField(max_length=30, blank=True)
    provider_name = models.CharField(max_length=50, default='rapidocr')

    # Non-sensitive or masked structured fields (Aadhaar stored masked here; encrypted value below)
    extracted_data = models.JSONField(default=dict, blank=True)
    sensitive_encrypted_json = models.TextField(blank=True)
    confidence_data = models.JSONField(default=dict, blank=True)
    full_extracted_address = models.TextField(blank=True)

    verification_status = models.CharField(
        max_length=25,
        choices=VERIFICATION_STATUS_CHOICES,
        default=VERIFY_PENDING_REVIEW,
        db_index=True,
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='verified_document_extractions',
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'Extraction #{self.pk} ({self.document.get_document_type_display()} - {self.verification_status})'

    def set_sensitive_data(self, sensitive_dict):
        if not sensitive_dict:
            self.sensitive_encrypted_json = ''
            return
        self.sensitive_encrypted_json = encrypt_secret(json.dumps(sensitive_dict))

    def get_sensitive_data(self):
        if not self.sensitive_encrypted_json:
            return {}
        raw = decrypt_secret(self.sensitive_encrypted_json)
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except ValueError:
            return {}

    def get_merged_fields(self, include_sensitive=False):
        """Return safe structured fields, unlocking sensitive fields only for authorized booking review."""
        data = dict(self.extracted_data or {})
        if include_sensitive:
            data.update(self.get_sensitive_data())
        return data


class DocumentFieldExtraction(models.Model):
    """Field-level OCR extraction audit, confidence score, and verification state."""

    STATUS_PENDING_REVIEW = 'PENDING_REVIEW'
    STATUS_CONFIRMED = 'CONFIRMED'
    STATUS_CORRECTED_MANUALLY = 'CORRECTED_MANUALLY'
    STATUS_REJECTED = 'REJECTED'

    STATUS_CHOICES = (
        (STATUS_PENDING_REVIEW, 'Pending Review'),
        (STATUS_CONFIRMED, 'Confirmed'),
        (STATUS_CORRECTED_MANUALLY, 'Corrected Manually'),
        (STATUS_REJECTED, 'Rejected'),
    )

    extraction = models.ForeignKey(
        DocumentExtraction,
        on_delete=models.CASCADE,
        related_name='field_items',
    )
    document = models.ForeignKey(
        HajiDocument,
        on_delete=models.CASCADE,
        related_name='field_extractions',
    )
    field_name = models.CharField(max_length=80, db_index=True)
    field_label = models.CharField(max_length=120)
    extracted_value = models.TextField(blank=True)
    confirmed_value = models.TextField(blank=True)
    confidence_score = models.FloatField(default=0.0)
    verification_status = models.CharField(
        max_length=25,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING_REVIEW,
        db_index=True,
    )
    has_conflict = models.BooleanField(default=False)
    existing_value = models.TextField(blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='verified_field_extractions',
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    extracted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']
        indexes = [
            models.Index(fields=['extraction', 'field_name']),
            models.Index(fields=['document', 'verification_status']),
        ]

    def __str__(self):
        return f'{self.field_name} ({self.get_verification_status_display()})'
