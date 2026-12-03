from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.billing.models import BillingAccount
from apps.clients.models import Client, Property
from apps.contracts.models import Contract


class ContractDetailLayoutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(
            username='contract-layout-admin', email='layout@example.com',
            password='LayoutTest123!')
        cls.customer = Client.objects.create(first_name='Layout', last_name='Customer',
            email='customer@example.com', created_by=cls.user)
        cls.property = Property.objects.create(client=cls.customer, address='1 Main St',
            city='Albany', state='NY', zip_code='12207')
        cls.contract = Contract.objects.create(number='CTR-LAYOUT-001', client=cls.customer,
            property=cls.property, title='Layout test', status='signed',
            total=Decimal('20.00'), deposit_amount=Decimal('10.00'), created_by=cls.user)

    def setUp(self):
        self.client.force_login(self.user)

    def detail(self):
        response = self.client.get(reverse('contract-detail', args=[self.contract.pk]))
        self.assertEqual(response.status_code, 200)
        return response

    def test_shared_header_search_and_cancellation_order(self):
        response = self.detail()
        self.assertContains(response, 'Commercial quick navigation')
        self.assertContains(response, '+ New Contract')
        self.assertContains(response, '<form method="get" action="%s" class="plg-reg-filters">' % reverse('contract-list'))
        self.assertContains(response, 'name="status"')
        self.assertContains(response, 'value="signed"')
        html = response.content.decode()
        markers = ['class="plg-reg-hero"', 'class="plg-reg-filters"',
            'Create Billing for this Contract', 'Create / Open Documentary Invoice',
            'Contract PDF Preview', 'Contract Versions', 'Customer Responses',
            'Cancel Contract (requires reason']
        positions = [html.index(marker) for marker in markers]
        self.assertEqual(positions, sorted(positions))
        self.assertContains(response, 'action="%s"' % reverse('contract-cancel', args=[self.contract.pk]))
        self.assertContains(response, 'name="reason"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_existing_billing_action_and_invoice_action_remain_available(self):
        account = BillingAccount.objects.create(contract=self.contract, number='BILL-LAYOUT-001',
            agreed_total=Decimal('20.00'), created_by=self.user)
        response = self.detail()
        self.assertContains(response, 'href="%s"' % reverse('billing-detail', args=[account.pk]))
        self.assertContains(response, 'View Contract Billing')
        self.assertNotContains(response, 'Create Billing for this Contract')
        self.assertContains(response, 'action="%s"' % reverse('invoice-from-contract', args=[self.contract.pk]))

    def test_draft_actions_and_void_cancellation_visibility(self):
        self.contract.status = 'draft'
        self.contract.save(update_fields=['status'])
        response = self.detail()
        self.assertContains(response, 'Edit Contract')
        self.assertContains(response, 'Review &amp; Send Email')
        self.assertNotContains(response, 'Create Billing for this Contract')
        self.assertNotContains(response, 'Create / Open Documentary Invoice')
        self.contract.status = 'void'
        self.contract.save(update_fields=['status'])
        response = self.detail()
        self.assertNotContains(response, 'Cancel Contract (requires reason')
