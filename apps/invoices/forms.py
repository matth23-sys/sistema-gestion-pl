from decimal import Decimal
from django import forms
from django.forms import inlineformset_factory
from apps.clients.models import Property
from .models import Invoice, InvoiceLine

class InvoiceForm(forms.ModelForm):
    class Meta:
        model = Invoice
        fields = ['client','property','title','date','valid_until','scope','terms','discount_percent','tax_percent','payment_method']
        widgets = {'scope': forms.Textarea(attrs={'rows':3}), 'terms': forms.Textarea(attrs={'rows':3}), 'date': forms.DateInput(attrs={'type':'date'}, format='%Y-%m-%d'), 'valid_until': forms.DateInput(attrs={'type':'date'}, format='%Y-%m-%d')}
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        client_id=self.data.get('client') if self.is_bound else self.instance.client_id
        self.fields['property'].queryset=Property.objects.filter(client_id=client_id) if str(client_id or '').isdigit() else Property.objects.none()
    def clean(self):
        values=super().clean()
        if values.get('client') and values.get('property') and values['property'].client_id != values['client'].pk:
            self.add_error('property','Property must belong to the selected customer.')
        for name in ('discount_percent','tax_percent'):
            if values.get(name) is not None and not (Decimal('0.00') <= values[name] <= Decimal('100.00')):
                self.add_error(name,'Enter a percentage from 0 to 100.')
        if values.get('date') and values.get('valid_until') and values['valid_until'] < values['date']:
            self.add_error('valid_until','Valid until cannot be earlier than the invoice date.')
        return values

InvoiceLines=inlineformset_factory(Invoice,InvoiceLine,fields=['kind','description','notes','quantity','unit','unit_price','sort_order'],extra=1,can_delete=True,
    widgets={'notes':forms.Textarea(attrs={'rows':2}),'sort_order':forms.HiddenInput()})
