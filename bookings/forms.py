"""Forms for creating or editing a Haji's package booking."""
from django import forms
from bookings.models import Booking
from packages.models import Package


class BookingForm(forms.ModelForm):
    class Meta:
        model = Booking
        fields = [
            'package',
            'package_rate_snapshot',
            'agreement_amount',
            'room_sharing',
            'booking_date',
            'booking_remarks',
        ]
        widgets = {
            'package': forms.Select(attrs={'class': 'md3-select', 'id': 'id_package'}),
            'package_rate_snapshot': forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01', 'min': '0', 'id': 'id_package_rate'}),
            'agreement_amount': forms.NumberInput(attrs={'class': 'md3-input', 'step': '0.01', 'min': '0', 'id': 'id_agreement_amount'}),
            'room_sharing': forms.Select(attrs={'class': 'md3-select'}),
            'booking_date': forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
            'booking_remarks': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        active_qs = Package.objects.filter(is_active=True)
        if self.instance and self.instance.pk and self.instance.package_id:
            active_qs = Package.objects.filter(is_active=True) | Package.objects.filter(pk=self.instance.package_id)
        self.fields['package'].queryset = active_qs.distinct().order_by('name')
        self.fields['package_rate_snapshot'].label = 'Package Rate (₹)'
        self.fields['agreement_amount'].label = 'Agreement Amount (₹)'
