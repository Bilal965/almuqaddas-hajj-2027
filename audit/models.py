"""Immutable audit log model tracking all sensitive CRM operations."""
from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    """Stores who performed what action, on which object, with field diffs and IP metadata."""

    ACTION_CHOICES = (
        ('CREATE', 'Created'),
        ('UPDATE', 'Updated'),
        ('DELETE', 'Deleted'),
        ('SOFT_DELETE', 'Soft Deleted'),
        ('RESTORE', 'Restored'),
        ('PAYMENT_ADD', 'Payment Recorded'),
        ('PAYMENT_EDIT', 'Payment Edited'),
        ('PAYMENT_REVERSE', 'Payment Reversed'),
        ('DOCUMENT_UPLOAD', 'Document Uploaded'),
        ('DOCUMENT_DOWNLOAD', 'Document Downloaded'),
        ('DOCUMENT_DELETE', 'Document Deleted'),
        ('LOGIN_SUCCESS', 'Login Success'),
        ('LOGIN_FAILED', 'Login Failed'),
        ('LOGIN_LOCKED', 'Account Locked'),
        ('LOGOUT', 'Logout'),
        ('PASSWORD_CHANGE', 'Password Changed'),
        ('EXPORT', 'Data Exported'),
        ('BACKUP', 'Database Backup'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
    )
    username_snapshot = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=30, choices=ACTION_CHOICES, db_index=True)
    model_name = models.CharField(max_length=100, db_index=True)
    object_id = models.CharField(max_length=64, blank=True, db_index=True)
    object_repr = models.CharField(max_length=255, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    notes = models.TextField(blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['model_name', 'object_id']),
            models.Index(fields=['action', 'timestamp']),
        ]

    def __str__(self):
        actor = self.username_snapshot or 'System'
        return f'[{self.timestamp:%Y-%m-%d %H:%M}] {actor} - {self.get_action_display()} ({self.model_name})'
