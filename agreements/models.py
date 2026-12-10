import os
import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone
from tenant_core.state import tenant_media_relpath


def agreement_upload_path(instance, filename):
    return tenant_media_relpath(f'agreements/{uuid.uuid4().hex}.pdf')


def agreement_revision_upload_path(instance, filename):
    return tenant_media_relpath(f'agreements/revisions/{uuid.uuid4().hex}.pdf')


class ActiveAgreementManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class ModelAgreement(models.Model):
    STATUS_DRAFT = 'Draft'
    STATUS_UPLOADED = 'Uploaded'
    STATUS_SHARED = 'Shared'
    STATUS_REVISED = 'Revised'
    STATUS_ARCHIVED = 'Archived'

    STATUS_CHOICES = (
        (STATUS_DRAFT, 'Draft'),
        (STATUS_UPLOADED, 'Uploaded'),
        (STATUS_SHARED, 'Shared'),
        (STATUS_REVISED, 'Revised'),
        (STATUS_ARCHIVED, 'Archived'),
    )

    agreement_id = models.CharField(max_length=24, unique=True, blank=True, db_index=True)
    haji = models.ForeignKey('hajis.Haji', on_delete=models.CASCADE, related_name='agreements')
    haji_registration_number = models.CharField(max_length=40, blank=True, db_index=True)
    title = models.CharField(max_length=200)
    agreement_number = models.CharField(max_length=80, db_index=True)
    agreement_date = models.DateField(default=timezone.localdate, db_index=True)

    pdf_file = models.FileField(upload_to=agreement_upload_path, max_length=350, blank=True, null=True)
    original_filename = models.CharField(max_length=255, blank=True)
    file_size = models.PositiveBigIntegerField(default=0)
    mime_type = models.CharField(max_length=100, default='application/pdf')

    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_UPLOADED, db_index=True)

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='uploaded_agreements',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='updated_agreements',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='deleted_agreements',
    )

    objects = ActiveAgreementManager()
    all_objects = models.Manager()

    class Meta:
        ordering = ['-created_at', '-id']
        verbose_name = 'Model Agreement'
        verbose_name_plural = 'Model Agreements'

    def __str__(self):
        return f'{self.agreement_id or "AGR"} — {self.title} ({self.haji.display_name})'

    def save(self, *args, **kwargs):
        if self.haji_id and not self.haji_registration_number:
            self.haji_registration_number = self.haji.formatted_serial
        super().save(*args, **kwargs)
        if not self.agreement_id:
            self.agreement_id = f'AGR-{self.pk:04d}'
            super().save(update_fields=['agreement_id'])

    @property
    def status_badge_class(self):
        return {
            self.STATUS_DRAFT: 'badge-neutral',
            self.STATUS_UPLOADED: 'badge-overpaid',
            self.STATUS_SHARED: 'badge-paid',
            self.STATUS_REVISED: 'badge-partial',
            self.STATUS_ARCHIVED: 'badge-unpaid',
        }.get(self.status, 'badge-neutral')


class ModelAgreementRevision(models.Model):
    agreement = models.ForeignKey(ModelAgreement, on_delete=models.CASCADE, related_name='revisions')
    revision_number = models.PositiveIntegerField(default=1)
    action = models.CharField(max_length=40, default='UPLOADED')
    pdf_file = models.FileField(upload_to=agreement_revision_upload_path, max_length=350, blank=True, null=True)
    original_filename = models.CharField(max_length=255, blank=True)
    file_size = models.PositiveBigIntegerField(default=0)
    notes = models.TextField(blank=True)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='agreement_revisions',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-revision_number', '-created_at']


class ModelAgreementEmailLog(models.Model):
    STATUS_PENDING = 'Pending'
    STATUS_SENT = 'Sent'
    STATUS_FAILED = 'Failed'

    STATUS_CHOICES = (
        (STATUS_PENDING, 'Pending'),
        (STATUS_SENT, 'Sent'),
        (STATUS_FAILED, 'Failed'),
    )

    agreement = models.ForeignKey(
        ModelAgreement,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='email_logs',
    )
    payment_receipt = models.ForeignKey(
        'payments.PaymentReceipt',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='email_logs',
    )
    agreement_code = models.CharField(max_length=40, blank=True)
    haji = models.ForeignKey(
        'hajis.Haji',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agreement_email_logs',
    )
    haji_name = models.CharField(max_length=200, blank=True)
    recipient_email = models.EmailField()
    cc_emails = models.TextField(blank=True)
    subject = models.CharField(max_length=255)
    message_body = models.TextField()
    attachment_filename = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    failure_reason = models.TextField(blank=True)
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='sent_agreement_emails',
    )
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-sent_at', '-id']
        verbose_name = 'Email Share History'
        verbose_name_plural = 'Email Share History'
