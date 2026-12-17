"""Forms for authentication, user management, and white-label company admin panel."""
import re
from django import forms
from django.core.exceptions import ValidationError
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordChangeForm, PasswordResetForm, SetPasswordForm
from accounts.models import CompanySettings
from documents.validators import validate_uploaded_file

CustomUser = get_user_model()


class LoginForm(forms.Form):
    identifier = forms.CharField(
        label='Username or Email',
        max_length=150,
        widget=forms.TextInput(attrs={
            'class': 'md3-input',
            'placeholder': 'Enter username or email address',
            'autocomplete': 'username',
            'autofocus': True,
        }),
    )
    password = forms.CharField(
        label='Password',
        widget=forms.PasswordInput(attrs={
            'class': 'md3-input',
            'placeholder': 'Enter your password',
            'autocomplete': 'current-password',
            'id': 'id_password',
        }),
    )
    remember_me = forms.BooleanField(
        required=False,
        label='Remember me on this device',
        widget=forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
    )


class UserCreateForm(forms.ModelForm):
    password = forms.CharField(
        label='Password',
        min_length=8,
        widget=forms.PasswordInput(attrs={'class': 'md3-input', 'placeholder': 'Minimum 8 characters'}),
    )
    confirm_password = forms.CharField(
        label='Confirm Password',
        widget=forms.PasswordInput(attrs={'class': 'md3-input', 'placeholder': 'Re-enter password'}),
    )

    class Meta:
        model = CustomUser
        fields = ['username', 'email', 'first_name', 'last_name', 'role', 'phone', 'branch', 'is_active']
        widgets = {
            'username': forms.TextInput(attrs={'class': 'md3-input'}),
            'email': forms.EmailInput(attrs={'class': 'md3-input'}),
            'first_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'last_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'role': forms.Select(attrs={'class': 'md3-select'}),
            'phone': forms.TextInput(attrs={'class': 'md3-input'}),
            'branch': forms.TextInput(attrs={'class': 'md3-input'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
        }

    def clean(self):
        cleaned = super().clean()
        pw = cleaned.get('password')
        cpw = cleaned.get('confirm_password')
        if pw and cpw and pw != cpw:
            self.add_error('confirm_password', 'Passwords do not match.')
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data['password'])
        if user.role in (CustomUser.ROLE_COMPANY_ADMIN, CustomUser.ROLE_SUPER_ADMIN):
            user.is_staff = True
        if commit:
            user.save()
        return user


class UserEditForm(forms.ModelForm):
    new_password = forms.CharField(
        required=False,
        min_length=8,
        label='Reset Password (Optional)',
        widget=forms.PasswordInput(attrs={'class': 'md3-input', 'placeholder': 'Leave blank to keep current password'}),
    )

    class Meta:
        model = CustomUser
        fields = ['username', 'email', 'first_name', 'last_name', 'role', 'phone', 'branch', 'is_active']
        widgets = {
            'username': forms.TextInput(attrs={'class': 'md3-input'}),
            'email': forms.EmailInput(attrs={'class': 'md3-input'}),
            'first_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'last_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'role': forms.Select(attrs={'class': 'md3-select'}),
            'phone': forms.TextInput(attrs={'class': 'md3-input'}),
            'branch': forms.TextInput(attrs={'class': 'md3-input'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
        }

    def save(self, commit=True):
        user = super().save(commit=False)
        new_pw = self.cleaned_data.get('new_password')
        if new_pw:
            user.set_password(new_pw)
            user.failed_login_attempts = 0
            user.locked_until = None
        if commit:
            user.save()
        return user


class StyledPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({'class': 'md3-input'})


class StyledPasswordResetForm(PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({'class': 'md3-input', 'placeholder': 'Enter your registered email'})


class StyledSetPasswordForm(SetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({'class': 'md3-input'})


class CompanySettingsForm(forms.ModelForm):
    class Meta:
        model = CompanySettings
        fields = [
            # Branding
            'company_name', 'short_name', 'tagline', 'logo', 'favicon',
            'login_logo', 'login_branding_text', 'primary_color', 'secondary_color', 'website',
            # Company Details
            'registered_company_name', 'office_address', 'city', 'state', 'country', 'pin_code',
            'contact_phone', 'alternate_phone', 'official_email', 'support_email',
            'gst_or_reg_no', 'registration_number',
            # Document & Invoice Settings
            'invoice_logo', 'receipt_logo', 'invoice_header', 'receipt_header',
            'authorized_company_details', 'bank_details', 'receipt_footer_note', 'pdf_branding_note',
            # System & Passport Settings
            'default_currency', 'date_format', 'time_zone', 'financial_year', 'default_country',
            'max_upload_mb', 'max_bulk_import_rows',
            'passport_strict_validation', 'passport_allow_old_format',
            'passport_allow_new_format', 'passport_custom_patterns',
            # Welcome Kit OTP & SMS Settings
            'welcome_kit_otp_expiry_minutes', 'welcome_kit_otp_max_attempts',
            'welcome_kit_otp_resend_cooldown_seconds', 'welcome_kit_otp_rate_limit_window_minutes',
            'welcome_kit_otp_max_requests_per_window', 'welcome_kit_sms_sender_id',
            'welcome_kit_sms_template_id',
        ]
        widgets = {
            'company_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'short_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'tagline': forms.TextInput(attrs={'class': 'md3-input'}),
            'logo': forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.png,.jpg,.jpeg,.webp'}),
            'favicon': forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.png,.jpg,.jpeg,.webp'}),
            'login_logo': forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.png,.jpg,.jpeg,.webp'}),
            'login_branding_text': forms.TextInput(attrs={'class': 'md3-input'}),
            'primary_color': forms.TextInput(attrs={'class': 'md3-input', 'type': 'color'}),
            'secondary_color': forms.TextInput(attrs={'class': 'md3-input', 'type': 'color'}),
            'website': forms.URLInput(attrs={'class': 'md3-input'}),
            'registered_company_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'office_address': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
            'city': forms.TextInput(attrs={'class': 'md3-input'}),
            'state': forms.TextInput(attrs={'class': 'md3-input'}),
            'country': forms.TextInput(attrs={'class': 'md3-input'}),
            'pin_code': forms.TextInput(attrs={'class': 'md3-input'}),
            'contact_phone': forms.TextInput(attrs={'class': 'md3-input'}),
            'alternate_phone': forms.TextInput(attrs={'class': 'md3-input'}),
            'official_email': forms.EmailInput(attrs={'class': 'md3-input'}),
            'support_email': forms.EmailInput(attrs={'class': 'md3-input'}),
            'gst_or_reg_no': forms.TextInput(attrs={'class': 'md3-input'}),
            'registration_number': forms.TextInput(attrs={'class': 'md3-input'}),
            'invoice_logo': forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.png,.jpg,.jpeg,.webp'}),
            'receipt_logo': forms.ClearableFileInput(attrs={'class': 'md3-file-input', 'accept': '.png,.jpg,.jpeg,.webp'}),
            'invoice_header': forms.TextInput(attrs={'class': 'md3-input'}),
            'receipt_header': forms.TextInput(attrs={'class': 'md3-input'}),
            'authorized_company_details': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
            'bank_details': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
            'receipt_footer_note': forms.TextInput(attrs={'class': 'md3-input'}),
            'pdf_branding_note': forms.TextInput(attrs={'class': 'md3-input'}),
            'default_currency': forms.TextInput(attrs={'class': 'md3-input'}),
            'date_format': forms.TextInput(attrs={'class': 'md3-input'}),
            'time_zone': forms.TextInput(attrs={'class': 'md3-input'}),
            'financial_year': forms.TextInput(attrs={'class': 'md3-input'}),
            'default_country': forms.TextInput(attrs={'class': 'md3-input'}),
            'max_upload_mb': forms.NumberInput(attrs={'class': 'md3-input', 'min': '1', 'max': '20'}),
            'max_bulk_import_rows': forms.NumberInput(attrs={'class': 'md3-input', 'min': '50', 'max': '50000'}),
            'passport_strict_validation': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
            'passport_allow_old_format': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
            'passport_allow_new_format': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
            'passport_custom_patterns': forms.TextInput(attrs={
                'class': 'md3-input',
                'placeholder': 'Optional comma-separated regexes, e.g. ^[A-Z]{2}[0-9]{7}$',
            }),
            'welcome_kit_otp_expiry_minutes': forms.NumberInput(attrs={'class': 'md3-input', 'min': '1', 'max': '30'}),
            'welcome_kit_otp_max_attempts': forms.NumberInput(attrs={'class': 'md3-input', 'min': '1', 'max': '15'}),
            'welcome_kit_otp_resend_cooldown_seconds': forms.NumberInput(attrs={'class': 'md3-input', 'min': '15', 'max': '300'}),
            'welcome_kit_otp_rate_limit_window_minutes': forms.NumberInput(attrs={'class': 'md3-input', 'min': '5', 'max': '1440'}),
            'welcome_kit_otp_max_requests_per_window': forms.NumberInput(attrs={'class': 'md3-input', 'min': '1', 'max': '50'}),
            'welcome_kit_sms_sender_id': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Approved DLT Sender ID'}),
            'welcome_kit_sms_template_id': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'DLT / Gateway Template ID'}),
        }

    def clean_passport_custom_patterns(self):
        raw = (self.cleaned_data.get('passport_custom_patterns') or '').strip()
        if not raw:
            return ''
        parts = [p.strip() for p in raw.split(',') if p.strip()]
        for pat in parts:
            try:
                re.compile(pat)
            except re.error as exc:
                raise ValidationError(f'Invalid regex pattern "{pat}": {exc}')
        return ', '.join(parts)

    def clean(self):
        cleaned = super().clean()
        for img_field in ('logo', 'favicon', 'login_logo', 'invoice_logo', 'receipt_logo'):
            f = cleaned.get(img_field)
            if f and hasattr(f, 'read'):
                validate_uploaded_file(f, image_only=True)
        return cleaned
