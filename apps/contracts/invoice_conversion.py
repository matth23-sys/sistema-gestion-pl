"""Invoice to contract: preserve the immutable approved estimate financial breakdown."""
import secrets
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404,redirect,render
from django.utils import timezone
from django.views.decorators.http import require_POST
from apps.accounts.access import requires_permission
from apps.audit.services import record
from apps.invoices.models import Invoice
from apps.documents.models import EstimateDocument
from .models import Contract,ContractLine, ContractPhoto
from .numbering import allocate_contract_number
from django.core.files.base import ContentFile
from .pricing import price_breakdown, billing_input_errors, test_card_surcharge_enabled, TEST_CARD_NOTICE
from .state_terms import CARD_NOTICE
from django import forms
from decimal import Decimal


class InvoiceContractPaymentForm(forms.Form):
    deposit_amount = forms.DecimalField(label="Initial deposit ($)", max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    completion_date = forms.DateField(label="Estimated completion / final payment due", widget=forms.DateInput(attrs={"type": "date"}))

@require_POST
@requires_permission('contracts.create')
def contract_from_invoice(request,invoice_id):
    with transaction.atomic():
        invoice=get_object_or_404(Invoice.objects.select_for_update().select_related('client','property'),pk=invoice_id)
        if invoice.source_contract_id:
            return redirect('contract-detail',pk=invoice.source_contract_id)
        if invoice.status in ('void', 'sent', 'changes_requested'):
            messages.error(request,'This invoice must be approved or remain an unsent draft before conversion.')
            return redirect('invoice-readonly-detail',pk=invoice.pk)
        estimate=invoice.source_estimate
        if estimate and (estimate.status!='accepted' or (not invoice.lines.exists() and invoice.amount!=estimate.total)):
            messages.error(request,'Invoice and approved estimate amounts do not match. Please review before converting.')
            return redirect('invoice-readonly-detail',pk=invoice.pk)
        existing=Contract.objects.filter(source_invoice=invoice).order_by('pk').first()
        if existing:return redirect('contract-detail',pk=existing.pk)
        obj=Contract(source_invoice=invoice,source_estimate=estimate,
            client=invoice.client,property=invoice.property,title=invoice.title or (estimate.title if estimate else f'Contract for {invoice.number}'),scope=invoice.scope or (estimate.scope if estimate else ''),
            payment_terms='',general_terms='',payment_method=invoice.payment_method if invoice.payment_method in ('cash','check','card','financed') else (estimate.payment_method if estimate and estimate.payment_method in ('cash','check','card','financed') else 'other'),
            issued_on=timezone.localdate(),expires_on=estimate.valid_until if estimate and estimate.valid_until>=timezone.localdate() else timezone.localdate()+__import__('datetime').timedelta(days=14),
            subtotal=sum((l.amount for l in invoice.lines.all()),__import__('decimal').Decimal('0.00')) if invoice.lines.exists() else (estimate.subtotal if estimate else invoice.amount),discount_amount=invoice.discount_amount if invoice.lines.exists() or not estimate else estimate.discount_amount,tax_amount=invoice.tax_amount if invoice.lines.exists() or not estimate else estimate.tax_amount,total=invoice.amount,created_by=request.user)
        if obj.payment_method == 'card':
            # Recompute once from source items, never add 3% on top of Invoice.amount.
            price = price_breakdown(obj.subtotal,obj.discount_amount,obj.tax_amount,None,'card',obj.property.state,
                test_surcharge=test_card_surcharge_enabled())
            obj.total = price['total']
            obj.card_fee_notice = TEST_CARD_NOTICE if price['card_fee'] > 0 else CARD_NOTICE
            if invoice.amount != obj.total and 'deposit_amount' in request.POST:
                messages.warning(request,
                    'The source Invoice total differs from the new Contract total. '
                    'The source Invoice remains unchanged. Review the Contract total before sending.')
        form = InvoiceContractPaymentForm(request.POST if 'deposit_amount' in request.POST or 'completion_date' in request.POST else None)
        if form.is_valid():
            for field, error in billing_input_errors(obj.total, form.cleaned_data['deposit_amount'],
                    form.cleaned_data['completion_date'], earliest_date=timezone.localdate()).items():
                form.add_error(field, error)
        if not form.is_valid():
            return render(request, 'contracts/from_invoice.html', {'invoice': invoice, 'form': form, 'contract_total': obj.total})
        obj.deposit_amount = form.cleaned_data['deposit_amount']
        obj.completion_date = form.cleaned_data['completion_date']
        obj.number = allocate_contract_number()
        obj.save()
        for row in (invoice.lines.all() if invoice.lines.exists() or not estimate else estimate.lines.all()):
            ContractLine.objects.create(contract=obj,kind=row.kind,description=row.description,notes=row.notes,quantity=row.quantity,unit=row.unit,unit_price=row.unit_price,sort_order=row.sort_order)
        if invoice.source_estimate_id:
            for photo in EstimateDocument.objects.filter(estimate_id=invoice.source_estimate_id, kind='photo').order_by('pk')[:12]:
                ContractPhoto.objects.get_or_create(contract=obj, source_document=photo, defaults={'original_name': photo.original_name})
        else:
            for photo in invoice.photos.all().order_by('pk')[:12]:
                with photo.file.open('rb') as stream:
                    data = stream.read(10 * 1024 * 1024 + 1)
                if data and len(data) <= 10 * 1024 * 1024:
                    owned = ContractPhoto(contract=obj, original_name=photo.original_name)
                    owned.file.save('invoice-source.jpg', ContentFile(data), save=True)
        record('contracts.from_invoice',request=request,target=obj,summary=f'Invoice {invoice.number} converted without duplicating source records.')
    messages.success(request,'Invoice financial details imported. Complete contract clauses and choose photographs.')
    return redirect('contract-edit',pk=obj.pk)
