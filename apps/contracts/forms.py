from datetime import timedelta
from decimal import Decimal
from django import forms
from django.forms import inlineformset_factory
from django.utils import timezone
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from .models import Contract, ContractLine
from .state_terms import DEFAULT_INSTRUCTIONS, DEFAULT_PAYMENT, DEFAULT_FINANCING, CARD_NOTICE, DEFAULT_WORKMANSHIP, DEFAULT_MANUFACTURER_WARRANTY, DEFAULT_REPAIR_WARRANTY
from apps.clients.models import Property

class ContractForm(forms.ModelForm):
    # Percentage fields are presentation/edit fields. The persisted monetary
    # amounts remain unchanged for compatibility with historical contract PDFs.
    discount_percent = forms.DecimalField(
        label='Discount (%)', required=True, initial=Decimal('0'),
        max_digits=6, decimal_places=3, min_value=Decimal('0'),
        max_value=Decimal('100'), widget=forms.NumberInput(attrs={
            'min': '0', 'max': '100', 'step': '0.001', 'class': 'plg-input'}))
    tax_percent = forms.DecimalField(
        label='Tax (%)', required=True, initial=Decimal('0'),
        max_digits=6, decimal_places=3, min_value=Decimal('0'),
        max_value=Decimal('100'), widget=forms.NumberInput(attrs={
            'min': '0', 'max': '100', 'step': '0.001', 'class': 'plg-input'}))

    class Meta:
        model=Contract
        fields=['client','property','title','salesperson_name','issued_on','expires_on','service_category','scope','work_included','exclusions','special_instructions','additional_work','start_date','completion_date','manufacturer','product_specifications','payment_terms','payment_method','deposit_amount','financing_terms','workmanship_warranty','manufacturer_warranty','state_addendum','general_terms']
        widgets={**{n:forms.Textarea(attrs={'rows':3,'class':'plg-input'}) for n in ['scope','work_included','exclusions','special_instructions','additional_work','product_specifications','payment_terms','financing_terms','card_fee_notice','workmanship_warranty','repair_warranty','manufacturer_warranty','state_addendum','general_terms']}, **{n:forms.DateInput(attrs={'type':'date','class':'plg-input'},format='%Y-%m-%d') for n in ['issued_on','expires_on','start_date','completion_date']}}
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        client_id=self.data.get('client') if self.is_bound else self.instance.client_id
        self.fields['property'].queryset=Property.objects.filter(client_id=client_id) if str(client_id or '').isdigit() else Property.objects.none()
        for k,field in self.fields.items():
            field.widget.attrs.setdefault('class','plg-input')
        self.fields['general_terms'].required=False
        self.fields['payment_terms'].required=False
        # Validate the payment schedule in the form as well as the authoritative
        # total check in contract_edit. Invalid drafts must never be saved.
        self.fields['deposit_amount'].required = True
        self.fields['deposit_amount'].widget.attrs['min'] = '0.01'
        self.fields['completion_date'].required = True
        if not self.is_bound and not self.instance.pk:
            self.initial.setdefault('issued_on',timezone.localdate())
            self.initial.setdefault('expires_on',timezone.localdate()+timedelta(days=14))
            self.initial.setdefault('special_instructions',DEFAULT_INSTRUCTIONS)
            self.initial.setdefault('payment_terms',DEFAULT_PAYMENT)
            self.initial.setdefault('financing_terms',DEFAULT_FINANCING)
        # Show an imported Invoice's original percentages wherever its
        # monetary totals still match; otherwise derive them from the draft.
        if not self.is_bound and self.instance.pk:
            subtotal = self.instance.subtotal or Decimal('0')
            discount = self.instance.discount_amount or Decimal('0')
            tax = self.instance.tax_amount or Decimal('0')
            base = max(Decimal('0'), subtotal - discount)
            disc_pct = (discount * 100 / subtotal) if subtotal > 0 else Decimal('0')
            tax_pct = (tax * 100 / base) if base > 0 else Decimal('0')
            if self.instance.source_invoice_id:
                invoice = self.instance.source_invoice
                if discount == invoice.discount_amount:
                    disc_pct = invoice.discount_percent
                if tax == invoice.tax_amount:
                    tax_pct = invoice.tax_percent
            self.initial['discount_percent'] = max(
                Decimal('0'), min(Decimal('100'), disc_pct)).quantize(Decimal('0.001'))
            self.initial['tax_percent'] = max(
                Decimal('0'), min(Decimal('100'), tax_pct)).quantize(Decimal('0.001'))
        if not self.is_bound:
            for name,value in [('special_instructions',DEFAULT_INSTRUCTIONS),('payment_terms',DEFAULT_PAYMENT),('financing_terms',DEFAULT_FINANCING),('workmanship_warranty',DEFAULT_WORKMANSHIP),('repair_warranty',DEFAULT_REPAIR_WARRANTY),('manufacturer_warranty',DEFAULT_MANUFACTURER_WARRANTY)]:
                if not getattr(self.instance,name,''):
                    self.initial.setdefault(name,value)
    def clean(self):
        data=super().clean()
        client,prop=data.get('client'),data.get('property')
        if client and prop and prop.client_id!=client.pk:self.add_error('property','Property must belong to this customer.')
        issued,expires=data.get('issued_on'),data.get('expires_on')
        if issued and expires and expires<issued:self.add_error('expires_on','Expiration must be on or after the contract date.')
        if expires and expires<timezone.localdate():self.add_error('expires_on','Expiration cannot be in the past.')
        deposit = data.get('deposit_amount')
        if deposit is not None and deposit <= Decimal('0.00'):
            self.add_error('deposit_amount', 'Initial deposit must be greater than zero.')
        completion = data.get('completion_date')
        start = data.get('start_date')
        if completion and (completion < timezone.localdate() or (start and completion < start)):
            self.add_error('completion_date', 'Estimated completion date cannot precede the payment or project start date.')
        if data.get('payment_method')=='card' and not data.get('card_fee_notice'):
            data['card_fee_notice']=CARD_NOTICE
        return data

class ContractLineForm(forms.ModelForm):
    class Meta:
        model=ContractLine
        fields=['kind','description','notes','quantity','unit','unit_price','sort_order']
        widgets={'notes':forms.Textarea(attrs={'rows':2}),'sort_order':forms.HiddenInput()}
ContractLines=inlineformset_factory(Contract,ContractLine,form=ContractLineForm,extra=0,can_delete=True)

class ContractSendForm(forms.Form):
    state_addendum=forms.CharField(
        label='Additional state notices (optional)',
        required=False,
        widget=forms.Textarea(attrs={'rows':5,'class':'plg-input','placeholder':'Paste the NY, NJ, or CT notice text reviewed for this project.'}),
        help_text='The NY, NJ, or CT clause set is selected automatically from the property state. Add only any extra reviewed wording needed for this specific project.'
    )
    notices_confirmed=forms.BooleanField(
        required=True,
        label='I confirm legally required cancellation forms, deadlines, and consumer notices have been reviewed and are supplied with the contract.',
    )
    recipients=forms.CharField(widget=forms.Textarea(attrs={'rows':2,'class':'plg-input','placeholder':'client@example.com, other@example.com'}),help_text='Separate email addresses using commas, semicolons, or new lines. Maximum 10 recipients.')
    subject=forms.CharField(max_length=255,initial='Contract Review & Approval.',widget=forms.TextInput(attrs={'class':'plg-input'}))
    message=forms.CharField(widget=forms.Textarea(attrs={'rows':11,'class':'plg-input'}))
    def clean_recipients(self):
        import re
        raw=self.cleaned_data['recipients']
        addresses=[a.strip() for a in re.split(r'[,;\n]+',raw) if a.strip()]
        if not addresses or len(addresses)>10:raise forms.ValidationError('Enter 1–10 valid email addresses.')
        distinct=[]
        for address in addresses:
            try:validate_email(address)
            except ValidationError:raise forms.ValidationError(f'Invalid email address: {address}')
            if address.lower() not in [x.lower() for x in distinct]:distinct.append(address)
        return distinct

DEFAULT_CONTRACT_MESSAGE = """Hi, Thank you for considering Pro Legacy Corp for your project.

Attached is the contract for your review. Please take a moment to review the details and let us know if you approve the proposal or if you have any questions or requested changes.

If you are ready to move forward, please contact our office at (845) 504-7219 to confirm your acceptance of the contract and begin the next steps of your project.

We look forward to hearing from you.

Best regards,
Pro Legacy Corp
(845) 504-7219"""
