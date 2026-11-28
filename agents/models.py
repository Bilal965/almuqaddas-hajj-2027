"""Tenant-isolated Agent model with auto-generated unique Agent ID."""
from django.conf import settings
from django.db import models, transaction
from django.db.models import Max


class Agent(models.Model):
    """Represents a booking agent belonging strictly to the active tenant company database."""

    serial_number = models.PositiveIntegerField(unique=True, editable=False)
    agent_id = models.CharField(max_length=20, unique=True, editable=False, db_index=True)
    name = models.CharField(max_length=150, db_index=True)
    contact_number = models.CharField(max_length=25, db_index=True)
    alternate_contact_number = models.CharField(max_length=25, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    agency_name = models.CharField(max_length=150, blank=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    remarks = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_agents',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_agents',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', '-serial_number']

    def save(self, *args, **kwargs):
        if not self.serial_number:
            with transaction.atomic():
                max_sr = Agent.objects.aggregate(max_sr=Max('serial_number'))['max_sr'] or 0
                self.serial_number = max_sr + 1
                self.agent_id = f'AG-{self.serial_number:04d}'
                super().save(*args, **kwargs)
                return
        if not self.agent_id:
            self.agent_id = f'AG-{self.serial_number:04d}'
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.agent_id} — {self.name}'
