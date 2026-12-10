"""Forms for creating or editing a Haji's package booking."""
from django import forms
from django.db.models import Q
from agents.models import Agent
from bookings.models import Booking
from packages.models import Package


class AgentChoiceField(forms.ModelChoiceField):
    """Display agent name, serial code, and inactive indicator cleanly in selects."""

    def label_from_instance(self, obj):
        suffix = ' [Inactive]' if not obj.is_active else ''
        return f'{obj.name} ({obj.agent_id}){suffix}'


class BookingForm(forms.ModelForm):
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
        label='Agent Contact Number (Auto-filled)',
        widget=forms.TextInput(
            attrs={
                'class': 'md3-input',
                'id': 'id_agent_contact_display',
                'readonly': 'readonly',
                'placeholder': 'Automatically displayed after selecting an agent',
            }
        ),
    )

    class Meta:
        model = Booking
        fields = [
            'agent',
            'agent_contact_display',
            'package',
            'package_rate_snapshot',
            'agreement_amount',
            'room_sharing',
            'booking_date',
            'booking_remarks',
        ]
        widgets = {
            'package': forms.Select(attrs={'class': 'md3-select', 'id': 'id_package'}),
            'package_rate_snapshot': forms.NumberInput(
                attrs={'class': 'md3-input', 'step': '0.01', 'min': '0', 'id': 'id_package_rate'}
            ),
            'agreement_amount': forms.NumberInput(
                attrs={'class': 'md3-input', 'step': '0.01', 'min': '0', 'id': 'id_agreement_amount'}
            ),
            'room_sharing': forms.Select(attrs={'class': 'md3-select'}),
            'booking_date': forms.DateInput(attrs={'class': 'md3-input', 'type': 'date'}),
            'booking_remarks': forms.Textarea(attrs={'class': 'md3-input', 'rows': 2}),
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

        active_qs = Package.objects.filter(is_active=True)
        if self.instance and self.instance.pk and self.instance.package_id:
            active_qs = Package.objects.filter(is_active=True) | Package.objects.filter(pk=self.instance.package_id)
        self.fields['package'].queryset = active_qs.distinct().order_by('name')

        if user and user.can_assign_inactive_agent and self.instance and self.instance.pk:
            agent_qs = Agent.objects.all()
        elif self.instance and self.instance.pk and self.instance.agent_id:
            agent_qs = Agent.objects.filter(Q(is_active=True) | Q(pk=self.instance.agent_id))
        else:
            agent_qs = Agent.objects.filter(is_active=True)
        self.fields['agent'].queryset = agent_qs.distinct().order_by('-is_active', 'name')

        if self.instance and self.instance.pk and self.instance.agent_id:
            self.fields['agent_contact_display'].initial = self.instance.agent.contact_number

        self.fields['package_rate_snapshot'].label = 'Package Rate (₹)'
        self.fields['agreement_amount'].label = 'Agreement Amount (₹)'

    def clean_agent(self):
        agent = self.cleaned_data.get('agent')
        if not agent:
            raise forms.ValidationError('Please select an agent for this booking.')
        existing_agent_id = self.instance.agent_id if (self.instance and self.instance.pk) else None
        if not agent.is_active and agent.pk != existing_agent_id:
            if not (self.user and self.user.can_assign_inactive_agent):
                raise forms.ValidationError(
                    'Selected agent is inactive and cannot be assigned to new bookings.'
                )
        return agent
