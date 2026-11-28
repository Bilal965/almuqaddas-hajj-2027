"""HajiDocument model stored in tenant-isolated private media storage."""
import os
import uuid
from django.conf import settings
from django.db import models
from tenant_core.state import tenant_media_relpath


def document_upload_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.bin'
    return tenant_media_relpath(f'documents/{uuid.uuid4().hex}{ext}')


class HajiDocument(models.Model):
    """Stores identity, vaccination, and supporting documents linked to a Haji profile."""

    TYPE_PHOTO = 'PHOTO'
    TYPE_PASSPORT = 'PASSPORT'
    TYPE_AADHAAR = 'AADHAAR'
    TYPE_VACCINATION = 'VACCINATION'
    TYPE_PAYMENT_RECEIPT = 'PAYMENT_RECEIPT'
    TYPE_OTHER = 'OTHER'

    DOCUMENT_TYPE_CHOICES = (
        (TYPE_PHOTO, 'Photograph'),
        (TYPE_PASSPORT, 'Passport Copy'),
        (TYPE_AADHAAR, 'Aadhaar Copy'),
        (TYPE_VACCINATION, 'Vaccination Certificate'),
        (TYPE_PAYMENT_RECEIPT, 'Payment Receipt'),
        (TYPE_OTHER, 'Other Supporting Document'),
    )

    haji = models.ForeignKey(
        'hajis.Haji',
        on_delete=models.CASCADE,
        related_name='documents',
    )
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
        ]

    def __str__(self):
        return f'{self.haji.display_name} - {self.get_document_type_display()}'

    @property
    def is_image(self):
        return self.mime_type.startswith('image/')

    @property
    def is_pdf(self):
        return self.mime_type == 'application/pdf'

    @property
    def display_title(self):
        return self.title or self.get_document_type_display()
