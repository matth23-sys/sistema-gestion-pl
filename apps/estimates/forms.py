
from django import forms
from django.forms import inlineformset_factory
from django.utils import timezone

from .models import Estimate, EstimateLine
from apps.clients.models import Property


class EstimateForm(forms.ModelForm):
    class Meta:
        model = Estimate

        fields = [
            'client',
            'property',
            'title',
            'date',
            'valid_until',
            'scope',
            'terms',
            'payment_method',
            'discount_percent',
            'tax_percent',
        ]

        labels = {
            'valid_until': 'Due date / Valid until',
            'date': 'Issue date',
            'discount_percent': 'Discount (%)',
            'tax_percent': 'Tax (%)',
        }

        widgets = {
            'date': forms.DateInput(
                format='%Y-%m-%d',
                attrs={'type': 'date'}
            ),
            'valid_until': forms.DateInput(
                format='%Y-%m-%d',
                attrs={'type': 'date'}
            ),
            'scope': forms.Textarea(attrs={'rows': 3}),
            'terms': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['property'].queryset = Property.objects.none()

        client_id = (
            self.data.get('client')
            or getattr(self.instance, 'client_id', None)
        )

        if client_id:
            self.fields['property'].queryset = (
                Property.objects.filter(client_id=client_id)
            )

        if not self.instance.pk:
            self.fields['date'].initial = timezone.localdate()
            self.fields['valid_until'].initial = timezone.localdate()

    def clean(self):
        values = super().clean()

        client = values.get('client')
        property_obj = values.get('property')

        if client and property_obj:
            if property_obj.client_id != client.id:
                self.add_error(
                    'property',
                    'Selected property does not belong to this client.'
                )

        issue_date = values.get('date')
        due_date = values.get('valid_until')

        if issue_date and due_date and due_date < issue_date:
            self.add_error(
                'valid_until',
                'Expiration cannot precede issue date.'
            )

        return values


class EstimateLineForm(forms.ModelForm):
    class Meta:
        model = EstimateLine

        fields = [
            'kind',
            'description',
            'notes',
            'quantity',
            'unit',
            'unit_price',
        ]

        labels = {
            'unit': 'Unit of measure',
            'unit_price': 'Unit price',
        }

        help_texts = {
            'unit': 'Example: each, sq ft, hours, linear ft.'
        }

        widgets = {
            'notes': forms.Textarea(
                attrs={
                    'rows': 3,
                    'placeholder': (
                        'Work steps, materials, exclusions '
                        'or additional details'
                    ),
                }
            )
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['unit'].required = False

        if self.instance.pk:
            self.fields['unit'].initial = self.instance.unit
        else:
            self.fields['unit'].initial = 'each'

    def save(self, commit=True):
        obj = super().save(commit=False)

        if not obj.unit:
            obj.unit = 'each'

        if commit:
            obj.save()
            self.save_m2m()

        return obj


EstimateLineFormSet = inlineformset_factory(
    Estimate,
    EstimateLine,
    form=EstimateLineForm,
    extra=0,
    can_delete=True,
)
