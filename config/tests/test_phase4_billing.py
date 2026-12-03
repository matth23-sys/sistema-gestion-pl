"""Phase 4: contract-only receivables, partial payments, Stripe idempotency and financing."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from apps.clients.models import Client, Property
from apps.contracts.models import Contract, ContractVersion
from apps.invoices.models import Invoice
from apps.billing.models import (
    BillingAccount, BillingInstallment, BillingPayment, BillingRefund,
    BillingAdjustment, StripeWebhookEvent, FinancingPlan, FinancingInstallment, BillingReminder
)
from apps.billing.services import create_billing, record_manual_payment, create_refund, adjust_balance, change_final_due
from apps.billing.stripe_service import handle_verified_event


def remote_checkout_payload(payment, *, status='complete', payment_status='paid', **overrides):
    data = {'id': payment.stripe_session_id, 'mode': 'payment', 'livemode': False,
        'currency': 'usd', 'amount_total': int(payment.amount * 100), 'status': status,
        'payment_status': payment_status, 'payment_intent': 'pi_reconcile_' + str(payment.pk),
        'metadata': {'billing_payment_id': str(payment.pk), 'contract_id': str(payment.account.contract_id),
            'billing_account_id': str(payment.account_id), 'installment_id': str(payment.installment_id)}}
    data.update(overrides)
    return data


class Phase4BillingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff=get_user_model().objects.create_superuser(username='finance-admin',email='owner@example.org',password='Strong-pass-2026')
        cls.customer=Client.objects.create(first_name='Jordan',last_name='Owner',email='customer@example.org',created_by=cls.staff)
        cls.property=Property.objects.create(client=cls.customer,address='123 Main St',city='West Harrison',state='NY',zip_code='10604')

    def contract(self, number='CTR-BILL-TEST', status='signed', method='check', amount='1500.00',deposit='500.00'):
        c=Contract.objects.create(number=number,client=self.customer,property=self.property,
            title='New Roof',status=status,total=Decimal(amount),deposit_amount=Decimal(deposit),
            subtotal=Decimal(amount),completion_date=timezone.localdate()+timedelta(days=15),
            payment_method=method,created_by=self.staff,payment_terms='Initial and final',general_terms='Agreement')
        if status == 'signed':
            ContractVersion.objects.create(contract=c,number=1,snapshot={},pdf='contracts/test.pdf',
                pdf_sha256='a'*64,accepted_at=timezone.now())
        return c

    def account(self, number='CTR-BILL-TEST', method='check'):
        c=self.contract(number=number,method=method)
        billing,_=create_billing(c.pk,user=self.staff)
        return billing

    def test_billing_requires_signed_contract(self):
        c=self.contract(status='draft')
        with self.assertRaises(ValidationError):
            create_billing(c.pk,user=self.staff)
        self.assertFalse(BillingAccount.objects.filter(contract=c).exists())

    def test_contract_signed_without_accepted_version_is_rejected(self):
        c=self.contract(status='draft')
        c.status='signed';c.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            create_billing(c.pk)

    def test_exactly_one_billing_per_contract(self):
        c=self.contract()
        first,created=create_billing(c.pk,user=self.staff)
        second,created2=create_billing(c.pk,user=self.staff)
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(first.pk,second.pk)
        self.assertEqual(BillingAccount.objects.count(),1)
        self.assertEqual(first.installments.count(),2)

    def test_initial_payment_500_from_1500_leaves_1000(self):
        acc=self.account()
        initial=acc.installments.get(kind='initial')
        payment=record_manual_payment(acc.pk,initial.pk,'500','cash',user=self.staff)
        self.assertEqual(payment.status,'confirmed')
        self.assertEqual(acc.confirmed_amount,Decimal('500.00'))
        self.assertEqual(acc.balance,Decimal('1000.00'))
        self.assertEqual(initial.balance,Decimal('0.00'))
        self.assertEqual(acc.installments.get(kind='final').balance,Decimal('1000.00'))

    def test_manual_overpayment_is_blocked(self):
        acc=self.account()
        inst=acc.installments.get(kind='initial')
        with self.assertRaises(ValidationError):
            record_manual_payment(acc.pk,inst.pk,'501','cash')
        self.assertEqual(acc.balance,Decimal('1500.00'))

    def test_check_and_zelle_require_reference(self):
        acc=self.account()
        inst=acc.installments.get(kind='initial')
        for method in ('check','zelle','financing'):
            with self.assertRaises(ValidationError):
                record_manual_payment(acc.pk,inst.pk,'20',method)
        obj=record_manual_payment(acc.pk,inst.pk,'75','zelle',reference='ZL-002')
        self.assertEqual(obj.reference,'ZL-002')

    def test_discounted_invoice_has_no_separate_billing(self):
        acc=self.account()
        inv=Invoice.objects.create(number='INV-NOT-BILLING',client=self.customer,property=self.property,
            amount=Decimal('1500'),status='accepted',title='Invoice')
        self.assertEqual(acc.contract.source_invoice_id,None)
        self.assertEqual(BillingAccount.objects.count(),1)
        self.assertFalse(hasattr(inv,'billing_account'))

    def test_manual_refund_restores_balance(self):
        acc=self.account();inst=acc.installments.get(kind='initial')
        p=record_manual_payment(acc.pk,inst.pk,'500','cash')
        refund=create_refund(p.pk,'200',reason='Duplicate deposit',user=self.staff)
        self.assertEqual(refund.status,'succeeded')
        self.assertEqual(acc.balance,Decimal('1200.00'))
        self.assertEqual(inst.balance,Decimal('200.00'))

    def test_refund_cannot_exceed_original_payment(self):
        acc=self.account();inst=acc.installments.get(kind='initial')
        p=record_manual_payment(acc.pk,inst.pk,'100','cash')
        with self.assertRaises(ValidationError):
            create_refund(p.pk,'101',reason='No')

    def test_audited_adjustment_never_exceeds_signed_contract(self):
        acc=self.account()
        with self.assertRaises(ValidationError):
            adjust_balance(acc.pk,Decimal('250'),reason='Not permitted without signed change order',user=self.staff)
        obj=adjust_balance(acc.pk,Decimal('-250'),reason='Approved customer credit',user=self.staff)
        acc.refresh_from_db()
        self.assertEqual(acc.agreed_total,Decimal('1250.00'))
        self.assertEqual(acc.installments.get(kind='initial').amount,Decimal('500.00'))
        self.assertEqual(acc.installments.get(kind='final').amount,Decimal('750.00'))
        self.assertEqual(obj.approved_by,self.staff)

    def test_final_due_date_changed_with_reason(self):
        acc=self.account()
        future=timezone.localdate()+timedelta(days=35)
        change_final_due(acc.pk,future,reason='Rain delays',user=self.staff)
        self.assertEqual(acc.installments.get(kind='final').due_date,future)
        with self.assertRaises(ValidationError):
            change_final_due(acc.pk,timezone.localdate(),reason='')

    def test_stripe_event_confirms_once_even_if_delivered_twice(self):
        acc=self.account(method='card');inst=acc.installments.get(kind='initial')
        p=BillingPayment.objects.create(account=acc,installment=inst,method='stripe',amount=Decimal('500.00'),
            stripe_session_id='cs_test_unique_01',status='pending')
        payload={'id':'cs_test_unique_01','payment_status':'paid','currency':'usd','amount_total':50000,
                 'metadata':{'billing_payment_id':str(p.pk),'contract_id':str(acc.contract_id)},
                 'payment_intent':'pi_test_unique_01'}
        with patch('apps.billing.tasks.notify_payment_confirmation.delay'):
            self.assertTrue(handle_verified_event({'id':'evt_1','type':'checkout.session.completed','data':{'object':payload}}))
            self.assertFalse(handle_verified_event({'id':'evt_1','type':'checkout.session.completed','data':{'object':payload}}))
            self.assertTrue(handle_verified_event({'id':'evt_2','type':'checkout.session.completed','data':{'object':payload}}))
        p.refresh_from_db()
        self.assertEqual(p.status,'confirmed')
        self.assertEqual(acc.balance,Decimal('1000.00'))
        self.assertEqual(BillingPayment.objects.filter(status='confirmed').count(),1)

    def test_unpaid_stripe_checkout_does_not_record_payment(self):
        acc=self.account(method='card');inst=acc.installments.get(kind='initial')
        p=BillingPayment.objects.create(account=acc,installment=inst,method='stripe',amount=Decimal('500'),
            stripe_session_id='cs_test_pending_01')
        with patch('apps.billing.tasks.notify_payment_confirmation.delay') as email:
            handle_verified_event({'id':'evt_3','type':'checkout.session.completed','data':{'object':{
                'id':p.stripe_session_id,'payment_status':'unpaid'}}})
        p.refresh_from_db()
        self.assertEqual(p.status,'pending')
        self.assertEqual(acc.balance,Decimal('1500.00'))
        email.assert_not_called()

    def test_stripe_amount_mismatch_rolls_back_and_can_retry(self):
        acc=self.account(method='card');inst=acc.installments.get(kind='initial')
        p=BillingPayment.objects.create(account=acc,installment=inst,method='stripe',amount=Decimal('500'),
            stripe_session_id='cs_test_amount')
        payload={'id':'cs_test_amount','payment_status':'paid','currency':'usd','amount_total':10000,
            'payment_intent':'pi_mismatch','metadata':{'billing_payment_id':str(p.pk),'contract_id':str(acc.contract_id)}}
        with self.assertRaises(ValidationError):
            handle_verified_event({'id':'evt_bad_amount','type':'checkout.session.completed','data':{'object':payload}})
        self.assertFalse(StripeWebhookEvent.objects.filter(event_id='evt_bad_amount').exists())
        self.assertEqual(acc.balance,Decimal('1500.00'))

    def test_processing_fee_is_separate_from_owed_balance(self):
        acc=self.account(method='card');inst=acc.installments.get(kind='initial')
        record_manual_payment(acc.pk,inst.pk,'500','cash')
        self.assertEqual(acc.balance,Decimal('1000.00'))
        p=acc.payments.get()
        p.processor_fee=Decimal('14.50');p.save(update_fields=['processor_fee'])
        self.assertEqual(acc.balance,Decimal('1000.00'))

    def test_financing_plan_does_not_generate_another_receivable(self):
        acc=self.account()
        plan=FinancingPlan.objects.create(contract=acc.contract,lender_name='External Lender',
            financed_amount=Decimal('1500'),term_months=12,start_date=timezone.localdate(),status='active')
        FinancingInstallment.objects.create(plan=plan,amount=Decimal('125'),due_date=timezone.localdate()+timedelta(days=30))
        self.assertEqual(acc.balance,Decimal('1500.00'))
        self.assertEqual(BillingAccount.objects.count(),1)

    def test_billing_create_page_only_lists_signed_contract(self):
        signed=self.contract(number='CTR-LIST-SIGNED')
        draft=self.contract(number='CTR-LIST-DRAFT',status='draft')
        self.client.force_login(self.staff)
        result=self.client.get(reverse('billing-create'))
        self.assertEqual(result.status_code,200)
        self.assertContains(result,signed.number)
        self.assertNotContains(result,draft.number)

    def test_billing_cannot_be_created_from_invoice(self):
        self.client.force_login(self.staff)
        response=self.client.post(reverse('billing-create'),{'contract':'',
            'initial_due':str(timezone.localdate()),'final_due':str(timezone.localdate()+timedelta(days=10))})
        self.assertEqual(response.status_code,200)
        self.assertEqual(BillingAccount.objects.count(),0)

    def test_stripe_webhook_without_valid_signature_is_rejected(self):
        response=self.client.post(reverse('billing-stripe-webhook'),data='{}',content_type='application/json')
        self.assertEqual(response.status_code,400)
        self.assertEqual(StripeWebhookEvent.objects.count(),0)

    def test_payment_receipt_is_pdf(self):
        acc=self.account(); inst=acc.installments.get(kind='initial')
        p=record_manual_payment(acc.pk,inst.pk,'100','cash')
        self.client.force_login(self.staff)
        response=self.client.get(reverse('billing-receipt',args=[acc.pk,p.pk]))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response['Content-Type'],'application/pdf')
        self.assertIn('attachment',response['Content-Disposition'])
        self.assertTrue(b''.join(response.streaming_content).startswith(b'%PDF-'))

    def test_invoice_from_signed_contract_is_document_only(self):
        c=self.contract()
        self.client.force_login(self.staff)
        response=self.client.post(reverse('invoice-from-contract',args=[c.pk]))
        self.assertEqual(response.status_code,302)
        inv=Invoice.objects.get(source_contract=c)
        self.assertEqual(inv.amount,c.total)
        self.assertFalse(BillingAccount.objects.filter(contract=c).exists())
        second=self.client.post(reverse('invoice-from-contract',args=[c.pk]))
        self.assertEqual(second.status_code,302)
        self.assertEqual(Invoice.objects.filter(source_contract=c).count(),1)

    def test_checkout_creates_only_one_active_request(self):
        from apps.billing.stripe_service import checkout
        acc=self.account(method='card')
        inst=acc.installments.get(kind='initial')
        expire=int((timezone.now()+timedelta(hours=22)).timestamp())
        session=SimpleNamespace(id='cs_test_single',url='https://checkout.stripe.com/c/pay/test',expires_at=expire)
        with patch('apps.billing.stripe_service.stripe_credentials',return_value='sk_test_stub'), \
             patch('apps.billing.stripe_service.public_base',return_value='https://crm.example.org'), \
             patch('stripe.checkout.Session.create',return_value=session) as create:
            first,created=checkout(acc.pk,inst.pk)
            with patch('stripe.checkout.Session.retrieve', return_value=remote_checkout_payload(first, status='open', payment_status='unpaid')):
                second,created_again=checkout(acc.pk,inst.pk)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk,second.pk)
        self.assertEqual(BillingPayment.objects.filter(method='stripe').count(),1)
        create.assert_called_once()
        # Stripe API 2026-09-30.endive removed payment_method_types on creation.
        self.assertEqual(create.call_args.kwargs['allowed_payment_method_types'], ['card'])
        self.assertEqual(create.call_args.kwargs['stripe_version'], '2026-09-30.endive')
        self.assertNotIn('payment_method_types', create.call_args.kwargs)

    def test_unresolved_checkout_retry_preserves_request_key(self):
        from apps.billing.stripe_service import checkout
        acc=self.account(method='card')
        inst=acc.installments.get(kind='initial')
        session=SimpleNamespace(id='cs_test_retry', url='https://checkout.stripe.com/c/pay/retry',
            expires_at=int((timezone.now()+timedelta(hours=1)).timestamp()))
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('apps.billing.stripe_service.public_base', return_value='http://localhost:8088'), \
             patch('stripe.checkout.Session.create', side_effect=[TimeoutError('unknown result'), session]) as create:
            with self.assertRaises(TimeoutError):
                checkout(acc.pk, inst.pk)
            pending=BillingPayment.objects.get(account=acc, status='pending')
            payment, _=checkout(acc.pk, inst.pk)
        self.assertEqual(payment.pk, pending.pk)
        self.assertEqual(create.call_args_list[0].kwargs, create.call_args_list[1].kwargs)
        self.assertEqual(BillingPayment.objects.filter(account=acc).count(), 1)

    def test_old_unresolved_checkout_requires_reconciliation(self):
        from apps.billing.stripe_service import checkout
        acc=self.account(method='card')
        inst=acc.installments.get(kind='initial')
        pending=BillingPayment.objects.create(account=acc, installment=inst, amount=inst.balance, method='stripe')
        BillingPayment.objects.filter(pk=pending.pk).update(created_at=timezone.now()-timedelta(hours=25))
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('apps.billing.stripe_service.public_base', return_value='http://localhost:8088'), \
             patch('stripe.checkout.Session.create') as create:
            with self.assertRaisesMessage(ValidationError, 'older than 24 hours'):
                checkout(acc.pk, inst.pk)
        create.assert_not_called()
        pending.refresh_from_db()
        self.assertEqual(pending.status, 'pending')

    @override_settings(DEBUG=True)
    def test_sandbox_probe_creates_and_expires_without_ledger_entry(self):
        from django.core.management import call_command
        from io import StringIO
        acc=self.account(method='card')
        output=StringIO()
        session=SimpleNamespace(id='cs_test_probe', url='https://checkout.stripe.com/c/pay/probe', livemode=False)
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('apps.billing.stripe_service.public_base', return_value='http://localhost:8088'), \
             patch('stripe.checkout.Session.create', return_value=session) as create, \
             patch('stripe.checkout.Session.expire') as expire:
            call_command('stripe_checkout_diagnose', billing=acc.pk, probe=True, stdout=output)
        self.assertIn('PROBE OK', output.getvalue())
        self.assertEqual(create.call_args.kwargs['stripe_version'], '2026-09-30.endive')
        expire.assert_called_once()
        self.assertFalse(BillingPayment.objects.filter(account=acc).exists())

    @override_settings(DEBUG=True)
    def test_rejected_attempt_repair_never_retires_matching_session(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from io import StringIO
        acc=self.account(method='card')
        inst=acc.installments.get(kind='initial')
        pending=BillingPayment.objects.create(account=acc, installment=inst, amount=inst.balance, method='stripe')
        # A current SDK metadata resource has to_dict(), but no dict.get().
        metadata=SimpleNamespace(to_dict=lambda: {'billing_payment_id': str(pending.pk)})
        remote=SimpleNamespace(auto_paging_iter=lambda: iter([SimpleNamespace(metadata=metadata)]))
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('apps.billing.stripe_service.public_base', return_value='http://localhost:8088'), \
             patch('stripe.checkout.Session.list', return_value=remote):
            with self.assertRaisesMessage(CommandError, 'matching session'):
                call_command('stripe_checkout_diagnose', billing=acc.pk, retire_rejected=pending.pk,
                    verified_request='req_example', confirm_no_session=True, stdout=StringIO())
        pending.refresh_from_db()
        self.assertEqual(pending.status, 'pending')

    @override_settings(DEBUG=True)
    def test_remote_inspection_and_retirement_handle_sdk_metadata(self):
        from django.core.management import call_command
        from io import StringIO
        acc=self.account(method='card')
        inst=acc.installments.get(kind='initial')
        pending=BillingPayment.objects.create(account=acc, installment=inst, amount=inst.balance, method='stripe')
        metadata=SimpleNamespace(to_dict=lambda: {'billing_payment_id': 'unrelated'})
        remote=SimpleNamespace(auto_paging_iter=lambda: iter([SimpleNamespace(metadata=metadata)]))
        output=StringIO()
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('apps.billing.stripe_service.public_base', return_value='http://localhost:8088'), \
             patch('stripe.checkout.Session.list', return_value=remote):
            call_command('stripe_checkout_diagnose', billing=acc.pk, inspect_remote=True, stdout=output)
            self.assertIn('matched sessions=0', output.getvalue())
            pending.refresh_from_db()
            self.assertEqual(pending.status, 'pending')
            call_command('stripe_checkout_diagnose', billing=acc.pk, retire_rejected=pending.pk,
                         verified_request='req_example', confirm_no_session=True, stdout=StringIO())
        pending.refresh_from_db()
        self.assertEqual(pending.status, 'failed')
        self.assertEqual(acc.balance, Decimal('1500.00'))
        self.assertEqual(acc.payments.count(), 1)

    def test_signed_webhook_with_real_sdk_event_confirms_once(self):
        import hashlib
        import hmac
        import json
        import time
        acc=self.account(method='card')
        inst=acc.installments.get(kind='initial')
        payment=BillingPayment.objects.create(account=acc, installment=inst, amount=inst.balance,
            method='stripe', stripe_session_id='cs_test_sdk_event')
        event={'id':'evt_sdk_signed', 'object':'event', 'type':'checkout.session.completed',
            'livemode':False, 'data':{'object':{'object':'checkout.session', 'id':payment.stripe_session_id,
            'payment_status':'paid', 'currency':'usd', 'amount_total':50000,
            'payment_intent':'pi_test_sdk_event', 'metadata':{'billing_payment_id':str(payment.pk),
            'contract_id':str(acc.contract_id)}}}}
        payload=json.dumps(event)
        secret='whsec_local_regression_only'
        timestamp=int(time.time())
        digest=hmac.new(secret.encode(), f'{timestamp}.{payload}'.encode(), hashlib.sha256).hexdigest()
        signature=f't={timestamp},v1={digest}'
        url=reverse('billing-stripe-webhook')
        with patch('apps.billing.stripe_service.stripe_credentials', return_value=('sk_test_stub', secret)), \
             patch('apps.billing.tasks.notify_payment_confirmation.delay'):
            invalid=self.client.post(url, data=payload, content_type='application/json', HTTP_STRIPE_SIGNATURE='invalid')
            self.assertEqual(invalid.status_code, 400)
            payment.refresh_from_db()
            self.assertEqual(payment.status, 'pending')
            for _ in range(2):
                response=self.client.post(url, data=payload, content_type='application/json', HTTP_STRIPE_SIGNATURE=signature)
                self.assertEqual(response.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'confirmed')
        self.assertEqual(acc.balance, Decimal('1000.00'))
        self.assertEqual(StripeWebhookEvent.objects.filter(event_id='evt_sdk_signed').count(), 1)

    def test_stripe_refund_webhook_restores_balance_once(self):
        acc=self.account(method='card')
        inst=acc.installments.get(kind='initial')
        p=BillingPayment.objects.create(account=acc,installment=inst,method='stripe',
            amount=Decimal('500'),status='confirmed',stripe_payment_intent_id='pi_refund_case')
        body={'id':'re_test_001','payment_intent':'pi_refund_case','amount':20000,'status':'succeeded',
              'metadata':{}}
        payload={'id':'evt_refunded_01','type':'refund.updated','data':{'object':body}}
        self.assertTrue(handle_verified_event(payload))
        self.assertFalse(handle_verified_event(payload))
        self.assertEqual(p.refunds.count(),1)
        self.assertEqual(acc.balance,Decimal('1200.00'))

    def test_initial_reminder_sent_once_to_customer_and_owner(self):
        from apps.billing.tasks import send_initial_payment_request
        acc=self.account()
        with patch('apps.billing.tasks.send_company_email',return_value=1) as send:
            self.assertEqual(send_initial_payment_request(acc.pk),2)
            self.assertEqual(send_initial_payment_request(acc.pk),0)
        self.assertEqual(send.call_count,2)
        self.assertEqual(BillingReminder.objects.filter(status='sent').count(),2)

    def test_final_payment_reminder_follows_completion_due_date(self):
        from apps.billing.tasks import send_due_reminders
        acc=self.account()
        initial=acc.installments.get(kind='initial')
        record_manual_payment(acc.pk,initial.pk,'500','cash')
        final=acc.installments.get(kind='final')
        final.due_date=timezone.localdate()
        final.save(update_fields=['due_date'])
        with patch('apps.billing.tasks.send_company_email',return_value=1):
            self.assertEqual(send_due_reminders(),2)
        self.assertEqual(BillingReminder.objects.filter(installment=final,status='sent').count(),2)

    def test_completed_lender_schedule_does_not_reduce_billing(self):
        acc=self.account()
        plan=FinancingPlan.objects.create(contract=acc.contract,lender_name='Bank',financed_amount=Decimal('1500'),
            term_months=12,start_date=timezone.localdate(),status='active')
        FinancingInstallment.objects.create(plan=plan,amount=Decimal('125'),paid_to_lender=True,
            due_date=timezone.localdate()+timedelta(days=30))
        self.assertEqual(acc.balance,Decimal('1500.00'))

    def test_zelle_duplicate_reference_blocked(self):
        acc=self.account();inst=acc.installments.get(kind='initial')
        record_manual_payment(acc.pk,inst.pk,'100','zelle',reference='ZL-UNIQUE-123')
        with self.assertRaises(ValidationError):
            record_manual_payment(acc.pk,inst.pk,'50','zelle',reference='ZL-UNIQUE-123')
        self.assertEqual(acc.confirmed_amount,Decimal('100.00'))

    def test_checkout_success_redirect_never_credits_balance(self):
        acc=self.account(method='card')
        response=self.client.get(reverse('billing-checkout-result',args=['success']),{'session_id':'cs_fake'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response['Cache-Control'],'no-store')
        self.assertEqual(acc.balance,Decimal('1500.00'))

    def test_unknown_stripe_session_on_shared_account_is_ignored(self):
        self.assertTrue(handle_verified_event({'id':'evt_foreign_1','type':'checkout.session.completed',
            'data':{'object':{'id':'cs_unrelated','payment_status':'paid','metadata':{}}}}))
        self.assertEqual(BillingPayment.objects.count(),0)

    def test_card_initial_email_requires_real_checkout_link(self):
        from apps.billing.tasks import send_initial_payment_request
        acc = self.account(method='card')
        with patch('apps.billing.stripe_service.stable_payment_url', side_effect=ValidationError('No payment portal')), \
             patch('apps.billing.tasks.send_company_email') as send:
            with self.assertRaises(ValidationError):
                send_initial_payment_request(acc.pk, origin='http://localhost:8088')
        send.assert_not_called()
        self.assertFalse(BillingReminder.objects.exists())

    def test_card_html_email_proceed_button_uses_stripe_session_url(self):
        from apps.billing.tasks import send_payment_request
        acc = self.account(method='card')
        installment = acc.installments.get(kind='initial')
        checkout_url = 'https://checkout.stripe.com/c/pay/cs_test_email_01'
        with patch('apps.billing.tasks.send_company_email', return_value=1) as send:
            count = send_payment_request(acc, installment, payment_url=checkout_url,
                phase='initial', recipients=['customer@example.org'])
        self.assertEqual(count, 1)
        self.assertEqual(send.call_count, 1)
        html = send.call_args.kwargs['html_body']
        self.assertIn(f'href="{checkout_url}"', html)
        self.assertIn('Proceed to Payment', html)
        self.assertIn('Initial Payment Request', html)
        self.assertIn('Current contract balance', html)
        self.assertIn('1500.00', html)
        self.assertIn('500.00', html)
        self.assertIn('PAYMENT REQUEST &amp; REMINDER', html)
        self.assertEqual(BillingReminder.objects.filter(status='sent').count(), 1)

    def test_manual_payment_email_uses_html_without_checkout_button(self):
        from apps.billing.tasks import send_initial_payment_request
        acc = self.account(method='check')
        with patch('apps.billing.tasks.send_company_email', return_value=1) as send:
            sent = send_initial_payment_request(acc.pk)
        self.assertEqual(sent, 2)
        for call in send.call_args_list:
            self.assertIn('PAYMENT REQUEST &amp; REMINDER', call.kwargs['html_body'])
            self.assertNotIn('Proceed to Payment', call.kwargs['html_body'])

    def test_due_card_reminder_skips_email_if_checkout_unavailable(self):
        from apps.billing.tasks import send_due_reminders
        acc = self.account(method='card')
        initial = acc.installments.get(kind='initial')
        initial.due_date = timezone.localdate()
        initial.save(update_fields=['due_date'])
        with patch('apps.billing.stripe_service.stable_payment_url', side_effect=ValidationError('URL is not configured')), \
             patch('apps.billing.tasks.send_company_email') as send:
            sent = send_due_reminders()
        self.assertEqual(sent, 0)
        send.assert_not_called()
        self.assertFalse(BillingReminder.objects.exists())

    def test_card_create_and_email_button_sends_actual_checkout_url_html(self):
        acc = self.account(method='card')
        installment = acc.installments.get(kind='initial')
        url = 'https://checkout.stripe.com/c/pay/cs_test_button_01'
        payment = BillingPayment.objects.create(account=acc, installment=installment,
            method='stripe', amount=Decimal('500'), stripe_checkout_url=url,
            stripe_session_id='cs_test_button_01', status='pending')
        self.client.force_login(self.staff)
        from django.core import signing
        stable='https://crm.example.org' + reverse('billing-public-pay',
            args=[signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))])
        with patch('apps.billing.views.stripe_service.checkout', return_value=(payment, True)), \
             patch('apps.billing.views.stripe_service.stable_payment_url',return_value=stable), \
             patch('apps.billing.tasks.send_company_email', return_value=1) as send:
            response = self.client.post(reverse('billing-stripe-checkout', args=[acc.pk, installment.pk]),
                {'send_to_customer': '1'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(send.call_count, 1)
        self.assertIn(f'href="{stable}"', send.call_args.kwargs['html_body'])
        self.assertIn('Proceed to Payment', send.call_args.kwargs['html_body'])
        self.assertEqual(BillingPayment.objects.filter(method='stripe').count(), 1)
        self.assertEqual(acc.balance, Decimal('1500.00'))

    def test_generate_email_reports_missing_customer_address(self):
        acc = self.account(method='card')
        inst = acc.installments.get(kind='initial')
        self.customer.email = ''
        self.customer.save(update_fields=['email'])
        self.client.force_login(self.staff)
        with patch('apps.billing.views.stripe_service.checkout', return_value=(None, False)), \
             patch('apps.billing.tasks.send_payment_request') as send:
            result = self.client.post(reverse('billing-stripe-checkout', args=[acc.pk, inst.pk]),
                {'send_to_customer':'1'}, follow=True)
        send.assert_not_called()
        self.assertContains(result, 'Add a valid customer email')

    def test_generate_email_reports_smtp_failure_and_records_it(self):
        from django.core import signing
        acc = self.account(method='card')
        inst = acc.installments.get(kind='initial')
        payment = BillingPayment.objects.create(account=acc, installment=inst,
            method='stripe', amount=Decimal('500'), status='pending',
            stripe_session_id='cs_test_smtp_failure',
            stripe_checkout_url='https://checkout.stripe.com/c/pay/test_smtp_failure')
        stable = 'https://crm.example.org' + reverse('billing-public-pay', args=[
            signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))])
        self.client.force_login(self.staff)
        with patch('apps.billing.views.stripe_service.checkout', return_value=(payment, False)), \
             patch('apps.billing.views.stripe_service.stable_payment_url', return_value=stable), \
             patch('apps.billing.tasks.send_company_email', return_value=0):
            result = self.client.post(reverse('billing-stripe-checkout', args=[acc.pk, inst.pk]),
                {'send_to_customer':'1'}, follow=True)
        self.assertContains(result, 'payment email was not sent')
        self.assertTrue(BillingReminder.objects.filter(account=acc, status='failed',
            destination=self.customer.email).exists())
        self.assertEqual(acc.balance, Decimal('1500'))

    def test_public_origin_from_authenticated_request_for_local_stripe_test(self):
        import os
        from apps.settings_app.models import PaymentConfiguration
        from apps.billing.stripe_service import public_base
        PaymentConfiguration.objects.create(stripe_mode='test')
        with patch.dict(os.environ, {'PLG_PUBLIC_BASE_URL': ''}):
            self.assertEqual(public_base(origin='http://localhost:8088'), 'http://localhost:8088')
            with self.assertRaises(ValidationError):
                public_base(origin='http://customer.example.org')


    def test_reconcile_paid_session_without_webhook_then_event_is_idempotent(self):
        from apps.billing.stripe_service import reconcile_stripe_session
        acc = self.account(method='card'); inst = acc.installments.get(kind='initial')
        payment = BillingPayment.objects.create(account=acc, installment=inst, method='stripe',
            amount=inst.amount, stripe_session_id='cs_test_reconcile_paid')
        payload = remote_checkout_payload(payment)
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('stripe.checkout.Session.retrieve', return_value=SimpleNamespace(to_dict=lambda: payload)), \
             patch('apps.billing.tasks.notify_payment_confirmation.delay') as notify:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(reconcile_stripe_session(payment.pk), 'paid')
                self.assertEqual(reconcile_stripe_session(payment.pk), 'paid')
                handle_verified_event({'id':'evt_reconcile_after', 'type':'checkout.session.completed', 'data':{'object':payload}})
            notify.assert_called_once_with(payment.pk)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'confirmed')
        self.assertEqual(inst.balance, Decimal('0.00'))
        self.assertEqual(acc.balance, Decimal('1000.00'))

    def test_reconciliation_never_credits_unpaid_or_mismatched_session(self):
        from apps.billing.stripe_service import reconcile_stripe_session
        acc = self.account(method='card'); inst = acc.installments.get(kind='initial')
        payment = BillingPayment.objects.create(account=acc, installment=inst, method='stripe',
            amount=inst.amount, stripe_session_id='cs_test_reconcile_unpaid')
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('stripe.checkout.Session.retrieve') as retrieve:
            retrieve.return_value = remote_checkout_payload(payment, status='open', payment_status='unpaid')
            self.assertEqual(reconcile_stripe_session(payment.pk), 'open')
            retrieve.return_value = remote_checkout_payload(payment, amount_total=1)
            with self.assertRaises(ValidationError):
                reconcile_stripe_session(payment.pk)
            retrieve.return_value = remote_checkout_payload(payment, livemode=True)
            with self.assertRaises(ValidationError):
                reconcile_stripe_session(payment.pk)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'pending')
        self.assertEqual(acc.balance, Decimal('1500.00'))

    def test_reconciles_before_retry_and_never_recharges_paid_installment(self):
        from apps.billing.stripe_service import checkout
        acc = self.account(method='card'); inst = acc.installments.get(kind='initial')
        payment = BillingPayment.objects.create(account=acc, installment=inst, method='stripe',
            amount=inst.amount, stripe_session_id='cs_test_paid_before_retry',
            stripe_checkout_url='https://checkout.stripe.com/c/pay/stale',
            checkout_expires_at=timezone.now()-timedelta(hours=1))
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('stripe.checkout.Session.retrieve', return_value=remote_checkout_payload(payment)), \
             patch('stripe.checkout.Session.create') as create:
            with self.assertRaisesMessage(ValidationError, 'already fully paid'):
                checkout(acc.pk, inst.pk)
            create.assert_not_called()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'confirmed')
        self.assertEqual(acc.balance, Decimal('1000.00'))

    def test_expired_session_can_renew_only_after_remote_verification(self):
        from apps.billing.stripe_service import checkout
        acc = self.account(method='card'); inst = acc.installments.get(kind='initial')
        payment = BillingPayment.objects.create(account=acc, installment=inst, method='stripe',
            amount=inst.amount, stripe_session_id='cs_test_remote_expired',
            stripe_checkout_url='https://checkout.stripe.com/c/pay/expired',
            checkout_expires_at=timezone.now()-timedelta(hours=1))
        new_session = SimpleNamespace(id='cs_test_renewed', url='https://checkout.stripe.com/c/pay/renewed',
            expires_at=int((timezone.now()+timedelta(hours=1)).timestamp()))
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('apps.billing.stripe_service.public_base', return_value='http://localhost:8088'), \
             patch('stripe.checkout.Session.retrieve', return_value=remote_checkout_payload(payment, status='expired', payment_status='unpaid')), \
             patch('stripe.checkout.Session.create', return_value=new_session) as create:
            renewed, created = checkout(acc.pk, inst.pk)
            self.assertTrue(created)
            self.assertNotEqual(renewed.request_key, payment.request_key)
            create.assert_called_once()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'expired')
        self.assertEqual(acc.balance, Decimal('1500.00'))

    def test_retrieval_failure_does_not_issue_replacement_checkout(self):
        from apps.billing.stripe_service import checkout
        acc = self.account(method='card'); inst = acc.installments.get(kind='initial')
        payment = BillingPayment.objects.create(account=acc, installment=inst, method='stripe',
            amount=inst.amount, stripe_session_id='cs_test_unknown_status',
            stripe_checkout_url='https://checkout.stripe.com/c/pay/unknown',
            checkout_expires_at=timezone.now()-timedelta(hours=1))
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('stripe.checkout.Session.retrieve', side_effect=TimeoutError('Unknown status')), \
             patch('stripe.checkout.Session.create') as create:
            with self.assertRaises(TimeoutError):
                checkout(acc.pk, inst.pk)
            create.assert_not_called()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'pending')

    def test_reconciliation_task_recovers_paid_session_and_processor_fee(self):
        from apps.billing.tasks import reconcile_pending_stripe_payments
        acc = self.account(method='card'); inst = acc.installments.get(kind='initial')
        payment = BillingPayment.objects.create(account=acc, installment=inst, method='stripe',
            amount=inst.amount, stripe_session_id='cs_test_task_paid')
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('stripe.checkout.Session.retrieve', return_value=remote_checkout_payload(payment)), \
             patch('apps.billing.stripe_service.reconcile_processing_cost', return_value=True) as fee:
            result = reconcile_pending_stripe_payments(acc.pk)
            self.assertEqual(result['paid'], 1)
            self.assertEqual(result['errors'], 0)
            self.assertEqual(reconcile_pending_stripe_payments(acc.pk)['paid'], 0)
            fee.assert_called_once()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'confirmed')

    def test_reopened_permanent_portal_reconciles_and_shows_next_stage(self):
        from django.core import signing
        acc = self.account(method='card'); inst = acc.installments.get(kind='initial')
        payment = BillingPayment.objects.create(account=acc, installment=inst, method='stripe',
            amount=inst.amount, stripe_session_id='cs_test_portal_paid',
            stripe_checkout_url='https://checkout.stripe.com/c/pay/completed',
            checkout_expires_at=timezone.now()+timedelta(hours=1))
        url = reverse('billing-public-pay', args=[signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))])
        with patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('stripe.checkout.Session.retrieve', return_value=remote_checkout_payload(payment)), \
             patch('stripe.checkout.Session.create') as create:
            response = self.client.get(url)
            self.assertContains(response, 'Final payment')
            self.assertContains(response, '$1000.00')
            create.assert_not_called()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'confirmed')

    def test_email_history_hidden_but_reminder_record_retained(self):
        acc = self.account(method='card'); inst = acc.installments.get(kind='initial')
        reminder = BillingReminder.objects.create(account=acc, installment=inst,
            destination='customer@example.org', event_key='private-audit-history', status='sent')
        self.client.force_login(self.staff)
        response = self.client.get(reverse('billing-detail', args=[acc.pk]))
        self.assertNotContains(response, 'Email history')
        self.assertNotContains(response, 'private-audit-history')
        self.assertContains(response, 'Copy Contract Payment Link')
        self.assertTrue(BillingReminder.objects.filter(pk=reminder.pk).exists())


class Phase4UX42Tests(TestCase):
    """Regression coverage for UX, email resend and stable contract link."""
    setUpTestData = classmethod(Phase4BillingTests.setUpTestData.__func__)
    contract = Phase4BillingTests.contract
    account = Phase4BillingTests.account

    def test_new_contract_numbers_are_annual_and_consecutive(self):
        from apps.contracts.numbering import allocate_contract_number
        from apps.contracts.models import ContractYearSequence
        year=timezone.localdate().year
        one = allocate_contract_number()
        two = allocate_contract_number()
        self.assertEqual(one,f'CTR-{year}-00001')
        self.assertEqual(two,f'CTR-{year}-00002')
        self.assertEqual(ContractYearSequence.objects.get(year=year).last_value,2)

    def test_contract_form_rejects_deposit_above_calculated_total_before_save(self):
        self.client.force_login(self.staff)
        data = {
            'client': str(self.customer.pk), 'property': str(self.property.pk),
            'title': 'Validation Test', 'payment_method': 'check',
            'issued_on': str(timezone.localdate()),
            'expires_on': str(timezone.localdate() + timedelta(days=14)),
            'completion_date': str(timezone.localdate() + timedelta(days=30)),
            'deposit_amount': '125.00', 'discount_percent': '0', 'tax_percent': '0',
            'lines-TOTAL_FORMS': '1', 'lines-INITIAL_FORMS': '0',
            'lines-MIN_NUM_FORMS': '0', 'lines-MAX_NUM_FORMS': '1000',
            'lines-0-kind': 'item', 'lines-0-description': 'Roof labor',
            'lines-0-quantity': '1', 'lines-0-unit': 'each',
            'lines-0-unit_price': '100.00', 'lines-0-sort_order': '0',
        }
        before = Contract.objects.count()
        response = self.client.post(reverse('contract-create'), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Initial deposit cannot exceed the contract total')
        self.assertEqual(Contract.objects.count(), before)

    def test_new_ny_card_contract_50_without_fee_can_start_stripe_checkout(self):
        """Contract editor, Billing and Stripe must agree on the same no-fee total."""
        self.client.force_login(self.staff)
        response = self.client.post(reverse('contract-create'), {
            'client': str(self.customer.pk), 'property': str(self.property.pk),
            'title': 'NY Card No Fee Test', 'payment_method': 'card',
            'issued_on': str(timezone.localdate()),
            'expires_on': str(timezone.localdate()+timedelta(days=14)),
            'completion_date': str(timezone.localdate()+timedelta(days=20)),
            'deposit_amount': '10.00', 'discount_percent': '0', 'tax_percent': '0',
            'lines-TOTAL_FORMS': '1', 'lines-INITIAL_FORMS': '0',
            'lines-MIN_NUM_FORMS': '0', 'lines-MAX_NUM_FORMS': '1000',
            'lines-0-kind': 'item', 'lines-0-description': 'Test roofing job',
            'lines-0-quantity': '1', 'lines-0-unit': 'each',
            'lines-0-unit_price': '50.00', 'lines-0-sort_order': '0',
        })
        self.assertEqual(response.status_code,302)
        contract=Contract.objects.get(title='NY Card No Fee Test')
        self.assertEqual(contract.total,Decimal('50.00'))
        self.assertEqual(contract.deposit_amount,Decimal('10.00'))
        self.assertEqual(contract.payment_method,'card')
        contract.status='signed'
        contract.save(update_fields=['status'])
        ContractVersion.objects.create(contract=contract,number=1,snapshot={},
            pdf='contracts/test-no-fee.pdf',pdf_sha256='b'*64,accepted_at=timezone.now())
        account,_=create_billing(contract.pk,user=self.staff)
        self.assertEqual(account.agreed_total,Decimal('50.00'))
        initial=account.installments.get(kind='initial')
        final=account.installments.get(kind='final')
        self.assertEqual(initial.amount,Decimal('10.00'))
        self.assertEqual(final.amount,Decimal('40.00'))
        from apps.billing.stripe_service import checkout
        expires_at=int((timezone.now()+timedelta(hours=12)).timestamp())
        session=SimpleNamespace(id='cs_test_no_fee',
            url='https://checkout.stripe.com/c/pay/cs_test_no_fee',expires_at=expires_at)
        with patch('apps.billing.stripe_service.stripe_credentials',return_value='sk_test_stub'), \
             patch('apps.billing.stripe_service.public_base',return_value='https://crm.example.org'), \
             patch('stripe.checkout.Session.create',return_value=session) as create:
            payment,created=checkout(account.pk,initial.pk)
        self.assertTrue(created)
        self.assertEqual(payment.amount,Decimal('10.00'))
        self.assertEqual(create.call_args.kwargs['line_items'][0]['price_data']['unit_amount'],1000)
        self.assertEqual(account.balance,Decimal('50.00'))  # Await verified webhook.

    def test_historic_signed_contract_with_card_fee_remains_blocked(self):
        """Never bypass compliance checks for already signed contracts with a fee."""
        contract=self.contract(number='CTR-HISTORIC-CARD-FEE',method='card',
            amount='51.50',deposit='10.00')
        contract.subtotal=Decimal('50.00')
        contract.save(update_fields=['subtotal'])
        account,_=create_billing(contract.pk,user=self.staff)
        initial=account.installments.get(kind='initial')
        from apps.billing.stripe_service import checkout
        with patch('apps.billing.stripe_service.stripe_credentials',return_value='sk_test_stub'):
            with self.assertRaisesRegex(ValidationError,'card fee|surcharge'):
                checkout(account.pk,initial.pk)
        self.assertEqual(BillingPayment.objects.filter(account=account).count(),0)

    def test_explicit_email_link_can_be_resent_without_expiring_checkout(self):
        acc = self.account(method='card')
        inst = acc.installments.get(kind='initial')
        url = 'https://checkout.stripe.com/c/pay/cs_test_resend_v42'
        payment = BillingPayment.objects.create(account=acc, installment=inst,
            method='stripe', amount=Decimal('500.00'), stripe_checkout_url=url,
            stripe_session_id='cs_test_resend_v42',
            checkout_expires_at=timezone.now() + timedelta(hours=15), status='pending')
        from django.core import signing
        stable='https://crm.example.org'+reverse('billing-public-pay',
            args=[signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))])
        self.client.force_login(self.staff)
        with patch('apps.billing.views.stripe_service.checkout', return_value=(payment, False)), \
             patch('apps.billing.views.stripe_service.stable_payment_url',return_value=stable), \
             patch('apps.billing.tasks.send_company_email', return_value=1) as send:
            for _ in range(3):
                response = self.client.post(reverse('billing-stripe-checkout',args=[acc.pk,inst.pk]),
                    {'send_to_customer':'1'})
                self.assertEqual(response.status_code, 302)
        self.assertEqual(send.call_count, 3)
        for email_call in send.call_args_list:
            self.assertIn(f'href="{stable}"',email_call.kwargs['html_body'])
        self.assertEqual(BillingReminder.objects.filter(status='sent').count(), 3)
        self.assertEqual(BillingPayment.objects.filter(method='stripe').count(), 1)
        self.assertEqual(acc.balance, Decimal('1500'))

    def test_remind_button_can_send_twice_and_includes_company(self):
        acc=self.account()
        inst=acc.installments.get(kind='initial')
        self.client.force_login(self.staff)
        with patch('apps.billing.tasks.send_company_email',return_value=1) as send:
            for _ in range(2):
                response=self.client.post(reverse('billing-remind',args=[acc.pk,inst.pk]))
                self.assertEqual(response.status_code, 302)
        self.assertEqual(send.call_count, 4)
        self.assertEqual(BillingReminder.objects.filter(status='sent').count(),4)

    def test_public_contract_link_is_stable_and_cannot_be_forged(self):
        from django.core import signing
        acc=self.account(method='card')
        token=signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))
        url=reverse('billing-public-pay',args=[token])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertContains(self.client.get(url), 'Proceed to Stripe Checkout')
        self.assertEqual(self.client.get(reverse('billing-public-pay',args=['999:forged'])).status_code,404)
        response=self.client.get(reverse('billing-public-pay',args=[token]))
        self.assertNotIn('Jordan Owner',response.content.decode())
        self.assertEqual(acc.balance,Decimal('1500'))

    def test_public_link_starts_checkout_only_on_post(self):
        from django.core import signing
        acc=self.account(method='card')
        inst=acc.installments.get(kind='initial')
        token=signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))
        url=reverse('billing-public-pay',args=[token])
        pending=BillingPayment.objects.create(account=acc,installment=inst,method='stripe',amount=Decimal('500'))
        pending.stripe_checkout_url='https://checkout.stripe.com/c/pay/cs_test_stable_v42'
        pending.save(update_fields=['stripe_checkout_url'])
        with patch('apps.billing.views.stripe_service.checkout',return_value=(pending,False)) as checkout:
            self.client.get(url)
            checkout.assert_not_called()
            response=self.client.post(url)
        self.assertEqual(response.status_code,302)
        self.assertEqual(response['Location'],pending.stripe_checkout_url)
        checkout.assert_called_once()
        self.assertEqual(acc.balance, Decimal('1500'))

    def test_payment_form_filters_by_client_name_or_contract_number(self):
        acc=self.account(number='00000417')
        self.client.force_login(self.staff)
        for q in ('Jordan','00000417'):
            response=self.client.get(reverse('billing-payment',args=[acc.pk]),{'contract_q':q})
            self.assertEqual(response.status_code,200)
            self.assertContains(response,'Select Contract')
            self.assertContains(response,'00000417')
            self.assertContains(response,'Jordan Owner')

    def test_billing_detail_shows_unique_link_and_pending_actions(self):
        acc=self.account(method='card')
        self.client.force_login(self.staff)
        response=self.client.get(reverse('billing-detail',args=[acc.pk]))
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'Copy Contract Payment Link')
        self.assertContains(response,'Generate / Email Stripe Link')
        self.assertContains(response,'Send Reminder')
        self.assertContains(response,'Update Final Due')

    def test_billing_list_filters_and_orders_numeric_numbers_ascending(self):
        a=self.account(number='00000022')
        c=self.contract(number='00000003')
        create_billing(c.pk,user=self.staff)
        self.client.force_login(self.staff)
        response=self.client.get(reverse('billing-list'))
        self.assertEqual(response.status_code,200)
        self.assertLess(response.content.find(b'00000003'),response.content.find(b'00000022'))
        search=self.client.get(reverse('billing-list'),{'q':'Jordan'})
        self.assertContains(search, '00000022')


class Phase4V43Tests(TestCase):
    """Only regression coverage for V4.3: no changes to signed snapshots."""
    setUpTestData = classmethod(Phase4BillingTests.setUpTestData.__func__)
    contract = Phase4BillingTests.contract
    account = Phase4BillingTests.account

    def test_billing_year_number_is_sequential_without_renumbering_contract(self):
        year=timezone.localdate().year
        a=self.account(number='LEGACY-APPROVED-01')
        b=self.account(number='LEGACY-APPROVED-02')
        self.assertEqual(a.number,f'BILL-{year}-00001')
        self.assertEqual(b.number,f'BILL-{year}-00002')
        self.assertEqual(a.contract.number,'LEGACY-APPROVED-01')

    def test_reallocate_installments_preserves_ceiling_and_ledger(self):
        from apps.billing.services import change_installment_amounts
        acc=self.account()
        change_installment_amounts(acc.pk,'650','850',reason='Revised agreed schedule',user=self.staff)
        acc.refresh_from_db()
        self.assertEqual(acc.agreed_total,Decimal('1500'))
        self.assertEqual(acc.installments.get(kind='initial').amount,Decimal('650'))
        self.assertEqual(acc.installments.get(kind='final').amount,Decimal('850'))
        with self.assertRaises(ValidationError):
            change_installment_amounts(acc.pk,'900','900',reason='Cannot bill extra',user=self.staff)
        self.assertEqual(acc.balance,Decimal('1500'))

    def test_reallocate_cannot_reduce_paid_initial_below_received(self):
        from apps.billing.services import change_installment_amounts
        acc=self.account()
        initial=acc.installments.get(kind='initial')
        record_manual_payment(acc.pk,initial.pk,'300','cash')
        with self.assertRaises(ValidationError):
            change_installment_amounts(acc.pk,'250','1000',reason='Below already received',user=self.staff)
        self.assertEqual(initial.balance,Decimal('200'))

    def test_reallocate_expires_old_stripe_link_before_amount_change(self):
        from apps.billing.services import change_installment_amounts
        acc=self.account(method='card')
        initial=acc.installments.get(kind='initial')
        p=BillingPayment.objects.create(account=acc,installment=initial,method='stripe',
            amount=Decimal('500'),stripe_session_id='cs_test_old_43',
            stripe_checkout_url='https://checkout.stripe.com/c/pay/test',
            checkout_expires_at=timezone.now()+timedelta(hours=2))
        with patch('apps.billing.stripe_service.stripe_credentials',return_value='sk_test_dummy'), \
             patch('stripe.checkout.Session.expire') as expire:
            change_installment_amounts(acc.pk,'600','900',reason='Updated deposit split',user=self.staff)
        expire.assert_called_once()
        p.refresh_from_db()
        self.assertEqual(p.status,'expired')

    def test_cancel_contract_without_invoices_and_preserve_record(self):
        c=self.contract(number='CTR-CANCEL-43')
        self.client.force_login(self.staff)
        result=self.client.post(reverse('contract-cancel',args=[c.pk]),{'reason':'Customer changed plans'})
        self.assertEqual(result.status_code,302)
        c.refresh_from_db()
        self.assertEqual(c.status,'void')
        self.assertEqual(c.versions.count(),1)

    def test_cancel_blocked_for_invoices_on_both_sides(self):
        c=self.contract(number='CTR-SOURCE-INVOICE-43')
        inv=Invoice.objects.create(number='INV-43-SRC',client=self.customer,
            property=self.property,amount=Decimal('1500'),source_contract=c)
        self.client.force_login(self.staff)
        self.client.post(reverse('contract-cancel',args=[c.pk]),{'reason':'Customer cancellation'})
        c.refresh_from_db()
        self.assertEqual(c.status,'signed')
        inv.source_contract=None
        inv.save(update_fields=['source_contract'])
        c.source_invoice=inv
        c.save(update_fields=['source_invoice'])
        self.client.post(reverse('contract-cancel',args=[c.pk]),{'reason':'Customer cancellation'})
        c.refresh_from_db()
        self.assertEqual(c.status,'signed')

    def test_cancel_blocked_when_money_already_received(self):
        acc=self.account()
        inst=acc.installments.get(kind='initial')
        record_manual_payment(acc.pk,inst.pk,'20','cash')
        self.client.force_login(self.staff)
        self.client.post(reverse('contract-cancel',args=[acc.contract.pk]),{'reason':'Customer cancellation'})
        acc.contract.refresh_from_db()
        self.assertEqual(acc.contract.status,'signed')

    def test_daily_overdue_alert_and_reminder_are_idempotent(self):
        from apps.billing.tasks import send_due_reminders
        from apps.billing.models import BillingOverdueAlert
        acc=self.account()
        initial=acc.installments.get(kind='initial')
        initial.due_date=timezone.localdate()-timedelta(days=5)
        initial.save(update_fields=['due_date'])
        with patch('apps.billing.tasks.send_company_email',return_value=1) as send:
            self.assertEqual(send_due_reminders(),2)
            self.assertEqual(send_due_reminders(),0)
        self.assertEqual(send.call_count,2)
        self.assertEqual(BillingOverdueAlert.objects.filter(installment=initial,resolved_at__isnull=True).count(),1)
        self.assertEqual(BillingReminder.objects.filter(installment=initial,status='sent').count(),2)

    def test_payment_portal_csrf_cookie_present_and_enforced(self):
        from django.test import Client as DjangoClient
        from django.core import signing
        acc=self.account(method='card')
        inst=acc.installments.get(kind='initial')
        token=signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))
        url=reverse('billing-public-pay',args=[token])
        browser=DjangoClient(enforce_csrf_checks=True)
        landing=browser.get(url)
        self.assertEqual(landing.status_code,200)
        self.assertIn('csrftoken',browser.cookies)
        self.assertEqual(landing['Referrer-Policy'], 'same-origin')
        self.assertContains(landing, '<meta name="referrer" content="same-origin">', html=True)
        csrf=browser.cookies['csrftoken'].value
        paid=BillingPayment.objects.create(account=acc,installment=inst,amount=Decimal('500'),method='stripe')
        paid.stripe_checkout_url='https://checkout.stripe.com/c/pay/cs_test_43'
        paid.save(update_fields=['stripe_checkout_url'])
        with patch('apps.billing.views.stripe_service.checkout',return_value=(paid,False)):
            self.assertEqual(browser.post(url,{}).status_code,403)
            self.assertEqual(browser.post(url,{'csrfmiddlewaretoken':csrf}, HTTP_ORIGIN='null').status_code,403)
            resp=browser.post(url,{'csrfmiddlewaretoken':csrf}, HTTP_ORIGIN='http://testserver')
        self.assertEqual(resp.status_code,302)
        self.assertEqual(resp['Location'],paid.stripe_checkout_url)
        self.assertEqual(acc.balance,Decimal('1500'))

    def test_payment_portal_provider_error_keeps_safe_retry_form(self):
        from django.test import Client as DjangoClient
        from django.core import signing
        acc = self.account(method='card')
        token = signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))
        url = reverse('billing-public-pay', args=[token])
        browser = DjangoClient(enforce_csrf_checks=True)
        browser.get(url)
        csrf = browser.cookies['csrftoken'].value
        with patch('apps.billing.views.stripe_service.checkout', side_effect=ValidationError('Unavailable')):
            response = browser.post(url, {'csrfmiddlewaretoken':csrf}, HTTP_ORIGIN='http://testserver')
        self.assertEqual(response.status_code,503)
        self.assertEqual(response['Referrer-Policy'],'same-origin')
        self.assertContains(response, 'csrfmiddlewaretoken', status_code=503)

    def test_emailed_permanent_link_redirects_to_active_stripe_without_post(self):
        from django.core import signing
        acc=self.account(method='card')
        initial=acc.installments.get(kind='initial')
        token=signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))
        url=reverse('billing-public-pay',args=[token])
        checkout_url='https://checkout.stripe.com/c/pay/v43_valid'
        payment=BillingPayment.objects.create(account=acc,installment=initial,
            method='stripe',status='pending',amount=Decimal('500'),
            stripe_session_id='cs_v43_valid',stripe_checkout_url=checkout_url,
            checkout_expires_at=timezone.now()+timedelta(hours=4))
        with patch('apps.billing.views.stripe_service.checkout') as create, \
             patch('apps.billing.stripe_service.stripe_credentials', return_value='sk_test_stub'), \
             patch('stripe.checkout.Session.retrieve', return_value=remote_checkout_payload(payment, status='open', payment_status='unpaid')):
            response=self.client.get(url)
        self.assertEqual(response.status_code,302)
        self.assertEqual(response['Location'],checkout_url)
        create.assert_not_called()
        self.assertEqual(acc.balance,Decimal('1500'))
        self.assertEqual(BillingPayment.objects.filter(account=acc).count(),1)

    def test_expired_contract_payment_portal_gives_410(self):
        from django.core import signing
        acc=self.account(method='card')
        acc.link_expires_on=timezone.localdate()-timedelta(days=1)
        acc.save(update_fields=['link_expires_on'])
        token=signing.Signer(salt='plg-contract-payment').sign(str(acc.pk))
        self.assertEqual(self.client.get(reverse('billing-public-pay',args=[token])).status_code,410)

    def test_manual_search_supports_full_client_name(self):
        acc=self.account()
        self.client.force_login(self.staff)
        res=self.client.get(reverse('billing-payment',args=[acc.pk]),{'contract_q':'Jordan Owner'})
        self.assertContains(res,acc.contract.number)
        self.assertContains(res,'Select Contract')
