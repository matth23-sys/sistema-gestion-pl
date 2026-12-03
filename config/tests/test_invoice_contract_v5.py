"""Regression checks for the workflow, finance, photographs and PDF preview."""
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch
from PIL import Image
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from apps.clients.models import Client, Property
from apps.invoices.models import Invoice, InvoiceLine
from apps.contracts.models import Contract
from apps.contracts.pricing import price_breakdown
from apps.contracts.services import build_snapshot, make_pdf


class InvoiceContractV5Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(username='invoice-v5-admin',email='iv5@example.org',password='SafePass123!')
        cls.customer = Client.objects.create(first_name='Invoice',last_name='Customer',email='customer@example.org',created_by=cls.user)
        cls.property = Property.objects.create(client=cls.customer,address='15 Elm St',city='Hartford',state='CT',zip_code='06103')

    def test_new_invoice_saves_price_and_is_convertible(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('invoice-create')).status_code, 200)
        post = {
            'client':str(self.customer.pk),'property':str(self.property.pk),'title':'New invoice roofing',
            'date':str(timezone.localdate()),'valid_until':str(timezone.localdate()+timedelta(days=30)),
            'scope':'Install shingles','terms':'Deposit and completion','discount_percent':'10','tax_percent':'5',
            'payment_method':'check','lines-TOTAL_FORMS':'1','lines-INITIAL_FORMS':'0',
            'lines-MIN_NUM_FORMS':'0','lines-MAX_NUM_FORMS':'1000',
            'lines-0-kind':'material','lines-0-description':'Shingles','lines-0-notes':'GAF',
            'lines-0-quantity':'2','lines-0-unit':'bundle','lines-0-unit_price':'100','lines-0-sort_order':'0',
        }
        response = self.client.post(reverse('invoice-create'),data=post)
        self.assertEqual(response.status_code,302)
        invoice = Invoice.objects.get(title='New invoice roofing')
        self.assertEqual(invoice.discount_amount,Decimal('20.00'))
        self.assertEqual(invoice.tax_amount,Decimal('9.00'))
        self.assertEqual(invoice.amount,Decimal('189.00'))
        response = self.client.post(reverse('contract-from-invoice',args=[invoice.pk]),{'deposit_amount':'10.00','completion_date':str(timezone.localdate()+timedelta(days=30))})
        self.assertEqual(response.status_code,302)
        contract = Contract.objects.get(source_invoice=invoice)
        self.assertEqual(contract.total,Decimal('189.00'))
        self.assertEqual(contract.lines.count(),1)
        self.assertEqual(self.client.get(reverse('contract-preview',args=[contract.pk])).status_code,200)

    def test_invoice_photo_is_imported_into_contract_pdf_snapshot(self):
        self.client.force_login(self.user)
        invoice = Invoice.objects.create(number='INV-TEST-V5',client=self.customer,property=self.property,title='Photo roofing',amount=Decimal('90.00'))
        InvoiceLine.objects.create(invoice=invoice,description='Roof',quantity=Decimal('1'),unit_price=Decimal('90'))
        image = Image.new('RGB',(100,100),color=(24,75,110))
        buf = BytesIO(); image.save(buf,format='JPEG')
        uploaded = SimpleUploadedFile('work.jpg',buf.getvalue(),content_type='image/jpeg')
        self.assertEqual(self.client.post(reverse('invoice-photo-upload',args=[invoice.pk]),{'photos':[uploaded]}).status_code,302)
        self.assertEqual(invoice.photos.count(),1)
        self.assertEqual(self.client.post(reverse('contract-from-invoice',args=[invoice.pk]),{'deposit_amount':'10.00','completion_date':str(timezone.localdate()+timedelta(days=30))}).status_code,302)
        contract=Contract.objects.get(source_invoice=invoice)
        self.assertEqual(contract.photos.count(),1)
        snapshot=build_snapshot(contract)
        self.assertEqual(len(snapshot['photos']),1)
        self.assertTrue(snapshot['photos'][0]['image'].startswith('data:image/png;base64,'))

    def test_new_card_contract_has_no_automatic_surcharge_and_state_clause(self):
        for state in ('NY', 'NJ', 'CT'):
            data=price_breakdown(Decimal('200'),Decimal('0'),Decimal('0'),None,'card',state)
            self.assertEqual(data['card_fee'],Decimal('0.00'))
            self.assertEqual(data['total'],Decimal('200.00'))
        contract=Contract.objects.create(number='CTR-CARD-V5',client=self.customer,property=self.property,
            title='Test',payment_method='card',subtotal=Decimal('200'),total=Decimal('200'),
            general_terms='',payment_terms='',deposit_amount=Decimal('50'))
        snapshot=build_snapshot(contract)
        self.assertEqual(snapshot['remaining_balance'],'150.00')
        self.assertIn('CONNECTICUT',snapshot['state_addendum'])
        self.assertEqual(snapshot['card_fee_amount'],'0.00')
        self.assertNotIn('3% card',snapshot['card_fee_notice'])

    def test_card_invoice_conversion_does_not_carry_legacy_fee_into_new_contract(self):
        ny_property=Property.objects.create(client=self.customer,address='40 Oak St',
            city='West Harrison',state='NY',zip_code='10604')
        invoice=Invoice.objects.create(number='INV-V5-LEGACY-CARD',client=self.customer,
            property=ny_property,title='NY Roof',amount=Decimal('103.00'),
            card_surcharge_percent=Decimal('3.00'),payment_method='card')
        InvoiceLine.objects.create(invoice=invoice,description='Roof work',quantity=1,
            unit_price=Decimal('100.00'))
        self.client.force_login(self.user)
        response=self.client.post(reverse('contract-from-invoice',args=[invoice.pk]),{'deposit_amount':'10.00','completion_date':str(timezone.localdate()+timedelta(days=30))})
        self.assertEqual(response.status_code,302)
        contract=Contract.objects.get(source_invoice=invoice)
        self.assertEqual(contract.total,Decimal('100.00'))
        self.assertEqual(contract.payment_method,'card')
        invoice.refresh_from_db()
        self.assertEqual(invoice.amount,Decimal('103.00'))

    def test_pdf_template_prints_editor_fields_and_price_adjustment(self):
        contract=Contract.objects.create(
            number='CTR-PDF-FIELDS-V6',client=self.customer,property=self.property,
            title='Roofing project',payment_method='check',scope='Replace roof surface',
            work_included='Install protective underlayment and finish flashing.',
            additional_work='Extra changes require written approval.',
            product_specifications='GAF product line, color slate.',
            subtotal=Decimal('200.00'),discount_amount=Decimal('10.00'),
            tax_amount=Decimal('5.00'),total_override=Decimal('210.00'),
            total=Decimal('210.00'),deposit_amount=Decimal('60.00'),
        )
        snap=build_snapshot(contract)
        self.assertEqual(snap['property_street'],'15 Elm St')
        self.assertEqual(snap['property_city'],'Hartford')
        self.assertEqual(snap['property_zip'],'06103')
        self.assertTrue(snap['has_price_adjustment'])
        self.assertEqual(snap['price_adjustment'],'15.00')
        self.assertEqual(snap['remaining_balance'],'150.00')
        html=render_to_string('pdf/contract.html',{
            's':snap,'logo':snap['logo_image'],
            'company_signature':snap['company_signature_image'],'signed':None,
        })
        for text in ('15 Elm St','Hartford','06103','Work included',
                     'Install protective underlayment','Agreed contract price adjustment',
                     '60.00','150.00','Special instructions / property protection'):
            self.assertIn(text,html)

    def test_pdf_default_warranties_are_contract_text_not_editor_prompts(self):
        contract=Contract.objects.create(
            number='CTR-PDF-WARRANTY-V6',client=self.customer,property=self.property,
            title='Roof repair',payment_method='check',
            total=Decimal('100.00'),deposit_amount=Decimal('0.00'),
        )
        snap=build_snapshot(contract)
        self.assertIn('workmanship',snap['workmanship_warranty'].lower())
        self.assertIn('manufacturer',snap['manufacturer_warranty'].lower())
        self.assertNotIn('Enter the workmanship',snap['workmanship_warranty'])
        self.assertNotIn('Enter the manufacturer',snap['manufacturer_warranty'])

    def test_pending_legacy_signature_uses_original_pdf_layout(self):
        class FakeHTML:
            def __init__(self, *, string): self.string=string
            def write_pdf(self): return b'%PDF-test'
        with patch('apps.contracts.services.render_to_string',return_value='<p>PDF</p>') as render, \
             patch('weasyprint.HTML',FakeHTML):
            self.assertEqual(make_pdf({'number':'old-version'}),b'%PDF-test')
            self.assertEqual(render.call_args.args[0],'pdf/contract_legacy_v5.html')
            self.assertEqual(make_pdf({'template_revision':'contract_v6','number':'new-version'}),b'%PDF-test')
            self.assertEqual(render.call_args.args[0],'pdf/contract.html')
