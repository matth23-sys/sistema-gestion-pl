from django import forms
from django.forms import inlineformset_factory
from .models import Client, Property

class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = ['customer_type','first_name','last_name','company_name','email','phone','preferred_contact','notes','is_active']
        widgets = {'notes': forms.Textarea(attrs={'rows':3}), 'phone': forms.TextInput(attrs={'type':'tel','autocomplete':'tel','placeholder':'Customer phone number'})}

class PropertyForm(forms.ModelForm):
    class Meta:
        model = Property
        fields = ['label','address','address_2','city','state','zip_code','notes','is_primary']
        widgets = {'notes':forms.Textarea(attrs={'rows':2})}

PropertyFormSet = inlineformset_factory(Client, Property, form=PropertyForm, extra=1, can_delete=True)
