"""V9.1: percentages, safe edit availability, and requested contract mail."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.clients.models import Client, Property
from apps.contracts.forms import ContractForm
from apps.contracts.models import Contract, ContractLine
from apps.estimates.models import Estimate
from apps.invoices.models import Invoice, InvoiceLine


class CommercialPercentageUIV91Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_superuser(
            username='v91-staff', email='admin@example.org', password='TestPasswordVeryStrong!'
        )
        cls.customer = Client.objects.create(
            first_name='Taylor', last_name='Customer', email='customer@example.org',
            created_by=cls.staff,
        )
        cls.property = Property.objects.create(
            client=cls.customer, address='12 Main Street', city='West Harrison',
            state='NY', zip_code='10604',
        )

    def _invoice(self, number='INV-V91-TEST'):
        invoice = Invoice.objects.create(
            number=number, client=self.customer, property=self.property,
            title='New roof', status='draft', payment_method='check',
            discount_percent=Decimal('20'), tax_percent=Decimal('10'),
            discount_amount=Decimal('100'), tax_amount=Decimal('40'),
            amount=Decimal('440'),
        )
        InvoiceLine.objects.create(
            invoice=invoice, description='Roof installation', quantity=1,
            unit_price=Decimal('500'),
        )
        return invoice

    def _contract(self, number='CTR-V91-TEST', *, invoice=None):
        contract = Contract.objects.create(
            number=number, client=self.customer, property=self.property,
            title='New roof', status='draft', payment_method='check',
            source_invoice=invoice, payment_terms='At completion',
            general_terms='', issued_on=timezone.localdate(),
            expires_on=timezone.localdate()+timedelta(days=10),
            created_by=self.staff, subtotal=Decimal('500'),
            discount_amount=Decimal('100'), tax_amount=Decimal('40'),
            total=Decimal('440'),
        )
        line=ContractLine.objects.create(
            contract=contract, description='Roof installation', quantity=1,
            unit_price=Decimal('500'), sort_order=0,
        )
        return contract, line

    def test_estimate_and_invoice_discount_columns_are_percentage_based(self):
        self.assertIsNotNone(Estimate._meta.get_field('discount_percent'))
        self.assertIsNotNone(Invoice._meta.get_field('discount_percent'))
        self.assertIn('discount_percent', __import__('apps.invoices.forms', fromlist=['InvoiceForm']).InvoiceForm.base_fields)

    def test_manual_contract_editor_shows_discount_percent_and_uses_it(self):
        contract, line = self._contract()
        self.client.force_login(self.staff)
        response = self.client.get(reverse('contract-edit', args=[contract.pk]))
        self.assertContains(response, 'Discount (%)')
        self.assertContains(response, 'name="discount_percent"')
        self.assertNotContains(response, 'name="discount_amount"')
        self.assertEqual(response.context['form'].initial['discount_percent'], Decimal('20.000'))
        post = {
            'client':str(self.customer.pk), 'property':str(self.property.pk),
            'title':'New roof', 'payment_method':'check',
            'completion_date':str(timezone.localdate()+timedelta(days=30)), 'payment_terms':'At completion', 'discount_percent':'10',
            'tax_percent':'5', 'deposit_amount':'50',
            'lines-TOTAL_FORMS':'1', 'lines-INITIAL_FORMS':'1',
            'lines-MIN_NUM_FORMS':'0', 'lines-MAX_NUM_FORMS':'1000',
            'lines-0-id':str(line.pk), 'lines-0-kind':'item',
            'lines-0-description':'Roof installation',
            'lines-0-quantity':'1', 'lines-0-unit':'each',
            'lines-0-unit_price':'500', 'lines-0-sort_order':'0',
        }
        response = self.client.post(reverse('contract-edit', args=[contract.pk]), post)
        self.assertEqual(response.status_code,302)
        contract.refresh_from_db()
        self.assertEqual(contract.discount_amount, Decimal('50.00'))
        self.assertEqual(contract.tax_amount, Decimal('22.50'))
        self.assertEqual(contract.total, Decimal('472.50'))

    def test_converted_invoice_percentage_is_displayed_without_changing_invoice(self):
        invoice = self._invoice()
        contract, line = self._contract('CTR-V91-INVOICE', invoice=invoice)
        form = ContractForm(instance=contract)
        self.assertEqual(form.initial['discount_percent'], Decimal('20.000'))
        self.assertEqual(form.initial['tax_percent'], Decimal('10.000'))
        self.assertEqual(invoice.amount, Decimal('440'))

    def test_invoice_detail_edit_action_for_eligible_draft_and_no_technical_warning(self):
        invoice = self._invoice()
        self.client.force_login(self.staff)
        response = self.client.get(reverse('invoice-readonly-detail',args=[invoice.pk]))
        self.assertEqual(response.status_code,200)
        self.assertContains(response, 'Edit Invoice')
        self.assertContains(response, reverse('invoice-edit', args=[invoice.pk]))
        self.assertNotContains(response, 'PLG_PUBLIC_BASE_URL is not configured')
        self.assertContains(response, 'Discount (20.00%)')

    def test_invoice_with_contract_is_locked_and_has_contract_link(self):
        invoice = self._invoice('INV-V91-LOCKED')
        contract, line = self._contract('CTR-V91-LOCKED', invoice=invoice)
        self.client.force_login(self.staff)
        response=self.client.get(reverse('invoice-readonly-detail',args=[invoice.pk]))
        self.assertContains(response,'Edit Invoice (Locked)')
        self.assertContains(response,'Open Contract')
        self.assertNotContains(response, 'href="'+reverse('invoice-edit',args=[invoice.pk])+'"')
        self.assertNotContains(response,'Convert to Contract')

    def test_contract_mail_has_user_supplied_reviews_and_buttons(self):
        contract, line = self._contract()
        html=render_to_string('emails/contract_sent.html',{
            'contract':contract,'company':None, 'logo_cid':'plg-contract-logo',
            'message':'Please review', 'url':'https://example.test/contracts/review/token',
        })
        for text in ('Trung Ph', 'Angel Marcatoma', 'Waneta Jay',
                     'Review &amp; Sign Contract','Request Changes','Verified Reputation'):
            self.assertIn(text,html)
