"""Regression: validate before creating a contract, one-click receivables."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import TestCase, Client as HTTPClient, override_settings
from django.urls import reverse
from django.utils import timezone
from apps.clients.models import Client, Property
from apps.contracts.models import Contract, ContractVersion
from apps.invoices.models import Invoice, InvoiceLine
from apps.billing.models import BillingAccount, BillingPayment
from apps.billing.services import create_billing, record_manual_payment
from django.core.exceptions import ValidationError


class ContractBillingFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_superuser(username='billing-flow-admin', email='admin@example.org', password='Test-pass-2026')
        cls.customer = Client.objects.create(first_name='Jordan', last_name='Owner', email='customer@example.org', created_by=cls.staff)
        cls.property = Property.objects.create(client=cls.customer, address='1 Main St', city='White Plains', state='NY', zip_code='10601')

    def setUp(self):
        self.client.force_login(self.staff)
        self.today = timezone.localdate()
        self.completion = self.today + timedelta(days=30)

    def contract_data(self, **changes):
        data = {'client': str(self.customer.pk), 'property': str(self.property.pk),
            'title': 'Roof work', 'payment_method': 'card', 'issued_on': str(self.today),
            'expires_on': str(self.today+timedelta(days=14)), 'completion_date': str(self.completion),
            'deposit_amount': '10', 'discount_percent': '0', 'tax_percent': '0',
            'lines-TOTAL_FORMS': '1', 'lines-INITIAL_FORMS': '0', 'lines-MIN_NUM_FORMS': '0',
            'lines-MAX_NUM_FORMS': '1000', 'lines-0-kind': 'item', 'lines-0-description': 'Roof labor',
            'lines-0-quantity': '1', 'lines-0-unit': 'each', 'lines-0-unit_price': '20', 'lines-0-sort_order': '0'}
        data.update(changes)
        return data

    def test_invalid_financial_terms_never_create_contract(self):
        cases = (
            ({'deposit_amount': '0'}, 'deposit_amount'),
            ({'deposit_amount': '21'}, 'deposit_amount'),
            ({'lines-0-unit_price': '0'}, 'deposit_amount'),
            ({'completion_date': ''}, 'completion_date'),
            ({'completion_date': str(self.today-timedelta(days=1))}, 'completion_date'),
        )
        for changes, field in cases:
            with self.subTest(changes=changes):
                # Keep each case independent: even a wrongly saved contract is
                # rolled back, without masking the assertion or the next case.
                with transaction.atomic():
                    try:
                        self.assertFalse(Contract.objects.exists())
                        response = self.client.post(reverse('contract-create'), self.contract_data(**changes))
                        self.assertFalse(Contract.objects.exists(), 'Invalid terms persisted a contract.')
                        self.assertFalse(BillingAccount.objects.exists())
                        self.assertEqual(response.status_code, 200)
                        self.assertIn(field, response.context['form'].errors)
                    finally:
                        transaction.set_rollback(True)

    def test_valid_contract_and_no_card_fee(self):
        response = self.client.post(reverse('contract-create'), self.contract_data())
        self.assertEqual(response.status_code, 302)
        contract = Contract.objects.get()
        self.assertEqual(contract.total, Decimal('20.00'))
        self.assertEqual(contract.deposit_amount, Decimal('10.00'))
        self.assertFalse(BillingAccount.objects.exists())

    def test_invoice_conversion_requires_payment_schedule_without_creating_draft(self):
        invoice = Invoice.objects.create(number='INV-BILL-FLOW', client=self.customer, property=self.property,
            amount=Decimal('20'), title='Roof work', payment_method='check')
        InvoiceLine.objects.create(invoice=invoice, description='Labor', quantity=1, unit_price=Decimal('20'))
        url = reverse('contract-from-invoice', args=[invoice.pk])
        self.assertContains(self.client.post(url), 'Initial deposit')
        self.assertFalse(Contract.objects.exists())
        self.assertEqual(self.client.post(url, {'deposit_amount':'0','completion_date':str(self.completion)}).status_code, 200)
        self.assertFalse(Contract.objects.exists())
        self.assertEqual(self.client.post(url, {'deposit_amount':'5','completion_date':str(self.completion)}).status_code, 302)
        contract = Contract.objects.get(source_invoice=invoice)
        self.assertEqual(contract.total, Decimal('20.00'))
        self.assertEqual(contract.deposit_amount, Decimal('5.00'))
        self.assertEqual(contract.lines.count(), 1)
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(Contract.objects.count(), 1)
        self.assertFalse(BillingAccount.objects.exists())

    def signed_contract(self, method='check'):
        contract = Contract.objects.create(number='CTR-BILL-FLOW', client=self.customer, property=self.property,
            title='Roof work', total=Decimal('20'), subtotal=Decimal('20'), deposit_amount=Decimal('5'),
            status='signed', payment_method=method, completion_date=self.completion, created_by=self.staff)
        ContractVersion.objects.create(contract=contract, number=1, snapshot={}, pdf='contracts/test.pdf',
            pdf_sha256='a'*64, accepted_at=timezone.now()-timedelta(days=2))
        return contract

    @patch('apps.billing.tasks.send_initial_payment_request.delay')
    def test_one_click_billing_copies_amounts_and_dates_and_is_idempotent(self, email):
        contract = self.signed_contract()
        url = reverse('billing-create')
        # Extra date inputs from a stale client must not override signed terms.
        response = self.client.post(url, {'contract':contract.pk, 'initial_due':str(self.today), 'final_due':str(self.today)})
        account = BillingAccount.objects.get(contract=contract)
        self.assertRedirects(response, reverse('billing-detail', args=[account.pk]), fetch_redirect_response=False)
        self.assertEqual(account.agreed_total, Decimal('20.00'))
        initial, final = account.installments.get(kind='initial'), account.installments.get(kind='final')
        self.assertEqual((initial.amount, final.amount), (Decimal('5.00'), Decimal('15.00')))
        self.assertEqual(initial.due_date, timezone.localdate(contract.versions.get().accepted_at))
        self.assertEqual(final.due_date, self.completion)
        self.assertEqual(self.client.post(url, {'contract':contract.pk}).status_code, 302)
        self.assertEqual(BillingAccount.objects.count(), 1)
        self.assertEqual(account.installments.count(), 2)
        email.assert_called_once()

    def test_billing_get_and_post_without_csrf_do_not_create(self):
        contract = self.signed_contract()
        browser = HTTPClient(enforce_csrf_checks=True)
        browser.force_login(self.staff)
        self.assertEqual(browser.get(reverse('billing-create'), {'contract':contract.pk}).status_code, 200)
        self.assertEqual(browser.post(reverse('billing-create'), {'contract':contract.pk}).status_code, 403)
        self.assertFalse(BillingAccount.objects.exists())

    @patch('apps.billing.tasks.send_initial_payment_request.delay')
    @patch('apps.billing.views.stripe_service.checkout', side_effect=RuntimeError('Provider unavailable'))
    def test_stripe_failure_preserves_billing_and_does_not_send_provisional_email(self, checkout, email):
        contract = self.signed_contract(method='card')
        response = self.client.post(reverse('billing-create'), {'contract':contract.pk})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(BillingAccount.objects.filter(contract=contract).exists())
        checkout.assert_called_once()
        email.assert_not_called()

    @patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub')
    @patch('stripe.checkout.Session.expire')
    def test_manual_payment_expires_checkout_for_affected_installment(self, expire, credentials):
        account, _ = create_billing(self.signed_contract(method='card').pk, user=self.staff)
        initial = account.installments.get(kind='initial')
        final = account.installments.get(kind='final')
        first = BillingPayment.objects.create(account=account, installment=initial, method='stripe', amount=initial.amount,
            stripe_session_id='cs_test_initial', stripe_checkout_url='https://checkout.stripe.com/c/pay/initial',
            checkout_expires_at=timezone.now()+timedelta(hours=1))
        second = BillingPayment.objects.create(account=account, installment=final, method='stripe', amount=final.amount,
            stripe_session_id='cs_test_final', stripe_checkout_url='https://checkout.stripe.com/c/pay/final',
            checkout_expires_at=timezone.now()+timedelta(hours=1))
        record_manual_payment(account.pk, initial.pk, '2', 'cash', user=self.staff)
        first.refresh_from_db(); second.refresh_from_db()
        self.assertEqual(first.status, 'expired')
        self.assertEqual(second.status, 'pending')
        self.assertEqual(initial.balance, Decimal('3.00'))
        expire.assert_called_once_with('cs_test_initial', api_key='sk_test_stub')

    @patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub')
    @patch('apps.billing.stripe_service.public_base', side_effect=ValidationError('Invalid origin'))
    def test_bad_origin_does_not_reserve_unusable_checkout(self, public_base, credentials):
        from apps.billing.stripe_service import checkout
        account, _ = create_billing(self.signed_contract(method='card').pk, user=self.staff)
        initial = account.installments.get(kind='initial')
        with self.assertRaises(ValidationError):
            checkout(account.pk, initial.pk)
        self.assertFalse(BillingPayment.objects.filter(account=account).exists())


    @override_settings(DEBUG=True)
    def test_sandbox_card_subtotal_fee_snapshot_and_checkout(self):
        from types import SimpleNamespace
        from apps.settings_app.models import PaymentConfiguration
        from apps.contracts.services import build_snapshot
        from apps.contracts.pricing import TEST_CARD_NOTICE
        from apps.billing.stripe_service import checkout
        PaymentConfiguration.objects.create(stripe_enabled=True, stripe_mode='test')
        response = self.client.post(reverse('contract-create'), self.contract_data(discount_percent='10', tax_percent='10'))
        self.assertEqual(response.status_code, 302)
        contract = Contract.objects.get()
        # 20 - 2 + 1.80 + 0.60 (3% of subtotal, not after tax).
        self.assertEqual(contract.total, Decimal('20.40'))
        snapshot = build_snapshot(contract)
        self.assertEqual(snapshot['card_fee_amount'], '0.60')
        self.assertEqual(snapshot['card_fee_notice'], TEST_CARD_NOTICE)
        self.assertTrue(snapshot['test_card_surcharge'])
        self.assertEqual(snapshot['remaining_balance'], '10.40')
        contract.status = 'signed'
        contract.save(update_fields=['status'])
        ContractVersion.objects.create(contract=contract, number=1, snapshot=snapshot,
            pdf='contracts/test.pdf', pdf_sha256='a'*64, accepted_at=timezone.now())
        account, _ = create_billing(contract.pk, user=self.staff)
        final = account.installments.get(kind='final')
        self.assertEqual(final.amount, Decimal('10.40'))
        session = SimpleNamespace(id='cs_test_fee', url='https://checkout.stripe.com/c/pay/cs_test_fee',
            expires_at=int((timezone.now()+timedelta(hours=1)).timestamp()))
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('apps.billing.stripe_service.public_base', return_value='http://localhost:8088'), \
             patch('stripe.checkout.Session.create', return_value=session) as create:
            payment, _ = checkout(account.pk, final.pk)
            self.assertEqual(payment.amount, Decimal('10.40'))
            self.assertEqual(create.call_args.kwargs['line_items'][0]['price_data']['unit_amount'], 1040)
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_live_stub'):
            with self.assertRaises(ValidationError):
                checkout(account.pk, final.pk)

    @override_settings(DEBUG=True)
    def test_sandbox_fee_excludes_ct_and_other_methods_and_live(self):
        from apps.settings_app.models import PaymentConfiguration
        from apps.contracts.pricing import price_breakdown, test_card_surcharge_enabled
        cfg = PaymentConfiguration.objects.create(stripe_enabled=True, stripe_mode='test')
        self.assertTrue(test_card_surcharge_enabled())
        for state, method, expected in [('CT', 'card', '20.00'), ('NJ', 'check', '20.00'), ('NJ', 'card', '20.60')]:
            self.assertEqual(price_breakdown(20, 0, 0, None, method, state, test_surcharge=True)['total'], Decimal(expected))
        cfg.stripe_mode = 'live'
        cfg.save(update_fields=['stripe_mode'])
        self.assertFalse(test_card_surcharge_enabled())
        self.assertEqual(self.client.post(reverse('contract-create'), self.contract_data()).status_code, 302)
        self.assertEqual(Contract.objects.get().total, Decimal('20.00'))
