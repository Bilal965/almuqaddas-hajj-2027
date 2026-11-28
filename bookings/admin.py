from django.contrib import admin
from bookings.models import Booking


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = (
        'haji',
        'package_name_snapshot',
        'room_sharing',
        'agreement_amount',
        'total_paid',
        'pending_amount',
        'payment_status',
        'booking_date',
    )
    list_filter = ('payment_status', 'room_sharing', 'is_active')
    search_fields = ('haji__full_name', 'haji__surname', 'package_name_snapshot')
