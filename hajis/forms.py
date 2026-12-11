"""Forms and server-side validation for Haji registration, OCR verification, and editing."""
import json
import re
from decimal import Decimal
from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from agents.models import Agent
from bookings.forms import AgentChoiceField
from bookings.models import Booking
from documents.validators import validate_uploaded_file
from hajis.models import Haji
from hajis.validators import (
    DUPLICATE_AADHAAR_MSG,
    DUPLICATE_CONTACT_MSG,
    DUPLICATE_PAN_MSG,
    DUPLICATE_PASSPORT_MSG,
    compute_sensitive_hash,
    get_passport_frontend_rules,
    normalize_aadhaar,
    normalize_pan,
    normalize_passport,
    normalize_phone_number,
)
from packages.models import Package


def _clean_phone(value, field_label='Contact number'):
    if not value:
        return ''
    digits = re.sub(r'\D', '', value)
    if len(digits) < 10 or len(digits) > 15:
        raise ValidationError(f'{field_label} must contain between 10 and 15 digits.')
    return value.strip()


def validate_pin_for_country(pin_code, country):
    """Validate PIN / postal code format according to country (supports international addresses)."""
    pin = (pin_code or '').strip()
    if not pin:
        return ''
    c = (country or 'India').strip().lower()
    if c in ('india', 'in'):
        if not re.match(r'^[1-9][0-9]{5}$', pin):
            raise ValidationError('Indian PIN Code must be 6 digits and cannot start with 0 (e.g. 400003).')
    elif c in ('saudi arabia', 'ksa', 'sa'):
        if not re.match(r'^[0-9]{5}$', pin):
            raise ValidationError('Saudi Arabia postal code must be 5 digits.')
    elif c in ('usa', 'united states', 'united states of america', 'us'):
        if not re.match(r'^\d{5}(-\d{4})?$', pin):
            raise ValidationError('US ZIP code must be 5 digits or 5+4 digits.')
    elif c in ('uk', 'united kingdom', 'gb'):
        if not re.match(r'^[A-Za-z0-9 ]{5,8}$', pin):
            raise ValidationError('Invalid UK postcode format.')
    else:
        if not re.match(r'^[A-Za-z0-9 \-]{3,12}$', pin):
            raise ValidationError('Postal/PIN code must be 3 to 12 alphanumeric characters.')
    return pin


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
    given_name = forms.CharField(
        max_length=150,
        required=False,
        label='Given Name (Passport)',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Given name from passport'}),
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
    aadhaar_year_of_birth = forms.CharField(
        max_length=4,
        required=False,
        label='Year of Birth (Aadhaar)',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. 1985'}),
    )
    place_of_birth = forms.CharField(
        max_length=150,
        required=False,
        label='Place of Birth',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'City / District / State'}),
    )
    gender = forms.ChoiceField(
        required=False,
        choices=(('', '— Select Gender —'), ('Male', 'Male'), ('Female', 'Female'), ('Other', 'Other')),
        label='Gender',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    nationality = forms.CharField(
        max_length=100,
        required=False,
        label='Nationality',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. India'}),
    )
    father_name = forms.CharField(
        max_length=150,
        required=False,
        label="Father's Name",
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': "Father's full name"}),
    )
    parent_spouse_name = forms.CharField(
        max_length=150,
        required=False,
        label='Parent / Spouse Name',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Parent or spouse name from passport'}),
    )
    contact_number = forms.CharField(
        max_length=20,
        label='Contact Number *',
        widget=forms.TextInput(
            attrs={
                'class': 'md3-input',
                'id': 'id_contact_number',
                'data-unique-field': 'contact_number',
                'placeholder': 'e.g. +91 9876543210',
            }
        ),
    )
    emergency_contact_number = forms.CharField(
        max_length=20,
        required=False,
        label='Emergency Contact Number',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Family / emergency phone'}),
    )
    email = forms.EmailField(
        max_length=254,
        required=False,
        label='Email Address',
        widget=forms.EmailInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. haji@example.com'}),
    )

    # Structured Address Fields
    house_number = forms.CharField(
        max_length=100,
        required=False,
        label='House Number / House Name',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. 45 / Noor Villa'}),
    )
    floor_number = forms.CharField(
        max_length=50,
        required=False,
        label='Floor Number',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. 2nd Floor'}),
    )
    street_building = forms.CharField(
        max_length=200,
        required=False,
        label='Street / Building Name',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Al Ezz Shopping Arcade'}),
    )
    area_locality = forms.CharField(
        max_length=150,
        required=False,
        label='Area / Locality',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Bhendi Bazar'}),
    )
    city = forms.CharField(
        max_length=100,
        label='City',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Mumbai'}),
    )
    district = forms.CharField(
        max_length=100,
        required=False,
        label='District',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Mumbai City'}),
    )
    state = forms.CharField(
        max_length=100,
        required=False,
        label='State / Province',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Maharashtra'}),
    )
    pin_code = forms.CharField(
        max_length=20,
        required=False,
        label='PIN / Postal Code',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. 400003'}),
    )
    country = forms.CharField(
        max_length=100,
        initial='India',
        label='Country',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. India'}),
    )

    # Identity & Passport Information
    passport_number = forms.CharField(
        max_length=30,
        required=True,
        label='Passport Number *',
        widget=forms.TextInput(
            attrs={
                'class': 'md3-input text-uppercase',
                'id': 'id_passport_number',
                'data-unique-field': 'passport_number',
                'placeholder': 'e.g. V2792612 or VA792612',
            }
        ),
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
        widget=forms.TextInput(
            attrs={
                'class': 'md3-input text-uppercase',
                'id': 'id_pan_number',
                'data-unique-field': 'pan_number',
                'placeholder': 'e.g. ABCDE1234F (Optional)',
            }
        ),
    )
    pan_holder_name = forms.CharField(
        max_length=200,
        required=False,
        label='Name as per PAN Card',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Optional'}),
    )
    pan_father_name = forms.CharField(
        max_length=200,
        required=False,
        label="Father's Name as per PAN",
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Optional'}),
    )
    pan_dob = forms.DateField(
        required=False,
        label='Date of Birth as per PAN',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    pan_verification_status = forms.ChoiceField(
        required=False,
        choices=(('', '— Select Status —'), ('Pending', 'Pending'), ('Verified', 'Verified'), ('Not Applicable', 'Not Applicable')),
        label='PAN Verification Status',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    pan_document = forms.FileField(
        required=False,
        label='PAN Card Front (PDF / Image)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )
    aadhaar_number = forms.CharField(
        max_length=16,
        required=False,
        label='Aadhaar Number',
        widget=forms.TextInput(
            attrs={
                'class': 'md3-input',
                'id': 'id_aadhaar_number',
                'data-unique-field': 'aadhaar_number',
                'placeholder': '12-digit Aadhaar number (Optional)',
            }
        ),
    )
    aadhaar_holder_name = forms.CharField(
        max_length=200,
        required=False,
        label='Name as per Aadhaar',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Optional'}),
    )
    aadhaar_dob = forms.DateField(
        required=False,
        label='Date of Birth as per Aadhaar',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    aadhaar_gender = forms.ChoiceField(
        required=False,
        choices=(('', '— Select Gender —'), ('Male', 'Male'), ('Female', 'Female'), ('Other', 'Other')),
        label='Gender as per Aadhaar',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    aadhaar_address = forms.CharField(
        required=False,
        label='Address as per Aadhaar',
        widget=forms.Textarea(attrs={'class': 'md3-input', 'rows': 2, 'placeholder': 'Optional full address on Aadhaar'}),
    )
    aadhaar_verification_status = forms.ChoiceField(
        required=False,
        choices=(('', '— Select Status —'), ('Pending', 'Pending'), ('Verified', 'Verified'), ('Not Applicable', 'Not Applicable')),
        label='Aadhaar Verification Status',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    aadhaar_front_document = forms.FileField(
        required=False,
        label='Aadhaar Front (PDF / Image)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )
    aadhaar_back_document = forms.FileField(
        required=False,
        label='Aadhaar Back (PDF / Image)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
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

    # Document Verification & Operational Status Checklist
    aadhaar_linked_status = forms.ChoiceField(
        choices=Haji.VERIFICATION_STATUS_CHOICES,
        initial=Haji.VERIFY_PENDING,
        required=False,
        label='Aadhaar Linked Status',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    pan_linked_status = forms.ChoiceField(
        choices=Haji.VERIFICATION_STATUS_CHOICES,
        initial=Haji.VERIFY_PENDING,
        required=False,
        label='PAN Linked Status',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    is_vaccinated = forms.BooleanField(
        required=False,
        label='Is Haji Vaccinated?',
        widget=forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
    )
    vaccination_date = forms.DateField(
        required=False,
        label='Vaccination Date',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    vaccination_certificate = forms.FileField(
        required=False,
        label='Vaccination Certificate (PDF / Image)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )
    vaccination_remarks = forms.CharField(
        required=False,
        label='Vaccination Remarks',
        widget=forms.Textarea(attrs={'class': 'md3-input', 'rows': 2, 'placeholder': 'Vaccine type, dose notes...'}),
    )
    welcome_kit_received = forms.BooleanField(
        required=False,
        label='Welcome Kit Received?',
        widget=forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
    )
    welcome_kit_date = forms.DateField(
        required=False,
        label='Welcome Kit Received Date',
        widget=forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
    )
    welcome_kit_handed_by = forms.CharField(
        max_length=150,
        required=False,
        label='Handed Over By (Staff Name)',
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Staff member name'}),
    )
    welcome_kit_remarks = forms.CharField(
        required=False,
        label='Welcome Kit Remarks',
        widget=forms.Textarea(attrs={'class': 'md3-input', 'rows': 2, 'placeholder': 'Kit items / branch handover note...'}),
    )

    # Agent Information (Optional)
    agent = AgentChoiceField(
        queryset=Agent.objects.none(),
        required=False,
        empty_label='— Optional: Select Active Agent —',
        label='Select Agent (Optional)',
        widget=forms.Select(attrs={'class': 'md3-select', 'id': 'id_agent'}),
    )
    agent_contact_display = forms.CharField(
        required=False,
        disabled=True,
        label='Agent Contact Number',
        widget=forms.TextInput(
            attrs={
                'class': 'md3-input',
                'id': 'id_agent_contact_display',
                'readonly': 'readonly',
                'placeholder': 'Auto-displayed from Agent record',
            }
        ),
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

    # OCR Draft & Staff Verification Tracking
    draft_key = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={'id': 'id_draft_key'}),
    )
    ocr_verification_json = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={'id': 'id_ocr_verification_json'}),
    )
    confirm_ocr_identity = forms.BooleanField(
        required=False,
        label='I have reviewed and confirmed all OCR-extracted critical identity fields (Name, Passport Number, Date of Birth, PAN Number, Aadhaar Number).',
        widget=forms.CheckboxInput(attrs={'class': 'md3-checkbox', 'id': 'id_confirm_ocr_identity'}),
    )

    def __init__(self, *args, haji_instance=None, booking_instance=None, user=None, **kwargs):
        self.haji_instance = haji_instance
        self.booking_instance = booking_instance
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields['passport_number'].widget.attrs['data-passport-rules'] = json.dumps(
            get_passport_frontend_rules()
        )

        active_qs = Package.objects.filter(is_active=True)
        if booking_instance and booking_instance.package_id:
            active_qs = active_qs | Package.objects.filter(pk=booking_instance.package_id)
        self.fields['package'].queryset = active_qs.distinct().order_by('name')

        if user and user.can_assign_inactive_agent and haji_instance is not None:
            agent_qs = Agent.objects.all()
        elif booking_instance and booking_instance.agent_id:
            agent_qs = Agent.objects.filter(Q(is_active=True) | Q(pk=booking_instance.agent_id))
        else:
            agent_qs = Agent.objects.filter(is_active=True)
        self.fields['agent'].queryset = agent_qs.distinct().order_by('-is_active', 'name')

        if booking_instance is None and haji_instance is not None:
            # Editing Haji without an active booking yet -> keep booking & agent fields optional
            for bfield in ('agent', 'package', 'package_rate', 'agreement_amount', 'room_sharing', 'booking_date'):
                self.fields[bfield].required = False

        if not self.is_bound and haji_instance is not None:
            self.initial.update({
                'full_name': haji_instance.full_name,
                'given_name': haji_instance.given_name,
                'surname': haji_instance.surname,
                'date_of_birth': haji_instance.date_of_birth,
                'aadhaar_year_of_birth': haji_instance.aadhaar_year_of_birth,
                'place_of_birth': haji_instance.place_of_birth,
                'gender': haji_instance.gender,
                'nationality': haji_instance.nationality,
                'father_name': haji_instance.father_name,
                'parent_spouse_name': haji_instance.parent_spouse_name,
                'contact_number': haji_instance.contact_number,
                'emergency_contact_number': haji_instance.emergency_contact_number,
                'email': haji_instance.email,
                'house_number': haji_instance.house_number,
                'floor_number': haji_instance.floor_number,
                'street_building': haji_instance.street_building,
                'area_locality': haji_instance.area_locality,
                'city': haji_instance.city,
                'district': haji_instance.district,
                'state': haji_instance.state,
                'pin_code': haji_instance.pin_code,
                'country': haji_instance.country or 'India',
                'passport_number': haji_instance.passport_number,
                'passport_issue_date': haji_instance.passport_issue_date,
                'passport_issue_place': haji_instance.passport_issue_place,
                'passport_expiry_date': haji_instance.passport_expiry_date,
                'pan_number': haji_instance.pan_number,
                'pan_holder_name': haji_instance.pan_holder_name,
                'pan_father_name': haji_instance.pan_father_name,
                'pan_dob': haji_instance.pan_dob,
                'pan_verification_status': haji_instance.pan_verification_status,
                'aadhaar_number': haji_instance.decrypted_aadhaar or haji_instance.aadhaar_number,
                'aadhaar_holder_name': haji_instance.aadhaar_holder_name,
                'aadhaar_dob': haji_instance.aadhaar_dob,
                'aadhaar_gender': haji_instance.aadhaar_gender,
                'aadhaar_address': haji_instance.aadhaar_address,
                'aadhaar_verification_status': haji_instance.aadhaar_verification_status,
                'departure_place': haji_instance.departure_place,
                'arrival_place': haji_instance.arrival_place,
                'tentative_departure_date': haji_instance.tentative_departure_date,
                'tentative_arrival_date': haji_instance.tentative_arrival_date,
                'aadhaar_linked_status': haji_instance.aadhaar_linked_status,
                'pan_linked_status': haji_instance.pan_linked_status,
                'is_vaccinated': haji_instance.is_vaccinated,
                'vaccination_date': haji_instance.vaccination_date,
                'vaccination_remarks': haji_instance.vaccination_remarks,
                'welcome_kit_received': haji_instance.welcome_kit_received,
                'welcome_kit_date': haji_instance.welcome_kit_date,
                'welcome_kit_handed_by': haji_instance.welcome_kit_handed_by,
                'welcome_kit_remarks': haji_instance.welcome_kit_remarks,
            })
            if booking_instance is not None:
                self.initial.update({
                    'agent': booking_instance.agent_id,
                    'agent_contact_display': booking_instance.agent.contact_number if booking_instance.agent_id else '',
                    'package': booking_instance.package_id,
                    'package_rate': booking_instance.package_rate_snapshot,
                    'agreement_amount': booking_instance.agreement_amount,
                    'room_sharing': booking_instance.room_sharing,
                    'booking_date': booking_instance.booking_date,
                    'booking_remarks': booking_instance.booking_remarks,
                })

    def clean_agent(self):
        agent = self.cleaned_data.get('agent')
        if not agent:
            if self.fields['agent'].required:
                raise ValidationError('Please select an active agent.')
            return None
        existing_agent_id = (
            self.booking_instance.agent_id
            if (self.booking_instance and self.booking_instance.pk)
            else None
        )
        if not agent.is_active and agent.pk != existing_agent_id:
            if not (self.user and self.user.can_assign_inactive_agent):
                raise ValidationError(
                    'Inactive agents cannot be assigned to new registrations unless explicitly permitted.'
                )
        return agent

    def clean_emergency_contact_number(self):
        val = self.cleaned_data.get('emergency_contact_number')
        if val:
            return _clean_phone(val, 'Emergency contact number')
        return ''

    def clean(self):
        cleaned = super().clean()
        country = (cleaned.get('country') or 'India').strip() or 'India'
        exclude_pk = self.haji_instance.pk if (self.haji_instance and self.haji_instance.pk) else None

        def _base_qs():
            qs = Haji.objects.all()
            return qs.exclude(pk=exclude_pk) if exclude_pk else qs

        # 1. Contact Number normalization + uniqueness
        raw_contact = (cleaned.get('contact_number') or '').strip()
        if raw_contact:
            try:
                norm_contact = normalize_phone_number(raw_contact, default_country=country)
                if _base_qs().filter(normalized_contact=norm_contact).exists():
                    self.add_error('contact_number', DUPLICATE_CONTACT_MSG)
                else:
                    cleaned['contact_number'] = raw_contact
                    cleaned['_normalized_contact'] = norm_contact
            except ValidationError as exc:
                self.add_error('contact_number', exc)

        # 2. Passport Number normalization + uniqueness
        raw_passport = (cleaned.get('passport_number') or '').strip()
        if raw_passport:
            try:
                norm_passport = normalize_passport(raw_passport, country=country)
                p_hash = compute_sensitive_hash(norm_passport)
                if _base_qs().filter(Q(passport_hash=p_hash) | Q(passport_number__iexact=norm_passport)).exists():
                    self.add_error('passport_number', DUPLICATE_PASSPORT_MSG)
                else:
                    cleaned['passport_number'] = norm_passport
            except ValidationError as exc:
                self.add_error('passport_number', exc)

        # 3. PAN Number normalization + uniqueness
        raw_pan = (cleaned.get('pan_number') or '').strip()
        if raw_pan:
            try:
                norm_pan = normalize_pan(raw_pan)
                pan_h = compute_sensitive_hash(norm_pan)
                if _base_qs().filter(Q(pan_hash=pan_h) | Q(pan_number__iexact=norm_pan)).exists():
                    self.add_error('pan_number', DUPLICATE_PAN_MSG)
                else:
                    cleaned['pan_number'] = norm_pan
            except ValidationError as exc:
                self.add_error('pan_number', exc)

        # 4. Aadhaar Number normalization + uniqueness
        raw_aadhaar = (cleaned.get('aadhaar_number') or '').strip()
        if raw_aadhaar:
            try:
                norm_aadhaar = normalize_aadhaar(raw_aadhaar)
                aadhaar_h = compute_sensitive_hash(norm_aadhaar)
                if _base_qs().filter(aadhaar_hash=aadhaar_h).exists():
                    self.add_error('aadhaar_number', DUPLICATE_AADHAAR_MSG)
                else:
                    cleaned['aadhaar_number'] = norm_aadhaar
            except ValidationError as exc:
                self.add_error('aadhaar_number', exc)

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

        pin = cleaned.get('pin_code')
        if pin:
            try:
                cleaned['pin_code'] = validate_pin_for_country(pin, country)
            except ValidationError as exc:
                self.add_error('pin_code', exc)

        self.verified_mimes = {}
        file_fields = [
            ('photo', True),
            ('passport_document', False),
            ('pan_document', False),
            ('aadhaar_document', False),
            ('aadhaar_front_document', False),
            ('aadhaar_back_document', False),
            ('vaccination_certificate', False),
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

        # Require explicit staff confirmation if OCR populated any critical identity field that remains unconfirmed (AMBER)
        raw_ver_json = (cleaned.get('ocr_verification_json') or '').strip()
        if raw_ver_json:
            try:
                ver_map = json.loads(raw_ver_json)
            except ValueError:
                ver_map = {}
            critical_fields = ('full_name', 'surname', 'passport_number', 'date_of_birth', 'pan_number', 'aadhaar_number')
            unverified_critical = [
                f for f in critical_fields
                if isinstance(ver_map.get(f), dict) and ver_map[f].get('status') == 'AMBER'
            ]
            if unverified_critical and not cleaned.get('confirm_ocr_identity'):
                self.add_error(
                    'confirm_ocr_identity',
                    'Please review and confirm all OCR-extracted critical identity details before submitting.',
                )
        return cleaned


class HajiChecklistUpdateForm(forms.ModelForm):
    """Form for updating Aadhaar/PAN verification, Vaccination, and Welcome Kit status on Profile."""

    vaccination_certificate = forms.FileField(
        required=False,
        label='Upload Vaccination Certificate (Optional)',
        widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.jpg,.jpeg,.png,.webp,.pdf'}),
    )

    class Meta:
        model = Haji
        fields = [
            'aadhaar_linked_status',
            'pan_linked_status',
            'is_vaccinated',
            'vaccination_date',
            'vaccination_remarks',
            'welcome_kit_received',
            'welcome_kit_date',
            'welcome_kit_handed_by',
            'welcome_kit_remarks',
        ]
        widgets = {
            'aadhaar_linked_status': forms.Select(attrs={'class': 'md3-select'}),
            'pan_linked_status': forms.Select(attrs={'class': 'md3-select'}),
            'is_vaccinated': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
            'vaccination_date': forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
            'vaccination_remarks': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
            'welcome_kit_received': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
            'welcome_kit_date': forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
            'welcome_kit_handed_by': forms.TextInput(attrs={'class': 'md3-input'}),
            'welcome_kit_remarks': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
        }

    def clean(self):
        cleaned = super().clean()
        cert = cleaned.get('vaccination_certificate')
        if cert:
            cleaned['cert_mime'] = validate_uploaded_file(cert, image_only=False)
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
