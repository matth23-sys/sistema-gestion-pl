from decimal import Decimal
from django import forms
from django.utils import timezone
from apps.contracts.models import Contract
from .models import BillingPayment, FinancingPlan, FinancingInstallment


class CreateBillingForm(forms.Form):
    contract = forms.ModelChoiceField(queryset=Contract.objects.none(), label='Signed Contract (required)')
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['contract'].queryset=Contract.objects.filter(status='signed',versions__accepted_at__isnull=False).distinct().select_related('client').order_by('number','pk')
        self.fields['contract'].label_from_instance = lambda c: f'{c.number} — {c.client.display_name}'


class ManualPaymentForm(forms.Form):
    installment = forms.ChoiceField()
    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal('0.01'))
    method = forms.ChoiceField(choices=[row for row in BillingPayment.METHODS if row[0]!='stripe'])
    reference = forms.CharField(required=False, max_length=140, label='Check / Zelle / lender reference')
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows':2}))
    received_on = forms.DateField(initial=timezone.localdate, widget=forms.DateInput(attrs={'type':'date'}),
        help_text='Actual date payment was received (cannot be in the future).')
    proof = forms.FileField(required=False, help_text='Optional receipt: PDF, PNG or JPEG up to 8 MB.')

    def __init__(self,*args,account,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['installment'].choices=[(x.pk,f'{x.get_kind_display()} — ${x.balance} remaining')
            for x in account.installments.all() if x.balance > 0]

    def clean(self):
        data=super().clean()
        if data.get('method') in ('check','zelle','financing') and not data.get('reference','').strip():
            self.add_error('reference','A payment reference is required for this method.')
        if data.get('received_on') and data['received_on'] > timezone.localdate():
            self.add_error('received_on','Payment date cannot be in the future.')
        proof=data.get('proof')
        if proof:
            ext=proof.name.rsplit('.',1)[-1].lower() if '.' in proof.name else ''
            if ext not in ('pdf','png','jpg','jpeg') or proof.size > 8 * 1024 * 1024:
                self.add_error('proof','Upload a PDF, PNG or JPEG no larger than 8 MB.')
        return data


class InstallmentAmountsForm(forms.Form):
    initial_amount = forms.DecimalField(min_value=Decimal('0.01'),max_digits=14,decimal_places=2,
        label='Initial payment amount (USD)')
    final_amount = forms.DecimalField(min_value=Decimal('0.00'),max_digits=14,decimal_places=2,
        label='Final payment amount (USD)')
    reason = forms.CharField(min_length=5,widget=forms.Textarea(attrs={'rows':2}),
        label='Reason for updating the contractual payment schedule')

    def __init__(self,*args,account=None,**kwargs):
        super().__init__(*args,**kwargs)
        self.account = account

    def clean(self):
        values = super().clean()
        if (self.account and values.get('initial_amount') is not None and
                values.get('final_amount') is not None and
                values['initial_amount']+values['final_amount'] > self.account.contract.total):
            self.add_error('final_amount','Initial plus final cannot exceed signed Contract total.')
        return values


class RefundForm(forms.Form):
    amount=forms.DecimalField(max_digits=14,decimal_places=2,min_value=Decimal('0.01'))
    reason=forms.CharField(widget=forms.Textarea(attrs={'rows':3}))


class AdjustForm(forms.Form):
    amount_delta=forms.DecimalField(max_digits=14,decimal_places=2,label='Adjustment (+/- USD)')
    reason=forms.CharField(widget=forms.Textarea(attrs={'rows':3}))


class FinalDueForm(forms.Form):
    final_due=forms.DateField(widget=forms.DateInput(attrs={'type':'date'}))
    link_expires_on=forms.DateField(required=False,widget=forms.DateInput(attrs={'type':'date'}),
        label='Customer payment link valid through (optional)',
        help_text='Must remain valid through the final payment due date. Extend for overdue collection if necessary.')
    reason=forms.CharField(widget=forms.Textarea(attrs={'rows':2}))
    def clean(self):
        data=super().clean()
        if data.get('final_due') and data.get('link_expires_on') and data['link_expires_on']<data['final_due']:
            self.add_error('link_expires_on','Payment link must remain valid through the final due date.')
        return data


class FinancingPlanForm(forms.ModelForm):
    class Meta:
        model=FinancingPlan
        fields=['lender_name','lender_reference','financed_amount','term_months','start_date','reminder_days_before','status','notes']
        widgets={'start_date': forms.DateInput(attrs={'type':'date'}),'notes':forms.Textarea(attrs={'rows':3})}


class FinancingInstallmentForm(forms.ModelForm):
    class Meta:
        model=FinancingInstallment
        fields=['due_date','amount','reference','paid_to_lender']
        widgets={'due_date':forms.DateInput(attrs={'type':'date'})}
