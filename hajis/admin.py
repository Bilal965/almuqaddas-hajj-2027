from django.contrib import admin
from hajis.models import Haji


@admin.register(Haji)
class HajiAdmin(admin.ModelAdmin):
    list_display = ('serial_number', 'full_name', 'surname', 'contact_number', 'passport_number', 'is_deleted')
    list_filter = ('is_deleted',)
    search_fields = ('full_name', 'surname', 'passport_number', 'contact_number', 'aadhaar_number')
