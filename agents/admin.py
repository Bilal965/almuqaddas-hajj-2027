from django.contrib import admin
from agents.models import Agent


@admin.register(Agent)
class AgentAdmin(admin.ModelAdmin):
    list_display = ('agent_id', 'name', 'contact_number', 'agency_name', 'is_active', 'created_at')
    list_filter = ('is_active',)
    search_fields = ('agent_id', 'name', 'contact_number', 'agency_name')
