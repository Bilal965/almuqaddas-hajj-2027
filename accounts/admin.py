from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from accounts.models import CompanySettings, CustomUser


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'email', 'first_name', 'last_name', 'role', 'branch', 'is_active')
    list_filter = ('role', 'is_active', 'branch')
    fieldsets = UserAdmin.fieldsets + (
        ('CRM Role & Branch', {'fields': ('role', 'phone', 'branch', 'failed_login_attempts', 'locked_until')}),
    )


@admin.register(CompanySettings)
class CompanySettingsAdmin(admin.ModelAdmin):
    list_display = ('company_name', 'contact_phone', 'contact_email', 'updated_at')
