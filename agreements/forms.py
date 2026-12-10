import os
from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from accounts.models import CompanySettings
from hajis.models import Haji
from .models import ModelAgreement


def validate_strict_pdf(uploaded_file):
    if not uploaded_file:
        return 'application/pdf'
    name = getattr(uploaded_file, 'name', '') or ''
    ext = os.path.splitext(name)[1].lower()
    if ext != '.pdf':
        raise ValidationError('Only valid PDF (.pdf) files are allowed for Model Agreements.')
    max_mb = min(int(getattr(CompanySettings.get_solo(), 'max_upload_mb', 10) or 10), 20)
    max_bytes = max_mb * 1024 * 1024
    if getattr(uploaded_file, 'size', 0) <= 0:
        raise ValidationError('The uploaded PDF file is empty.')
    if getattr(uploaded_file, 'size', 0) > max_bytes:
        raise ValidationError(f'PDF file exceeds maximum upload limit ({max_mb} MB).')
    uploaded_file.seek(0)
    head = uploaded_file.read(5)
    uploaded_file.seek(0)
    if head != b'%PDF-':
        raise ValidationError('Invalid PDF signature. File is not a valid PDF document.')
    return 'application/pdf'


class ModelAgreementForm(forms.ModelForm):
    pdf_file = forms.FileField(
        required=False,
        label='Agreement PDF Upload',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.pdf'}),
    )

    class Meta:
        model = ModelAgreement
        fields = [
            'haji',
            'title',
            'agreement_number',
            'agreement_date',
            'status',
            'description',
            'pdf_file',
        ]
        widgets = {
            'haji': forms.Select(attrs={'class': 'md3-select'}),
            'title': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Hajj 2027 Service Model Agreement'}),
            'agreement_number': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. ALMUQ/AGR/2027/001'}),
            'agreement_date': forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
            'status': forms.Select(attrs={'class': 'md3-select'}),
            'description': forms.Textarea(attrs={'class': 'md3-input', 'rows': 3, 'placeholder': 'Agreement terms, package scope, remarks...'}),
        }

    def __init__(self, *args, is_create=False, **kwargs):
        self.is_create = is_create
        super().__init__(*args, **kwargs)
        self.fields['haji'].queryset = Haji.objects.order_by('-serial_number')
        self.fields['haji'].label_from_instance = lambda h: f'{h.display_name} ({h.formatted_serial} — {h.contact_number})'
        if is_create:
            self.fields['pdf_file'].required = True

    def clean_pdf_file(self):
        f = self.cleaned_data.get('pdf_file')
        if f and hasattr(f, 'read'):
            validate_strict_pdf(f)
        elif self.is_create and not f:
            raise ValidationError('Please upload a Model Agreement PDF file.')
        return f


class AgreementReplacePdfForm(forms.Form):
    pdf_file = forms.FileField(
        required=True,
        label='Revised Agreement PDF',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.pdf'}),
    )
    revision_notes = forms.CharField(
        required=False,
        label='Revision Notes / Reason for Replacement',
        widget=forms.Textarea(attrs={'class': 'md3-input', 'rows': 2, 'placeholder': 'e.g. Updated flight schedule / revised amount clause'}),
    )

    def clean_pdf_file(self):
        f = self.cleaned_data.get('pdf_file')
        validate_strict_pdf(f)
        return f


class AgreementShareEmailForm(forms.Form):
    recipient_email = forms.EmailField(
        required=True,
        label='Recipient Email Address *',
        widget=forms.EmailInput(attrs={'class': 'md3-input', 'placeholder': 'haji@example.com'}),
    )
    cc_emails = forms.CharField(
        required=False,
        label='CC Email Addresses (Optional, comma-separated)',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'office@example.com, family@example.com'}),
    )
    subject = forms.CharField(
        required=True,
        max_length=255,
        label='Email Subject *',
        widget=forms.TextInput(attrs={'class': 'md3-input'}),
    )
    message_body = forms.CharField(
        required=True,
        label='Email Message *',
        widget=forms.Textarea(attrs={'class': 'md3-input', 'rows': 8}),
    )

    def clean_cc_emails(self):
        raw = (self.cleaned_data.get('cc_emails') or '').strip()
        if not raw:
            return []
        cleaned = []
        for part in raw.split(','):
            addr = part.strip()
            if addr:
                validate_email(addr)
                cleaned.append(addr)
        return cleaned
