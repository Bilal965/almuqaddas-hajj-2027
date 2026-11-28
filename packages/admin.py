from django.contrib import admin
from packages.models import Package


@admin.register(Package)
class PackageAdmin(admin.ModelAdmin):
    list_display = ('name', 'category', 'duration', 'standard_rate', 'is_active', 'updated_at')
    list_filter = ('category', 'is_active')
    search_fields = ('name', 'duration')
