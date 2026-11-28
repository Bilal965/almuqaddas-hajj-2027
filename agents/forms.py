"""Forms for Agent registration and editing with standardized phone validation."""
from django import forms
from agents.models import Agent
from hajis.validators import normalize_phone_number


class AgentForm(forms.ModelForm):
    class Meta:
        model = Agent
        fields = [
            'name',
            'contact_number',
            'alternate_contact_number',
            'email',
            'address',
            'agency_name',
            'is_active',
            'remarks',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Maulana Farooq'}),
            'contact_number': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. +91 9876543210'}),
            'alternate_contact_number': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Optional alternate phone'}),
            'email': forms.EmailInput(attrs={'class': 'md3-input', 'placeholder': 'agent@example.com'}),
            'address': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2, 'placeholder': 'Office or residential address'}),
            'agency_name': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'Sub-agency / company name'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
            'remarks': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2, 'placeholder': 'Commission / notes...'}),
        }
        labels = {
            'name': 'Agent Name',
            'contact_number': 'Agent Contact Number',
            'alternate_contact_number': 'Alternate Contact Number',
            'email': 'Agent Email',
            'address': 'Agent Address',
            'agency_name': 'Agent Company / Agency Name',
            'is_active': 'Active Agent',
            'remarks': 'Agent Remarks',
        }

    def clean_contact_number(self):
        return normalize_phone_number(self.cleaned_data.get('contact_number'), default_country='India')

    def clean_alternate_contact_number(self):
        val = (self.cleaned_data.get('alternate_contact_number') or '').strip()
        if val:
            return normalize_phone_number(val, default_country='India')
        return ''
