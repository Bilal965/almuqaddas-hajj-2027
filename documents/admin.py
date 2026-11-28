from django.contrib import admin
from documents.models import HajiDocument


@admin.register(HajiDocument)
class HajiDocumentAdmin(admin.ModelAdmin):
    list_display = ('haji', 'document_type', 'original_filename', 'mime_type', 'file_size', 'uploaded_at')
    list_filter = ('document_type',)
    search_fields = ('haji__full_name', 'haji__surname', 'original_filename')
