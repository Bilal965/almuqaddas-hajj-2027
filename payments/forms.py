"""Forms for adding, editing, reversing payments and uploading receipts."""
from decimal import Decimal
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from bookings.models import Booking
from documents.validators import validate_uploaded_file
from hajis.models import Haji
from payments.models import PaymentTransaction


class PaymentCreateForm(forms.Form):
    haji = forms.ModelChoiceField(
        queryset=Haji.objects.order_by('full_name', 'surname'),
        label='Select Haji',
        widget=forms.Select(attrs={'class': 'md3-select', 'id': 'id_haji'}),
    )
    booking = forms.ModelChoiceField(
        queryset=Booking.objects.filter(is_active=True, haji__is_deleted=False).select_related('haji', 'package'),
        label='Booking / Package',
        widget=forms.Select(attrs={'class': 'md3-select', 'id': 'id_booking'}),
    )
    payment_mode = forms.ChoiceField(
        choices=PaymentTransaction.MODE_CHOICES,
        label='Payment Mode',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    transaction_date = forms.DateField(
        initial=timezone.localdate,
        label='Date of Transaction',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    reference_no = forms.CharField(
        max_length=100,
        required=False,
        label='Reference / UTR Number',
        widget=forms.TextInput(attrs={'class': 'md3-input text-uppercase', 'placeholder': 'UTR / Cheque / UPI Ref No'}),
    )
    amount = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal('0.01'),
        label='Payment Amount (₹)',
        widget=forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01', 'min': '0.01', 'placeholder': '0.00'}),
    )
    receipt_file = forms.FileField(
        required=False,
        label='Upload Payment Receipt (PDF / Image)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )
    remarks = forms.CharField(
        required=False,
        label='Payment Remarks',
        widget=forms.Textarea(attrs={'class': 'md3-input', 'rows': 2, 'placeholder': 'Bank name, installment note, etc.'}),
    )

    def __init__(self, *args, preselected_haji=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['haji'].label_from_instance = lambda h: f'{h.formatted_serial} — {h.display_name} ({h.contact_number})'
        self.fields['booking'].label_from_instance = lambda b: f'{b.package_name_snapshot} • {b.room_sharing}'
        if preselected_haji and not self.is_bound:
            self.initial['haji'] = preselected_haji.pk
            primary = preselected_haji.primary_booking
            if primary:
                self.initial['booking'] = primary.pk

    def clean(self):
        cleaned = super().clean()
        haji = cleaned.get('haji')
        booking = cleaned.get('booking')
        if haji and booking and booking.haji_id != haji.pk:
            self.add_error('booking', 'Selected booking does not belong to the chosen Haji.')

        mode = cleaned.get('payment_mode')
        ref = (cleaned.get('reference_no') or '').strip()
        if mode in (PaymentTransaction.MODE_BANK_TRANSFER, PaymentTransaction.MODE_UPI, PaymentTransaction.MODE_CHEQUE) and not ref:
            self.add_error('reference_no', f'Reference / UTR number is required for {mode} payments.')

        receipt = cleaned.get('receipt_file')
        if receipt:
            try:
                cleaned['receipt_mime'] = validate_uploaded_file(receipt, image_only=False)
            except ValidationError as exc:
                self.add_error('receipt_file', exc)
        return cleaned


class PaymentEditForm(forms.Form):
    payment_mode = forms.ChoiceField(
        choices=PaymentTransaction.MODE_CHOICES,
        label='Payment Mode',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    transaction_date = forms.DateField(
        label='Date of Transaction',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    reference_no = forms.CharField(
        max_length=100,
        required=False,
        label='Reference / UTR Number',
        widget=forms.TextInput(attrs={'class': 'md3-input text-uppercase'}),
    )
    amount = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal('0.01'),
        label='Payment Amount (₹)',
        widget=forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01', 'min': '0.01'}),
    )
    receipt_file = forms.FileField(
        required=False,
        label='Replace / Upload Receipt (Optional)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )
    remarks = forms.CharField(
        required=False,
        label='Payment Remarks',
        widget=forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
    )

    def clean(self):
        cleaned = super().clean()
        mode = cleaned.get('payment_mode')
        ref = (cleaned.get('reference_no') or '').strip()
        if mode in (PaymentTransaction.MODE_BANK_TRANSFER, PaymentTransaction.MODE_UPI, PaymentTransaction.MODE_CHEQUE) and not ref:
            self.add_error('reference_no', f'Reference / UTR number is required for {mode} payments.')

        receipt = cleaned.get('receipt_file')
        if receipt:
            try:
                cleaned['receipt_mime'] = validate_uploaded_file(receipt, image_only=False)
            except ValidationError as exc:
                self.add_error('receipt_file', exc)
        return cleaned


class PaymentReverseForm(forms.Form):
    reversal_reason = forms.CharField(
        label='Reason for Reversal',
        min_length=5,
        widget=forms.Textarea(
            attrs={
                'class': 'md3-input',
                'rows': 3,
                'placeholder': 'Explain why this transaction is being reversed (e.g., duplicate entry, cheque bounced, wrong amount)...',
            }
        ),
    )


class ReceiptUploadOnlyForm(forms.Form):
    receipt_file = forms.FileField(
        label='Receipt File (PDF / Image)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )

    def clean(self):
        cleaned = super().clean()
        receipt = cleaned.get('receipt_file')
        if receipt:
            try:
                cleaned['receipt_mime'] = validate_uploaded_file(receipt, image_only=False)
            except ValidationError as exc:
                self.add_error('receipt_file', exc)
        return cleaned
