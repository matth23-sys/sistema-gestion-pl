"""V9 commercial fixes: retain historical PDFs, source records and review links."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.clients.models import Client, Property
from apps.contracts.forms import ContractLines
from apps.contracts.models import Contract, ContractLine
from apps.contracts.services import build_snapshot, make_pdf
from apps.estimates.models import Estimate
from apps.invoices.models import Invoice, InvoiceDocument, InvoiceReviewLink


class Phase3V9RegressionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_superuser(
            username='v9-staff', email='staff@example.org', password='V9-Strong-Pass-123!')
        cls.customer = Client.objects.create(
            first_name='Jordan', last_name='Customer', email='jordan@example.org',
            phone='(845) 555-0100', created_by=cls.staff)
        cls.property = Property.objects.create(
            client=cls.customer, address='10 Oak Rd', city='West Harrison',
            state='NY', zip_code='10604')

    def _contract(self, number='CTR-V9-TEST'):
        return Contract.objects.create(
            number=number, client=self.customer, property=self.property,
            title='Roof renovation', payment_terms='As agreed',
            general_terms='', issued_on=timezone.localdate(),
            expires_on=timezone.localdate()+timedelta(days=20),
            payment_method='check', created_by=self.staff)

    def test_existing_contract_editor_has_no_unrequested_extra_row(self):
        contract = self._contract()
        ContractLine.objects.create(contract=contract, description='Roof work',
            quantity=1, unit_price=Decimal('100.00'))
        self.assertEqual(ContractLines(instance=contract, prefix='lines').total_form_count(), 1)
        self.client.force_login(self.staff)
        response = self.client.get(reverse('contract-edit', args=[contract.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-remove-contract-line')
        self.assertContains(response, 'plg-project-total')
        self.assertNotContains(response, 'id_total_override')

    def test_contract_draft_recalculates_total_from_items_not_old_override(self):
        contract = self._contract('CTR-V9-RECALC')
        contract.total_override = Decimal('999.00')
        contract.save(update_fields=['total_override'])
        line = ContractLine.objects.create(contract=contract, description='Roof labor',
            quantity=1, unit_price=Decimal('100.00'), sort_order=0)
        self.client.force_login(self.staff)
        response = self.client.post(reverse('contract-edit', args=[contract.pk]), {
            'client': str(self.customer.pk), 'property': str(self.property.pk),
            'title': 'Roof renovation', 'payment_method': 'check',
            'completion_date':str(timezone.localdate()+timedelta(days=30)), 'payment_terms': 'As agreed', 'deposit_amount': '20',
            'discount_percent': '10', 'tax_percent': '5.556',
            'lines-TOTAL_FORMS': '1', 'lines-INITIAL_FORMS': '1',
            'lines-MIN_NUM_FORMS': '0', 'lines-MAX_NUM_FORMS': '1000',
            'lines-0-id': str(line.pk), 'lines-0-kind': 'item',
            'lines-0-description': 'Roof labor', 'lines-0-quantity': '1',
            'lines-0-unit': 'each', 'lines-0-unit_price': '100',
            'lines-0-sort_order': '0',
        })
        self.assertEqual(response.status_code, 302)
        contract.refresh_from_db()
        self.assertIsNone(contract.total_override)
        self.assertEqual(contract.total, Decimal('95.00'))
        self.assertEqual(build_snapshot(contract)['remaining_balance'], '75.00')

    def test_contract_snapshot_v9_phone_and_item_heading(self):
        contract = self._contract('CTR-V9-PHONE')
        ContractLine.objects.create(contract=contract, description='GAF Timberline',
            quantity=2, unit_price=Decimal('100.00'))
        snap = build_snapshot(contract)
        self.assertEqual(snap['template_revision'], 'contract_v9_1')
        self.assertEqual(snap['customer_phone'], '(845) 555-0100')
        html = render_to_string('pdf/contract_v9_1.html', {
            's': snap, 'logo': snap['logo_image'],
            'company_signature': snap['company_signature_image'], 'signed': None,
        })
        self.assertIn('ITEMS &amp; LABOR', html)
        self.assertIn('(845) 555-0100', html)
        self.assertNotIn('Work Phone', html)

    def test_legacy_v5_v6_templates_remain_unchanged_for_signing(self):
        class FakeHTML:
            def __init__(self, *, string): self.content = string
            def write_pdf(self): return b'%PDF-test'
        with patch('apps.contracts.services.render_to_string', return_value='<p>PDF</p>') as render, \
             patch('weasyprint.HTML', FakeHTML):
            self.assertEqual(make_pdf({'template_revision':'contract_v6'}), b'%PDF-test')
            self.assertEqual(render.call_args.args[0], 'pdf/contract.html')
            self.assertEqual(make_pdf({'template_revision':'contract_v9'}), b'%PDF-test')
            self.assertEqual(render.call_args.args[0], 'pdf/contract_v9.html')
            self.assertEqual(make_pdf({'template_revision':'contract_v5'}), b'%PDF-test')
            self.assertEqual(render.call_args.args[0], 'pdf/contract_legacy_v5.html')

    def test_invoice_originated_from_accepted_estimate_can_reopen_after_changes(self):
        estimate = Estimate.objects.create(
            number='ETM-V9-APPROVED', client=self.customer, property=self.property,
            title='Approved roof', date=timezone.localdate(),
            valid_until=timezone.localdate()+timedelta(days=20),
            status='accepted', created_by=self.staff)
        invoice = Invoice.objects.create(
            number='INV-V9-CHANGES', client=self.customer, property=self.property,
            source_estimate=estimate, title='Revised roof', amount=Decimal('100.00'),
            status='changes_requested')
        document = InvoiceDocument.objects.create(invoice=invoice, version=1)
        InvoiceReviewLink.objects.create(
            invoice=invoice, document=document, token_digest='a'*64,
            recipient_email=self.customer.email, expires_at=timezone.now()+timedelta(days=2),
            decision='changes', change_request='Change the roof color', is_active=False)
        self.client.force_login(self.staff)
        response = self.client.post(reverse('invoice-reopen', args=[invoice.pk]))
        self.assertEqual(response.status_code, 302)
        invoice.refresh_from_db()
        estimate.refresh_from_db()
        self.assertEqual(invoice.status, 'draft')
        self.assertEqual(estimate.status, 'accepted')
        self.assertEqual(invoice.pdf_versions.count(), 1)
        self.assertEqual(self.client.get(reverse('invoice-edit', args=[invoice.pk])).status_code, 200)

    def test_contract_download_response_is_attachment(self):
        from io import BytesIO
        from types import SimpleNamespace
        from django.test import RequestFactory
        file_obj=SimpleNamespace(open=lambda mode:BytesIO(b'%PDF-example'))
        contract=self._contract('CTR-V9-DOWNLOAD')
        version=SimpleNamespace(pk=99, contract=contract, number=1, signed_pdf=None, pdf=file_obj)
        with patch('apps.contracts.views.get_object_or_404', return_value=version), \
             patch('apps.contracts.views.FileResponse') as response, \
             patch('apps.contracts.views.record'):
            from apps.contracts.views import contract_pdf
            request=RequestFactory().get(reverse('contract-pdf', args=[contract.pk, 99]))
            request.user=self.staff
            contract_pdf(request, contract.pk, 99)
        self.assertTrue(response.call_args.kwargs['as_attachment'])
        self.assertIn('CTR-V9-DOWNLOAD', response.call_args.kwargs['filename'])

    def test_pdfs_have_terms_link_without_status_block(self):
        for template in ('pdf/estimate.html', 'pdf/invoice.html'):
            # The templates are exercised with a minimal context so optional
            # elements do not require a database-specific PDF renderer.
            content = render_to_string(template, {})
            self.assertNotIn('<div class="status-block">', content)
            self.assertIn('https://roofingprolegacycorp.com/terms-and-conditions/', content)
            self.assertNotIn('No payment is requested by this estimate PDF', content)

    def test_signed_confirmation_template_renders_user_requested_summary(self):
        content = render_to_string('emails/contract_signed_confirmation.html', {
            'company_name':'Pro Legacy Corp','client_name':'Jordan Customer',
            'contract_number':'CTR-V9-NEW','signed_date':timezone.now(),
            'logo_cid':'plg-contract-logo',
        })
        self.assertIn('Jordan Customer', content)
        self.assertIn('CTR-V9-NEW', content)
        self.assertIn('cid:plg-contract-logo', content)
        self.assertIn('Executed &amp; Attached', content)
        self.assertIn('Scheduling', content)

    def test_contract_review_mail_includes_both_actions_and_supplied_reviews(self):
        contract = self._contract('CTR-V9-EMAIL')
        content = render_to_string('emails/contract_sent.html', {
            'company':None, 'contract':contract,
            'url':'https://crm.example.org/review/test', 'message':'Please sign',
            'logo_cid':'',
        })
        self.assertIn('Review &amp; Sign Contract', content)
        self.assertIn('Request Changes', content)
        self.assertIn('Verified Reputation', content)
