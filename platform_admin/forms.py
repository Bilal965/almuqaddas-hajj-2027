"""Forms for Platform Super Admin Panel: company provisioning, plans, domains, billing, and settings."""
from django import forms
from platform_core.models import Company, GlobalPlatformSettings, TenantDomain
from subscriptions.models import CompanySubscription, SubscriptionInvoice, SubscriptionPlan


class PlatformLoginForm(forms.Form):
    identifier = forms.CharField(
        label='Platform Username or Email',
        max_length=150,
        widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'platformadmin', 'autofocus': True}),
    )
    password = forms.CharField(
        label='Password',
        widget=forms.PasswordInput(attrs={'class': 'md3-input', 'id': 'id_platform_password', 'placeholder': 'Enter password'}),
    )


class CompanyProvisionForm(forms.Form):
    name = forms.CharField(max_length=150, label='Company Name', widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Makkah Caravan Travels'}))
    short_name = forms.CharField(max_length=60, required=False, label='Short Name', widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Makkah Caravan'}))
    slug = forms.SlugField(max_length=40, label='Tenant Identifier (Slug)', widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. makkah_caravan'}))
    subdomain = forms.SlugField(max_length=60, label='Portal Subdomain', widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. makkahcaravan'}))
    official_email = forms.EmailField(label='Official Company Email', widget=forms.EmailInput(attrs={'class': 'md3-input'}))
    phone = forms.CharField(max_length=30, required=False, label='Contact Phone', widget=forms.TextInput(attrs={'class': 'md3-input'}))
    website = forms.URLField(required=False, label='Company Website', widget=forms.URLInput(attrs={'class': 'md3-input'}))
    country = forms.CharField(max_length=100, initial='India', label='Country', widget=forms.TextInput(attrs={'class': 'md3-input'}))

    plan = forms.ModelChoiceField(
        queryset=SubscriptionPlan.objects.filter(is_active=True),
        required=False,
        label='Subscription Plan',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )
    subscription_status = forms.ChoiceField(
        choices=CompanySubscription.STATUS_CHOICES,
        initial=CompanySubscription.STATUS_TRIAL,
        label='Initial Subscription Status',
        widget=forms.Select(attrs={'class': 'md3-select'}),
    )

    primary_color = forms.CharField(max_length=20, initial='#0F3D7A', label='Primary Brand Color', widget=forms.TextInput(attrs={'class': 'md3-input', 'type': 'color'}))
    secondary_color = forms.CharField(max_length=20, initial='#1E293B', label='Secondary Brand Color', widget=forms.TextInput(attrs={'class': 'md3-input', 'type': 'color'}))
    logo = forms.ImageField(required=False, label='Company Logo (Optional)', widget=forms.ClearableFileInput(attrs={'class': 'md3-file-input'}))
    custom_domain = forms.CharField(max_length=253, required=False, label='Custom Domain (Optional)', widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'crm.agencydomain.com'}))

    admin_username = forms.CharField(max_length=150, initial='admin', label='Initial Company Admin Username', widget=forms.TextInput(attrs={'class': 'md3-input'}))
    admin_full_name = forms.CharField(max_length=150, required=False, label='Company Admin Full Name', widget=forms.TextInput(attrs={'class': 'md3-input'}))
    admin_email = forms.EmailField(required=False, label='Company Admin Email', widget=forms.EmailInput(attrs={'class': 'md3-input'}))
    admin_password = forms.CharField(min_length=8, label='Initial Admin Password', widget=forms.PasswordInput(attrs={'class': 'md3-input'}))


class CompanyEditForm(forms.ModelForm):
    class Meta:
        model = Company
        fields = ['name', 'short_name', 'website', 'official_email', 'phone', 'country', 'status']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'md3-input'}),
            'short_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'website': forms.URLInput(attrs={'class': 'md3-input'}),
            'official_email': forms.EmailInput(attrs={'class': 'md3-input'}),
            'phone': forms.TextInput(attrs={'class': 'md3-input'}),
            'country': forms.TextInput(attrs={'class': 'md3-input'}),
            'status': forms.Select(attrs={'class': 'md3-select'}),
        }


class ResetCompanyAdminPasswordForm(forms.Form):
    username = forms.CharField(max_length=150, label='Company Admin Username', widget=forms.TextInput(attrs={'class': 'md3-input'}))
    new_password = forms.CharField(min_length=8, label='New Password', widget=forms.PasswordInput(attrs={'class': 'md3-input'}))


class SubscriptionPlanForm(forms.ModelForm):
    modules_csv = forms.CharField(
        required=False,
        initial='hajis, packages, payments, reports, documents, audit',
        label='Available Modules (comma-separated)',
        widget=forms.TextInput(attrs={'class': 'md3-input'}),
    )

    class Meta:
        model = SubscriptionPlan
        fields = [
            'name', 'code', 'monthly_price', 'annual_price',
            'max_users', 'max_hajis', 'storage_limit_mb',
            'duration_days', 'trial_days', 'description', 'is_active',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'class': 'md3-input'}),
            'code': forms.TextInput(attrs={'class': 'md3-input'}),
            'monthly_price': forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01'}),
            'annual_price': forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01'}),
            'max_users': forms.NumberInput(attrs={'class': 'md3-input', 'min': '1'}),
            'max_hajis': forms.NumberInput(attrs={'class': 'md3-input', 'min': '1'}),
            'storage_limit_mb': forms.NumberInput(attrs={'class': 'md3-input', 'min': '100'}),
            'duration_days': forms.NumberInput(attrs={'class': 'md3-input', 'min': '1'}),
            'trial_days': forms.NumberInput(attrs={'class': 'md3-input', 'min': '0'}),
            'description': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
            'is_active': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and self.instance.available_modules:
            self.initial['modules_csv'] = ', '.join(self.instance.available_modules)

    def save(self, commit=True):
        obj = super().save(commit=False)
        raw = self.cleaned_data.get('modules_csv', '')
        obj.available_modules = [m.strip() for m in raw.split(',') if m.strip()]
        if commit:
            obj.save()
        return obj


class CompanySubscriptionManageForm(forms.ModelForm):
    class Meta:
        model = CompanySubscription
        fields = ['plan', 'billing_cycle', 'status', 'end_date', 'auto_renew', 'notes']
        widgets = {
            'plan': forms.Select(attrs={'class': 'md3-select'}),
            'billing_cycle': forms.Select(attrs={'class': 'md3-select'}),
            'status': forms.Select(attrs={'class': 'md3-select'}),
            'end_date': forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
            'auto_renew': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
            'notes': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
        }


class SubscriptionInvoiceForm(forms.ModelForm):
    class Meta:
        model = SubscriptionInvoice
        fields = ['company', 'amount', 'due_date', 'status', 'payment_reference', 'notes']
        widgets = {
            'company': forms.Select(attrs={'class': 'md3-select'}),
            'amount': forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01'}),
            'due_date': forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
            'status': forms.Select(attrs={'class': 'md3-select'}),
            'payment_reference': forms.TextInput(attrs={'class': 'md3-input'}),
            'notes': forms.TextInput(attrs={'class': 'md3-input'}),
        }


class TenantDomainForm(forms.Form):
    company = forms.ModelChoiceField(queryset=Company.objects.all(), widget=forms.Select(attrs={'class': 'md3-select'}))
    domain = forms.CharField(max_length=253, label='Domain Hostname', widget=forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'crm.exampletravel.com'}))
    domain_type = forms.ChoiceField(choices=TenantDomain.TYPE_CHOICES, initial=TenantDomain.TYPE_CUSTOM, widget=forms.Select(attrs={'class': 'md3-select'}))
    is_primary = forms.BooleanField(required=False, widget=forms.CheckboxInput(attrs={'class': 'md3-checkbox'}))
    is_verified = forms.BooleanField(required=False, initial=True, widget=forms.CheckboxInput(attrs={'class': 'md3-checkbox'}))


class GlobalPlatformSettingsForm(forms.ModelForm):
    class Meta:
        model = GlobalPlatformSettings
        fields = ['platform_name', 'platform_domain', 'default_trial_days', 'support_email', 'allow_custom_domains', 'enforce_https']
        widgets = {
            'platform_name': forms.TextInput(attrs={'class': 'md3-input'}),
            'platform_domain': forms.TextInput(attrs={'class': 'md3-input'}),
            'default_trial_days': forms.NumberInput(attrs={'class': 'md3-input', 'min': '0'}),
            'support_email': forms.EmailInput(attrs={'class': 'md3-input'}),
            'allow_custom_domains': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
            'enforce_https': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
        }
