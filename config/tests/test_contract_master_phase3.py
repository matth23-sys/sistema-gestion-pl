from datetime import timedelta
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from apps.clients.models import Client,Property
from apps.estimates.models import Estimate,EstimateLine
from apps.documents.models import EstimateDocument
from apps.invoices.models import Invoice
from apps.contracts.models import Contract
from apps.contracts.forms import ContractSendForm, DEFAULT_CONTRACT_MESSAGE
from apps.contracts.master_terms import MASTER_CLAUSES

class ContractMasterPhase3Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user=get_user_model().objects.create_superuser(username='plg-master-test',email='admin@example.com',password='Pass12345')
        cls.customer=Client.objects.create(first_name='Taylor',last_name='Customer',email='customer@example.com',created_by=cls.user)
        cls.property=Property.objects.create(client=cls.customer,address='1 Main St',city='West Harrison',state='NY',zip_code='10604')
        cls.estimate=Estimate.objects.create(number='EST-MASTER-TEST',client=cls.customer,property=cls.property,title='Roof replacement',date=timezone.localdate(),valid_until=timezone.localdate()+timedelta(days=20),status='accepted',created_by=cls.user,scope='Replace shingles',discount_percent=Decimal('10'),tax_percent=Decimal('5'))
        EstimateLine.objects.create(estimate=cls.estimate,kind='material',description='Shingles',quantity=Decimal('2'),unit_price=Decimal('100'))
        pdf=EstimateDocument(estimate=cls.estimate,kind='pdf',original_name='estimate.pdf',version=1,uploaded_by=cls.user)
        pdf.file.save('estimate.pdf',ContentFile(b'%PDF-1.4\n'),save=True)
        cls.invoice=Invoice.objects.create(number='INV-MASTER-TEST',source_estimate=cls.estimate,approved_pdf=pdf,client=cls.customer,property=cls.property,amount=cls.estimate.total,source_approved_at=timezone.now())

    def test_invoice_converts_once_and_financials_match(self):
        self.client.force_login(self.user)
        url=reverse('contract-from-invoice',args=[self.invoice.pk])
        self.assertEqual(self.client.post(url,{'deposit_amount':'10.00','completion_date':str(timezone.localdate()+timedelta(days=30))}).status_code,302)
        self.assertEqual(self.client.post(url).status_code,302)
        self.assertEqual(Contract.objects.filter(source_invoice=self.invoice).count(),1)
        obj=Contract.objects.get(source_invoice=self.invoice)
        self.assertEqual(obj.client_id,self.customer.pk)
        self.assertEqual(obj.property_id,self.property.pk)
        self.assertEqual(obj.total,self.invoice.amount)
        self.assertEqual(obj.subtotal,self.estimate.subtotal)
        self.assertEqual(obj.tax_amount,self.estimate.tax_amount)
        self.assertEqual(obj.discount_amount,self.estimate.discount_amount)
        self.assertEqual(obj.lines.count(),1)

    def test_email_recipients_validation(self):
        ok=ContractSendForm(data={'recipients':'customer@example.com; staff@example.org','subject':'Contract Review & Approval','message':DEFAULT_CONTRACT_MESSAGE,'notices_confirmed':'on'})
        self.assertTrue(ok.is_valid(),ok.errors)
        self.assertEqual(len(ok.cleaned_data['recipients']),2)
        bad=ContractSendForm(data={'recipients':'bad email; customer@example.com','subject':'Contract Review & Approval','message':'Hi'})
        self.assertFalse(bad.is_valid())

    def test_master_sections_come_from_document(self):
        headings={number for number,_,_ in MASTER_CLAUSES}
        self.assertIn(11,headings)
        self.assertIn(17,headings)
        self.assertIn(20,headings)

    def test_invoice_picker_and_contract_editor_accessible(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('invoice-readonly-list')).status_code,200)
        self.assertEqual(self.client.get(reverse('invoice-readonly-detail',args=[self.invoice.pk])).status_code,200)
        self.assertEqual(self.client.get(reverse('contract-create')).status_code,200)
