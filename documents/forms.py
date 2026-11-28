"""Forms for uploading Haji documents with strict server-side validation."""
from django import forms
from documents.models import HajiDocument
from documents.validators import validate_uploaded_file


class HajiDocumentUploadForm(forms.ModelForm):
    class Meta:
        model = HajiDocument
        fields = ['document_type', 'title', 'file']
        widgets = {
            'document_type': forms.Select(attrs={'class': 'md3-select'}),
            'title': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Optional document label'}),
            'file': forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
        }

    def clean(self):
        cleaned = super().clean()
        uploaded_file = cleaned.get('file')
        doc_type = cleaned.get('document_type')
        if uploaded_file:
            image_only = doc_type == HajiDocument.TYPE_PHOTO
            mime_type = validate_uploaded_file(uploaded_file, image_only=image_only)
            cleaned['verified_mime_type'] = mime_type
        return cleaned
