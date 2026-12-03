from decimal import Decimal
from datetime import timedelta
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from apps.clients.models import Client,Property
from apps.invoices.models import Invoice,InvoiceLine
from apps.contracts.models import Contract
from apps.contracts.forms import ContractSendForm
from apps.contracts.services import build_snapshot
from apps.contracts.state_terms import STATE_TERMS,DEFAULT_INSTRUCTIONS,DEFAULT_PAYMENT

class WorkflowPhase3Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user=get_user_model().objects.create_superuser(username='workflow-admin',email='workflow-admin@example.com',password='StrongPass123')
        cls.client_data=Client.objects.create(first_name='Jamie',last_name='Smith',email='client@example.com',created_by=cls.user)
        cls.property=Property.objects.create(client=cls.client_data,address='1 Main St',city='Hartford',state='CT',zip_code='06000')

    def test_manual_invoice_to_contract_retains_financials(self):
        invoice=Invoice.objects.create(number='INV-WORKFLOW',client=self.client_data,property=self.property,
            title='Roof repair',amount=Decimal('197.50'),discount_amount=Decimal('10.00'),tax_amount=Decimal('7.50'))
        InvoiceLine.objects.create(invoice=invoice,description='Repair',quantity=Decimal('2'),unit_price=Decimal('100'))
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(reverse('contract-from-invoice',args=[invoice.pk]),{'deposit_amount':'10.00','completion_date':str(timezone.localdate()+timedelta(days=30))}).status_code,302)
        obj=Contract.objects.get(source_invoice=invoice)
        self.assertEqual(obj.total,Decimal('197.50'))
        self.assertEqual(obj.subtotal,Decimal('200.00'))
        self.assertEqual(obj.discount_amount,Decimal('10.00'))
        self.assertEqual(obj.tax_amount,Decimal('7.50'))
        self.assertEqual(obj.lines.count(),1)
        self.assertEqual(self.client.post(reverse('contract-from-invoice',args=[invoice.pk]),{'deposit_amount':'10.00','completion_date':str(timezone.localdate()+timedelta(days=30))}).status_code,302)
        self.assertEqual(Contract.objects.filter(source_invoice=invoice).count(),1)

    def test_invoice_create_page_and_contract_without_invoice(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('invoice-create')).status_code,200)
        self.assertEqual(self.client.get(reverse('contract-create')).status_code,200)

    def test_snapshot_has_selected_state_and_default_terms(self):
        contract=Contract.objects.create(number='CTR-WORKFLOW',client=self.client_data,property=self.property,
            title='Roof repair',payment_terms='',general_terms='',total=Decimal('200.00'),deposit_amount=Decimal('50.00'))
        snap=build_snapshot(contract)
        self.assertIn(STATE_TERMS['CT'],snap['state_addendum'])
        self.assertEqual(snap['remaining_balance'],'150.00')
        self.assertEqual(snap['payment_terms'],DEFAULT_PAYMENT)
        self.assertEqual(snap['special_instructions'],DEFAULT_INSTRUCTIONS)

    def test_state_notice_optional_but_mandatory_confirmation_on_send(self):
        data={'recipients':'client@example.com','subject':'Contract Review & Approval','message':'Please review'}
        form=ContractSendForm(data)
        self.assertFalse(form.is_valid())
        self.assertIn('notices_confirmed',form.errors)
        contract=Contract.objects.create(number='CTR-WORKFLOW-2',client=self.client_data,property=self.property,
            title='Roof repair',payment_terms='At completion',general_terms='',issued_on=timezone.localdate(),expires_on=timezone.localdate()+timedelta(days=14))
        self.client.force_login(self.user)
        response=self.client.post(reverse('contract-send',args=[contract.pk]),data)
        self.assertEqual(response.status_code,400)
        self.assertContains(response,'This field is required',status_code=400)
