"""Forms and server-side validation for Haji registration and editing."""
import re
from decimal import Decimal
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from bookings.models import Booking
from documents.validators import validate_uploaded_file
from hajis.models import Haji
from packages.models import Package


def _clean_phone(value, field_label='Contact number'):
    if not value:
        return ''
    digits = re.sub(r'\D', '', value)
    if len(digits) < 10 or len(digits) > 15:
        raise ValidationError(f'{field_label} must contain between 10 and 15 digits.')
    return value.strip()


class HajiRegistrationForm(forms.Form):
    """Combined Haji Personal, Identity, Initial Booking, and Document Upload form."""

    # Personal Information
    photo = forms.ImageField(
        required=False,
        label='Haji Photograph',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp'}),
    )
    full_name = forms.CharField(
        max_length=150,
        label='Full Name (First & Middle)',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Mohammed Ahmed'}),
    )
    surname = forms.CharField(
        max_length=100,
        label='Surname',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Khan'}),
    )
    date_of_birth = forms.DateField(
        required=False,
        label='Date of Birth',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    place_of_birth = forms.CharField(
        max_length=150,
        required=False,
        label='Place of Birth',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'City / District / State'}),
    )
    contact_number = forms.CharField(
        max_length=20,
        label='Contact Number',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. +91 9876543210'}),
    )
    emergency_contact_number = forms.CharField(
        max_length=20,
        required=False,
        label='Emergency Contact Number',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Family / emergency phone'}),
    )
    full_address = forms.CharField(
        label='Full Address',
        widget=forms.Textarea(attrs={'class': 'md3-input', 'rows': 3, 'placeholder': 'House/Flat, Street, City, State, PIN'}),
    )

    # Identity & Passport Information
    passport_number = forms.CharField(
        max_length=30,
        required=False,
        label='Passport Number',
        widget=forms.TextInput(attrs={'class': 'md3-input text-uppercase', 'placeholder': 'e.g. Z1234567'}),
    )
    passport_issue_date = forms.DateField(
        required=False,
        label='Passport Date of Issue',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    passport_issue_place = forms.CharField(
        max_length=150,
        required=False,
        label='Passport Place of Issue',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Mumbai / RPO'}),
    )
    passport_expiry_date = forms.DateField(
        required=False,
        label='Passport Date of Expiry',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    pan_number = forms.CharField(
        max_length=15,
        required=False,
        label='PAN Number',
        widget=forms.TextInput(attrs={'class': 'md3-input text-uppercase', 'placeholder': 'e.g. ABCDE1234F'}),
    )
    aadhaar_number = forms.CharField(
        max_length=16,
        required=False,
        label='Aadhaar Number',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': '12-digit Aadhaar number'}),
    )

    # Travel & Departure Information (Tentative)
    departure_place = forms.CharField(
        max_length=150,
        required=False,
        label='Place of Departure (Origin Airport/City)',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Mumbai (BOM)'}),
    )
    arrival_place = forms.CharField(
        max_length=150,
        required=False,
        label='Place of Arrival (Destination Airport/City)',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Jeddah (JED) / Madinah (MED)'}),
    )
    tentative_departure_date = forms.DateField(
        required=False,
        label='Tentative Departure Date',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    tentative_arrival_date = forms.DateField(
        required=False,
        label='Tentative Arrival Date',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )

    # Booking Information
    package = forms.ModelChoiceField(
        queryset=Package.objects.filter(is_active=True).order_by('name'),
        label='Package Name',
        widget=forms.Select(attrs={'class': 'md3-select', 'id': 'id_package'}),
    )
    package_rate = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal('0.00'),
        label='Package Rate (₹)',
        widget=forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01', 'min': '0', 'id': 'id_package_rate'}),
    )
    agreement_amount = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal('0.00'),
        label='Agreement Amount (₹)',
        widget=forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01', 'min': '0', 'id': 'id_agreement_amount'}),
    )
    room_sharing = forms.ChoiceField(
        choices=Booking.ROOM_SHARING_CHOICES,
        initial='4 Sharing (Quad)',
        label='Room Sharing',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    booking_date = forms.DateField(
        initial=timezone.localdate,
        label='Booking Date',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    booking_remarks = forms.CharField(
        required=False,
        label='Booking Remarks',
        widget=forms.Textarea(attrs={'class': 'md3-input', 'rows': 2, 'placeholder': 'Special requests, group notes, flight preferences...'}),
    )

    # Document Uploads
    passport_document = forms.FileField(
        required=False,
        label='Passport Copy (PDF / Image)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )
    aadhaar_document = forms.FileField(
        required=False,
        label='Aadhaar Copy (PDF / Image)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )
    payment_receipt_document = forms.FileField(
        required=False,
        label='Initial Payment Receipt (Optional)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )
    other_document = forms.FileField(
        required=False,
        label='Other Supporting Document (Optional)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )

    def __init__(self, *args, haji_instance=None, booking_instance=None, **kwargs):
        self.haji_instance = haji_instance
        self.booking_instance = booking_instance
        super().__init__(*args, **kwargs)

        active_qs = Package.objects.filter(is_active=True)
        if booking_instance and booking_instance.package_id:
            active_qs = active_qs | Package.objects.filter(pk=booking_instance.package_id)
        self.fields['package'].queryset = active_qs.distinct().order_by('name')

        if booking_instance is None and haji_instance is not None:
            # Editing Haji without an active booking yet -> keep booking fields optional
            for bfield in ('package', 'package_rate', 'agreement_amount', 'room_sharing', 'booking_date'):
                self.fields[bfield].required = False

        if not self.is_bound and haji_instance is not None:
            self.initial.update({
                'full_name': haji_instance.full_name,
                'surname': haji_instance.surname,
                'date_of_birth': haji_instance.date_of_birth,
                'place_of_birth': haji_instance.place_of_birth,
                'contact_number': haji_instance.contact_number,
                'emergency_contact_number': haji_instance.emergency_contact_number,
                'full_address': haji_instance.full_address,
                'passport_number': haji_instance.passport_number,
                'passport_issue_date': haji_instance.passport_issue_date,
                'passport_issue_place': haji_instance.passport_issue_place,
                'passport_expiry_date': haji_instance.passport_expiry_date,
                'pan_number': haji_instance.pan_number,
                'aadhaar_number': haji_instance.aadhaar_number,
                'departure_place': haji_instance.departure_place,
                'arrival_place': haji_instance.arrival_place,
                'tentative_departure_date': haji_instance.tentative_departure_date,
                'tentative_arrival_date': haji_instance.tentative_arrival_date,
            })
            if booking_instance is not None:
                self.initial.update({
                    'package': booking_instance.package_id,
                    'package_rate': booking_instance.package_rate_snapshot,
                    'agreement_amount': booking_instance.agreement_amount,
                    'room_sharing': booking_instance.room_sharing,
                    'booking_date': booking_instance.booking_date,
                    'booking_remarks': booking_instance.booking_remarks,
                })

    def clean_contact_number(self):
        return _clean_phone(self.cleaned_data.get('contact_number'), 'Contact number')

    def clean_emergency_contact_number(self):
        val = self.cleaned_data.get('emergency_contact_number')
        if val:
            return _clean_phone(val, 'Emergency contact number')
        return ''

    def clean_passport_number(self):
        val = (self.cleaned_data.get('passport_number') or '').strip().upper()
        if val:
            qs = Haji.objects.filter(passport_number__iexact=val)
            if self.haji_instance and self.haji_instance.pk:
                qs = qs.exclude(pk=self.haji_instance.pk)
            if qs.exists():
                raise ValidationError('A Haji with this passport number is already registered.')
        return val

    def clean_pan_number(self):
        val = (self.cleaned_data.get('pan_number') or '').strip().upper()
        if val and not re.match(r'^[A-Z]{5}[0-9]{4}[A-Z]$', val):
            raise ValidationError('Invalid PAN format. Expected 10 characters like ABCDE1234F.')
        return val

    def clean_aadhaar_number(self):
        val = (self.cleaned_data.get('aadhaar_number') or '').strip()
        if val:
            digits = re.sub(r'\D', '', val)
            if len(digits) != 12:
                raise ValidationError('Aadhaar number must be exactly 12 digits.')
            return digits
        return ''

    def clean(self):
        cleaned = super().clean()

        dob = cleaned.get('date_of_birth')
        if dob and dob > timezone.localdate():
            self.add_error('date_of_birth', 'Date of birth cannot be in the future.')

        issue_date = cleaned.get('passport_issue_date')
        expiry_date = cleaned.get('passport_expiry_date')
        if issue_date and expiry_date and issue_date > expiry_date:
            self.add_error('passport_issue_date', 'Date of Issue cannot be later than Date of Expiry.')
            self.add_error('passport_expiry_date', 'Date of Expiry must be on or after Date of Issue.')

        dep_date = cleaned.get('tentative_departure_date')
        arr_date = cleaned.get('tentative_arrival_date')
        if dep_date and arr_date and arr_date < dep_date:
            self.add_error('tentative_arrival_date', 'Tentative Arrival Date cannot be earlier than Tentative Departure Date.')

        self.verified_mimes = {}
        file_fields = [
            ('photo', True),
            ('passport_document', False),
            ('aadhaar_document', False),
            ('payment_receipt_document', False),
            ('other_document', False),
        ]
        for fname, img_only in file_fields:
            f = cleaned.get(fname)
            if f:
                try:
                    self.verified_mimes[fname] = validate_uploaded_file(f, image_only=img_only)
                except ValidationError as exc:
                    self.add_error(fname, exc)
        return cleaned


class HajiTravelUpdateForm(forms.ModelForm):
    """Focused form for updating tentative travel and flight details on schedule changes."""

    class Meta:
        model = Haji
        fields = [
            'departure_place',
            'arrival_place',
            'tentative_departure_date',
            'tentative_arrival_date',
        ]
        widgets = {
            'departure_place': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Mumbai (BOM)'}),
            'arrival_place': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Jeddah (JED)'}),
            'tentative_departure_date': forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
            'tentative_arrival_date': forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
        }

    def clean(self):
        cleaned = super().clean()
        dep_date = cleaned.get('tentative_departure_date')
        arr_date = cleaned.get('tentative_arrival_date')
        if dep_date and arr_date and arr_date < dep_date:
            self.add_error('tentative_arrival_date', 'Tentative Arrival Date cannot be earlier than Tentative Departure Date.')
        return cleaned
