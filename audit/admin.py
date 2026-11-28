from django.contrib import admin
from audit.models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('timestamp', 'username_snapshot', 'action', 'model_name', 'object_repr', 'ip_address')
    list_filter = ('action', 'model_name')
    search_fields = ('username_snapshot', 'object_repr', 'notes')
    readonly_fields = [f.name for f in AuditLog._meta.fields]
