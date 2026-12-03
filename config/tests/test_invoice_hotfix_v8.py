"""V8: regression checks for photo upload, Invoice formset, layout, and secure review.

These tests use the existing application models, migrations and routes.
"""
import hashlib
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from PIL import Image
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as HttpClient, TestCase
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.clients.models import Client, Property
from apps.estimates.models import Estimate
from apps.invoices.models import Invoice, InvoiceDocument, InvoiceLine, InvoiceReviewLink
from apps.invoices.services import build_pdf


class InvoiceHotfixV8Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_superuser(
            username='plg-v8-admin', email='v8-admin@example.com', password='StrongPass123!'
        )
        cls.customer = Client.objects.create(
            first_name='Taylor', last_name='Roofowner', email='client@example.com', created_by=cls.staff
        )
        cls.property = Property.objects.create(
            client=cls.customer, address='11 Oak Street', city='West Harrison', state='NY', zip_code='10604'
        )

    def post_data(self):
        return {
            'client': str(self.customer.pk), 'property': str(self.property.pk),
            'title': 'Roof service', 'date': str(timezone.localdate()),
            'valid_until': str(timezone.localdate() + timedelta(days=30)),
            'scope': 'Install new roof', 'terms': 'Deposit and final payment',
            'discount_percent': '0', 'tax_percent': '0', 'payment_method': 'check',
            'lines-TOTAL_FORMS': '1', 'lines-INITIAL_FORMS': '0',
            'lines-MIN_NUM_FORMS': '0', 'lines-MAX_NUM_FORMS': '1000',
            'lines-0-kind': 'item', 'lines-0-description': 'Roof installation',
            'lines-0-quantity': '1', 'lines-0-unit': 'each',
            'lines-0-unit_price': '175.00', 'lines-0-sort_order': '0',
        }

    def test_invoice_form_saves_entered_rows_and_allows_send(self):
        self.client.force_login(self.staff)
        data = self.post_data()
        response = self.client.post(reverse('invoice-create'), data=data)
        self.assertEqual(response.status_code, 302, str(getattr(response, 'context', '')))
        obj = Invoice.objects.get(title='Roof service')
        self.assertEqual(obj.lines.count(), 1)
        self.assertEqual(obj.amount, Decimal('175.00'))
        response = self.client.get(reverse('invoice-readonly-detail', args=[obj.pk]))
        self.assertContains(response, 'Send invoice email')

    def test_adding_new_line_and_deleting_original_line_in_post(self):
        self.client.force_login(self.staff)
        first = self.client.post(reverse('invoice-create'), data=self.post_data())
        self.assertEqual(first.status_code, 302)
        obj = Invoice.objects.get(title='Roof service')
        existing = obj.lines.get()
        data = self.post_data()
        data['lines-TOTAL_FORMS'] = '2'
        data['lines-INITIAL_FORMS'] = '1'
        data['lines-0-id'] = str(existing.pk)
        data['lines-0-DELETE'] = 'on'
        data.update({
            'lines-1-kind': 'material', 'lines-1-description': 'Shingles',
            'lines-1-notes': 'New stock', 'lines-1-quantity': '2',
            'lines-1-unit': 'bundle', 'lines-1-unit_price': '50.00',
            'lines-1-sort_order': '1',
        })
        response = self.client.post(reverse('invoice-edit', args=[obj.pk]), data=data)
        self.assertEqual(response.status_code, 302, str(getattr(response, 'context', '')))
        obj.refresh_from_db()
        self.assertEqual(obj.lines.count(), 1)
        self.assertEqual(obj.lines.get().description, 'Shingles')
        self.assertEqual(obj.amount, Decimal('100.00'))

    def test_delete_button_hides_row_even_with_grid_css(self):
        self.client.force_login(self.staff)
        page = self.client.get(reverse('invoice-create'))
        self.assertContains(page, '.ivf-line[hidden]{display:none!important}')
        self.assertContains(page, 'data-remove-invoice-line')
        self.assertContains(page, 'id_lines-TOTAL_FORMS')

    def test_estimate_photo_upload_uses_uuid_without_nameerror(self):
        self.client.force_login(self.staff)
        estimate = Estimate.objects.create(
            number='ETM-V8-TEST', title='Roof', client=self.customer, property=self.property,
            date=timezone.localdate(), valid_until=timezone.localdate() + timedelta(days=10),
            created_by=self.staff,
        )
        buffer = BytesIO()
        Image.new('RGB', (20, 20), color=(10, 30, 50)).save(buffer, 'JPEG')
        uploaded = SimpleUploadedFile('work.jpg', buffer.getvalue(), content_type='image/jpeg')
        response = self.client.post(reverse('estimate-file-upload', args=[estimate.pk]), {'file': [uploaded]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(estimate.documents.filter(kind='photo').count(), 1)

    def test_invoice_pdf_uses_estimate_style_and_line_amounts(self):
        invoice = Invoice.objects.create(
            number='INV-V8-TEST', client=self.customer, property=self.property,
            title='New roof', amount=Decimal('206.00'), payment_method='card',
            card_surcharge_percent=Decimal('3.00'), valid_until=timezone.localdate() + timedelta(days=10)
        )
        InvoiceLine.objects.create(invoice=invoice, kind='material', description='Shingles', quantity='2', unit_price='100.00')
        from django.template.loader import get_template
        template = get_template('pdf/invoice.html').template.source
        self.assertIn('.brand-head', template)
        self.assertIn('.document-heading', template)
        self.assertIn('.red-note', template)
        self.assertIn('INVOICE', template)
        self.assertIn('invoice.amount', template)
        self.assertIn('line.amount', template)
        self.assertTrue(build_pdf(invoice).startswith(b'%PDF-'))

    def test_invoice_review_get_sets_csrf_cookie_and_post_is_accepted(self):
        invoice = Invoice.objects.create(
            number='INV-V8-REVIEW', client=self.customer, property=self.property,
            title='Review', amount=Decimal('100.00'), status='sent',
        )
        document = InvoiceDocument(invoice=invoice, version=1, sha256='0' * 64)
        document.file.save('v8-test.pdf', ContentFile(b'%PDF-v8-fixture'), save=True)
        token = 'secure-v8-invoice-customer-token'
        InvoiceReviewLink.objects.create(
            invoice=invoice, document=document, recipient_email=self.customer.email,
            token_digest=hashlib.sha256(token.encode()).hexdigest(), is_active=True,
            expires_at=timezone.now() + timedelta(days=7),
        )
        browser = HttpClient(enforce_csrf_checks=True)
        url = reverse('invoice-public-review', args=[token])
        response = browser.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Referrer-Policy'], 'same-origin')
        self.assertIn('csrftoken', browser.cookies)
        with patch('apps.estimates.review_service.smtp_connection', side_effect=RuntimeError('No outbound email in tests')):
            posted = browser.post(url, {'action': 'approve', 'csrfmiddlewaretoken': browser.cookies['csrftoken'].value},
                                  HTTP_REFERER='http://testserver' + url)
        self.assertEqual(posted.status_code, 302)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, 'accepted')

    def test_styled_invoice_email_template_has_review_actions(self):
        html = render_to_string('emails/invoice_sent.html', {
            'company_name': 'Pro Legacy Corp', 'client_name': 'Taylor',
            'number': 'INV-EXAMPLE', 'total': Decimal('100'), 'valid_until': None,
            'website_url': '', 'review_url': 'https://example.org/invoices/review/token/',
            'logo_cid': None, 'phone': '555-0000',
        })
        self.assertIn('Approve / Review Invoice', html)
        self.assertIn('Request Changes', html)
        self.assertIn('INV-EXAMPLE', html)
        self.assertIn('background:#102137', html)
