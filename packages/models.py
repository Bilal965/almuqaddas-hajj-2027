"""Package model for Al-Muqaddas Tours & Travels."""
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class Package(models.Model):
    """Represents a standard Hajj/Umrah travel package with historical rate isolation."""

    CATEGORY_ECONOMY = 'ECONOMY'
    CATEGORY_SEMI_DELUXE = 'SEMI_DELUXE'
    CATEGORY_DELUXE = 'DELUXE'
    CATEGORY_SUPER_DELUXE = 'SUPER_DELUXE'
    CATEGORY_VIP = 'VIP'

    CATEGORY_CHOICES = (
        (CATEGORY_ECONOMY, 'Economy'),
        (CATEGORY_SEMI_DELUXE, 'Semi-Deluxe'),
        (CATEGORY_DELUXE, 'Deluxe'),
        (CATEGORY_SUPER_DELUXE, 'Super Deluxe'),
        (CATEGORY_VIP, 'VIP / Custom'),
    )

    name = models.CharField(max_length=150, unique=True, db_index=True)
    category = models.CharField(
        max_length=30,
        choices=CATEGORY_CHOICES,
        default=CATEGORY_DELUXE,
        db_index=True,
    )
    duration = models.CharField(
        max_length=60,
        help_text='Duration of package, e.g. 40 Days, 21 Days, 15 Days',
    )
    standard_rate = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text='Current standard package rate in INR. Updating this does not affect existing bookings.',
    )
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_packages',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_active', 'name']

    def __str__(self):
        return f'{self.name} ({self.get_category_display()})'
