"""Optional documentary Invoice from a signed Contract — no Billing is created."""
from decimal import Decimal
from datetime import timedelta
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from apps.accounts.access import requires_permission
from apps.audit.services import record
from apps.contracts.models import Contract
from .models import Invoice, InvoiceLine
from django.utils import timezone


@require_POST
@requires_permission('invoices.create')
def invoice_from_contract(request, contract_id):
    with transaction.atomic():
        contract=get_object_or_404(Contract.objects.select_for_update(),pk=contract_id,status='signed')
        if contract.source_invoice_id:
            return redirect('invoice-readonly-detail', pk=contract.source_invoice_id)
        exists=Invoice.objects.filter(source_contract=contract).first()
        if exists:
            return redirect('invoice-readonly-detail',pk=exists.pk)
        subtotal=contract.subtotal or Decimal('0')
        discount=contract.discount_amount or Decimal('0')
        taxable=max(Decimal('0'),subtotal-discount)
        percent_disc=(discount*100/subtotal).quantize(Decimal('0.001')) if subtotal else Decimal('0')
        percent_tax=(contract.tax_amount*100/taxable).quantize(Decimal('0.001')) if taxable else Decimal('0')
        invoice=Invoice.objects.create(source_contract=contract,client=contract.client,property=contract.property,
            number=f'INV-{timezone.localdate().year}-{contract.pk:06d}-C',
            title=contract.title,date=timezone.localdate(),valid_until=contract.expires_on if contract.expires_on and contract.expires_on>=timezone.localdate() else timezone.localdate()+timedelta(days=14),
            scope=contract.scope,terms=contract.payment_terms,payment_method=contract.payment_method,
            discount_amount=discount,tax_amount=contract.tax_amount,
            discount_percent=percent_disc,tax_percent=percent_tax,amount=contract.total,status='draft')
        InvoiceLine.objects.bulk_create([
            InvoiceLine(invoice=invoice,kind=line.kind,description=line.description,notes=line.notes,
                        quantity=line.quantity,unit=line.unit,unit_price=line.unit_price,sort_order=line.sort_order)
            for line in contract.lines.all()])
        record('invoices.from_signed_contract_document',request=request,target=invoice,summary=contract.number)
    messages.success(request,'Invoice created as a commercial document. Contract Billing remains independent.')
    return redirect('invoice-readonly-detail',pk=invoice.pk)
