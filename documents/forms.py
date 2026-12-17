"""Forms for uploading Haji documents with strict server-side validation."""
from django import forms
from documents.models import HajiDocument
from documents.validators import validate_uploaded_file
from hajis.models import Haji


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


class DocumentOCRCenterUploadForm(forms.Form):
    """Upload PDF or image in the OCR Extraction Center with auto-detection or manual override."""

    DOC_TYPE_OPTIONS = (
        ('AUTO', 'Auto-Detect Document Type (Recommended)'),
        (HajiDocument.TYPE_PASSPORT_FRONT, 'Passport Front Page'),
        (HajiDocument.TYPE_PASSPORT_BACK, 'Passport Back Page'),
        (HajiDocument.TYPE_PAN_CARD, 'PAN Card'),
        (HajiDocument.TYPE_AADHAAR_FRONT, 'Aadhaar Front Side'),
        (HajiDocument.TYPE_AADHAAR_BACK, 'Aadhaar Back Side'),
        (HajiDocument.TYPE_VISA, 'Saudi Visa / Travel Visa'),
        (HajiDocument.TYPE_FLIGHT_TICKET, 'Flight Ticket (PDF / Image)'),
        (HajiDocument.TYPE_INSURANCE, 'Travel Insurance Certificate'),
        (HajiDocument.TYPE_AGREEMENT, 'Model Agreement PDF'),
    )

    haji = forms.ModelChoiceField(
        queryset=Haji.objects.none(),
        required=False,
        empty_label='Auto-match Haji from extracted data (or select manually)',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    document_type = forms.ChoiceField(
        choices=DOC_TYPE_OPTIONS,
        initial='AUTO',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    title = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Optional document label'}),
    )
    file = forms.FileField(
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['haji'].queryset = Haji.objects.order_by('-serial_number')

    def clean(self):
        cleaned = super().clean()
        uploaded = cleaned.get('file')
        if uploaded:
            mime_type = validate_uploaded_file(uploaded, image_only=False)
            cleaned['verified_mime_type'] = mime_type
        return cleaned
