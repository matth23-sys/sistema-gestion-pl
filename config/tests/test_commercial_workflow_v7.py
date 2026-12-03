"""Regression coverage for V7 commercial numbering, totals, PDFs and approval."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.mail import get_connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.clients.models import Client, Property
from apps.estimates.models import Estimate, EstimateLine
from apps.estimates.sequences import next_estimate_number
from apps.invoices.models import Invoice, InvoiceLine
from apps.invoices.services import build_pdf
from apps.contracts.pricing import price_breakdown


class CommercialWorkflowV7Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff=get_user_model().objects.create_superuser(username='v7-staff',email='staff@example.org',password='Strong-pass-12345')
        cls.customer=Client.objects.create(first_name='Morgan',last_name='Owner',email='owner@example.org',created_by=cls.staff)
        cls.ny=Property.objects.create(client=cls.customer,address='99 Main St',city='West Harrison',state='NY',zip_code='10604')
        cls.ct=Property.objects.create(client=cls.customer,address='90 Center Rd',city='Hartford',state='CT',zip_code='06103')

    def test_estimate_number_counter_is_sequential(self):
        year=timezone.localdate().year
        self.assertEqual(next_estimate_number(),f'ETM-{year}-00001')
        self.assertEqual(next_estimate_number(),f'ETM-{year}-00002')

    def test_estimate_card_total_ny_and_ct(self):
        for property_obj,expected_fee in ((self.ny,Decimal('3.00')),(self.ct,Decimal('0.00'))):
            e=Estimate.objects.create(number=f'EST-V7-{property_obj.state}',client=self.customer,property=property_obj,
                date=timezone.localdate(),valid_until=timezone.localdate()+timedelta(days=5),title='Roof',
                payment_method='card',card_surcharge_percent=Decimal('3.00'),created_by=self.staff)
            EstimateLine.objects.create(estimate=e,description='Roof',quantity=1,unit_price='100.00')
            self.assertEqual(e.card_fee,expected_fee)
            self.assertEqual(e.total,Decimal('100.00')+expected_fee)
        self.assertEqual(price_breakdown(Decimal('100'),0,0,None,'card','CT')['total'],Decimal('100.00'))

    def test_invoice_editor_delete_uses_button_not_visible_checkbox(self):
        self.client.force_login(self.staff)
        response=self.client.get(reverse('invoice-create'))
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'data-remove-invoice-line')
        self.assertContains(response,'ivf-delete-field')

    def _invoice(self):
        obj=Invoice.objects.create(number='INV-V7-001',client=self.customer,property=self.ny,
            title='New roof',amount=Decimal('103.00'),payment_method='card',
            card_surcharge_percent=Decimal('3.00'),valid_until=timezone.localdate()+timedelta(days=10))
        InvoiceLine.objects.create(invoice=obj,description='Roof installation',quantity=1,unit_price='100.00')
        return obj

    def test_invoice_pdf_contains_red_payment_notice(self):
        invoice=self._invoice()
        self.assertEqual(invoice.card_fee,Decimal('3.00'))
        from django.template.loader import render_to_string
        html=render_to_string('pdf/invoice.html',{'invoice':invoice,'company':None,'state_profile':None,
            'logo_image':None,'lines':list(invoice.lines.all()),'photos':[],'subtotal':Decimal('100.00'),'card_fee':invoice.card_fee})
        self.assertIn('red-notice',html)
        self.assertIn('103.00',html)
        self.assertTrue(build_pdf(invoice).startswith(b'%PDF-'))

    def test_invoice_can_be_sent_approved_and_kept_as_pdf_snapshot(self):
        invoice=self._invoice()
        self.client.force_login(self.staff)
                
        with patch('apps.invoices.views.secrets.token_urlsafe', return_value='invoice-v7-approval-token'), \
            patch.dict('os.environ', {'PLG_PUBLIC_BASE_URL': 'https://example.test'}), \
            patch('apps.estimates.review_service.smtp_connection',
                side_effect=lambda: (
                    get_connection('django.core.mail.backends.locmem.EmailBackend'),
                    'billing@example.org'
                )):
                   
            resp=self.client.post(reverse('invoice-send',args=[invoice.pk]))
            self.assertEqual(resp.status_code,302)
            invoice.refresh_from_db()
            self.assertEqual(invoice.status,'sent')
            self.assertEqual(invoice.pdf_versions.count(),1)
            self.assertEqual(invoice.review_links.filter(is_active=True).count(),1)
            self.assertEqual(len(mail.outbox),1)
            link=reverse('invoice-public-review',args=['invoice-v7-approval-token'])
            self.assertEqual(self.client.get(link).status_code,200)
            self.assertEqual(self.client.post(link,{'action':'approve'}).status_code,302)
            invoice.refresh_from_db()
            self.assertEqual(invoice.status,'accepted')
            self.assertEqual(invoice.pdf_versions.count(),1)

    def test_sent_invoice_cannot_be_edited_or_converted_before_approval(self):
        invoice=self._invoice()
        invoice.status='sent'
        invoice.save(update_fields=['status'])
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('invoice-edit',args=[invoice.pk])).status_code,302)
        self.assertEqual(self.client.post(reverse('contract-from-invoice',args=[invoice.pk])).status_code,302)
        self.assertEqual(invoice.contracts.count(),0)