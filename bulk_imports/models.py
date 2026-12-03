import json
import os
import uuid
from django.conf import settings
from django.db import models

from platform_core.crypto import decrypt_secret, encrypt_secret
from tenant_core.state import tenant_media_relpath


def bulk_import_upload_to(instance, filename):
    ext = os.path.splitext(filename or '')[1].lower()
    if ext not in {'.xlsx', '.xls', '.csv'}:
        ext = '.dat'
    token = uuid.uuid4().hex[:16]
    code = (instance.batch_code or 'batch').lower()
    return tenant_media_relpath(f'bulk_imports/{code}_{token}{ext}')


class BulkImportBatch(models.Model):
    STATUS_UPLOADED = 'Uploaded'
    STATUS_VALIDATED = 'Validated'
    STATUS_PROCESSING = 'Processing'
    STATUS_COMPLETED = 'Completed'
    STATUS_PARTIAL = 'Completed with Warnings'
    STATUS_FAILED = 'Failed'
    STATUS_CANCELLED = 'Cancelled'

    STATUS_CHOICES = [
        (STATUS_UPLOADED, 'Uploaded'),
        (STATUS_VALIDATED, 'Ready for Review'),
        (STATUS_PROCESSING, 'Importing'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_PARTIAL, 'Completed with Warnings'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]

    FORMAT_XLSX = 'xlsx'
    FORMAT_XLS = 'xls'
    FORMAT_CSV = 'csv'

    batch_code = models.CharField(max_length=24, unique=True, blank=True, db_index=True)
    uploaded_file = models.FileField(upload_to=bulk_import_upload_to, max_length=350)
    original_filename = models.CharField(max_length=255)
    file_format = models.CharField(max_length=10, default=FORMAT_XLSX)
    file_size = models.PositiveBigIntegerField(default=0)

    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default=STATUS_UPLOADED, db_index=True)

    detected_headers_json = models.JSONField(default=list, blank=True)
    column_mapping_json = models.JSONField(default=dict, blank=True)
    default_agent = models.ForeignKey(
        'agents.Agent',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='default_bulk_import_batches',
    )
    default_package = models.ForeignKey(
        'packages.Package',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='default_bulk_import_batches',
    )
    agent_overrides_json = models.JSONField(default=dict, blank=True)
    package_overrides_json = models.JSONField(default=dict, blank=True)

    total_columns = models.PositiveIntegerField(default=0)
    total_rows = models.PositiveIntegerField(default=0)
    ready_count = models.PositiveIntegerField(default=0)
    duplicate_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    needs_review_count = models.PositiveIntegerField(default=0)

    processed_count = models.PositiveIntegerField(default=0)
    imported_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)

    summary_message = models.TextField(blank=True)
    last_error = models.TextField(blank=True)

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='uploaded_import_batches',
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='confirmed_import_batches',
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        verbose_name = 'Bulk Import Batch'
        verbose_name_plural = 'Bulk Import Batches'

    def __str__(self):
        return f'{self.batch_code or "IMP"} - {self.original_filename}'

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.batch_code:
            self.batch_code = f'IMP-{self.pk:04d}'
            super().save(update_fields=['batch_code'])

    @property
    def progress_percent(self):
        target = self.ready_count or self.total_rows or 0
        if target <= 0:
            return 100 if self.status in {self.STATUS_COMPLETED, self.STATUS_PARTIAL} else 0
        pct = int((self.processed_count / target) * 100)
        return max(0, min(100, pct))


class BulkImportRow(models.Model):
    CAT_READY = 'READY'
    CAT_DUPLICATE = 'DUPLICATE'
    CAT_ERROR = 'ERROR'
    CAT_NEEDS_REVIEW = 'NEEDS_REVIEW'

    CATEGORY_CHOICES = [
        (CAT_READY, 'Ready to Import'),
        (CAT_DUPLICATE, 'Duplicate'),
        (CAT_ERROR, 'Validation Error'),
        (CAT_NEEDS_REVIEW, 'Needs Review'),
    ]

    EXEC_PENDING = 'PENDING'
    EXEC_IMPORTED = 'IMPORTED'
    EXEC_SKIPPED = 'SKIPPED'
    EXEC_FAILED = 'FAILED'

    EXECUTION_CHOICES = [
        (EXEC_PENDING, 'Pending'),
        (EXEC_IMPORTED, 'Imported'),
        (EXEC_SKIPPED, 'Skipped'),
        (EXEC_FAILED, 'Failed'),
    ]

    batch = models.ForeignKey(BulkImportBatch, on_delete=models.CASCADE, related_name='rows')
    row_number = models.PositiveIntegerField(db_index=True)
    sheet_name = models.CharField(max_length=100, blank=True)

    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default=CAT_ERROR, db_index=True)
    execution_status = models.CharField(max_length=20, choices=EXECUTION_CHOICES, default=EXEC_PENDING, db_index=True)

    raw_json = models.JSONField(default=dict, blank=True)
    encrypted_normalized_json = models.TextField(blank=True)
    preview_masked_json = models.JSONField(default=dict, blank=True)
    errors_json = models.JSONField(default=list, blank=True)
    warnings_json = models.JSONField(default=list, blank=True)

    full_name = models.CharField(max_length=200, blank=True)
    contact_number = models.CharField(max_length=25, blank=True)
    passport_masked = models.CharField(max_length=40, blank=True)
    pan_masked = models.CharField(max_length=30, blank=True)
    aadhaar_masked = models.CharField(max_length=30, blank=True)
    package_name = models.CharField(max_length=200, blank=True)
    agent_label = models.CharField(max_length=200, blank=True)
    agreement_amount = models.CharField(max_length=50, blank=True)

    resolved_agent = models.ForeignKey(
        'agents.Agent',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='bulk_import_rows',
    )
    resolved_package = models.ForeignKey(
        'packages.Package',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='bulk_import_rows',
    )
    created_haji = models.ForeignKey(
        'hajis.Haji',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='import_rows',
    )
    created_booking = models.ForeignKey(
        'bookings.Booking',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='import_rows',
    )
    execution_note = models.TextField(blank=True)

    class Meta:
        ordering = ['row_number', 'id']
        unique_together = [('batch', 'row_number')]

    def __str__(self):
        return f'{self.batch.batch_code} Row {self.row_number} ({self.category})'

    def set_normalized_payload(self, payload: dict):
        self.encrypted_normalized_json = encrypt_secret(json.dumps(payload or {}, ensure_ascii=False))

    def get_normalized_payload(self) -> dict:
        if not self.encrypted_normalized_json:
            return {}
        try:
            raw = decrypt_secret(self.encrypted_normalized_json)
            return json.loads(raw) if raw else {}
        except Exception:
            return {}
