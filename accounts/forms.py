"""Forms for authentication, user management, and company settings."""
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordChangeForm, PasswordResetForm, SetPasswordForm
from accounts.models import CompanySettings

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
        if user.role == CustomUser.ROLE_SUPER_ADMIN:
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
            'company_name',
            'tagline',
            'office_address',
            'contact_phone',
            'contact_email',
            'gst_or_reg_no',
            'bank_details',
            'receipt_footer_note',
        ]
        widgets = {
            'company_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'tagline': forms.TextInput(attrs={'class': 'md3-input'}),
            'office_address': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
            'contact_phone': forms.TextInput(attrs={'class': 'md3-input'}),
            'contact_email': forms.EmailInput(attrs={'class': 'md3-input'}),
            'gst_or_reg_no': forms.TextInput(attrs={'class': 'md3-input'}),
            'bank_details': forms.Textarea(attrs={'class': 'md3-input', 'rows': 3}),
            'receipt_footer_note': forms.TextInput(attrs={'class': 'md3-input'}),
        }
