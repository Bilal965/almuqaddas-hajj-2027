"""Forms for Package management."""
from django import forms
from packages.models import Package


class PackageForm(forms.ModelForm):
    class Meta:
        model = Package
        fields = ['name', 'category', 'duration', 'standard_rate', 'description', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. Deluxe Long Hajj Package'}),
            'category': forms.Select(attrs={'class': 'md3-select'}),
            'duration': forms.TextInput(attrs={'class': 'md3-input', 'placeholder': 'e.g. 40 Days'}),
            'standard_rate': forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01', 'min': '0'}),
            'description': forms.Textarea(attrs={'class': 'md3-input', 'rows': 3, 'placeholder': 'Makkah & Madinah hotel details, transport, meals...'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'md3-checkbox'}),
        }
