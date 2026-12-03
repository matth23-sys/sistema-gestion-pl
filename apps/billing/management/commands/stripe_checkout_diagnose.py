"""Restricted local sandbox diagnostic. No payment is confirmed by this command."""
import re
import uuid
from datetime import timedelta
from importlib.metadata import version
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.audit.services import record
from apps.billing import stripe_service
from apps.billing.models import BillingAccount, BillingPayment
from apps.billing.views import _checkout_diagnostic


class Command(BaseCommand):
    help = 'Inspect, probe, or retry Stripe Checkout in local Test mode only.'

    def add_arguments(self, parser):
        parser.add_argument('--billing', type=int, required=True, help='Billing database ID (from URL).')
        parser.add_argument('--stage', choices=('initial', 'final'), default='initial')
        parser.add_argument('--origin', default='http://localhost:8088')
        action = parser.add_mutually_exclusive_group()
        action.add_argument('--probe', action='store_true', help='Create and expire an isolated $1 sandbox session; no ledger entry.')
        action.add_argument('--retry', action='store_true', help='Retry the real Billing Checkout using normal safeguards.')
        action.add_argument('--inspect-remote', action='store_true', help='Find provider sessions for unresolved attempts (read-only).')
        action.add_argument('--retire-rejected', type=int, metavar='PAYMENT_ID', help='Retire a verified rejected sandbox attempt; requires Workbench review.')
        parser.add_argument('--verified-request', help='Stripe request ID of the manually verified rejection.')
        parser.add_argument('--confirm-no-session', action='store_true', help='Confirm all requests for this key were rejected and none is in flight.')

    def handle(self, *args, **opts):
        import stripe
        try:
            key = stripe_service.stripe_credentials()
            if not settings.DEBUG or not key.startswith(('sk_test_', 'rk_test_')):
                raise CommandError('Sandbox only: DEBUG and Stripe Test credentials are required.')
            base = stripe_service.public_base(origin=opts['origin'])
            origin = urlsplit(base)
            if origin.hostname not in ('localhost', '127.0.0.1'):
                raise CommandError('This diagnostic is limited to a local origin.')
            account = BillingAccount.objects.select_related('contract').get(pk=opts['billing'])
            inst = account.installments.get(kind=opts['stage'])
            self.stdout.write(f'SDK={version("stripe")} | Checkout API={stripe_service.CHECKOUT_API_VERSION} | Test=True | Origin={base}')
            self.stdout.write(f'Billing={account.pk} | Contract={account.contract.number} | Stage={inst.kind} | Balance={inst.balance} USD')
            pending = list(account.payments.filter(installment=inst, method='stripe', status='pending').order_by('pk'))
            for p in pending:
                self.stdout.write(f'Pending payment={p.pk} | created={p.created_at.isoformat()} | amount={p.amount} | session={bool(p.stripe_session_id)} | url={bool(p.stripe_checkout_url)}')
            if opts['probe']:
                self.probe(stripe, key, base)
            elif opts['retry']:
                payment, created = stripe_service.checkout(account.pk, inst.pk, origin=base)
                self.stdout.write(self.style.SUCCESS(f'CHECKOUT OK | Payment={payment.pk} | new={created} | session={payment.stripe_session_id}'))
                self.stdout.write('Open Billing in the browser to use the link. No email sent by this diagnostic.')
            elif opts['inspect_remote']:
                for p in pending:
                    if not p.stripe_session_id:
                        matches = self.remote_matches(stripe, key, p)
                        self.stdout.write(f'Payment={p.pk} | matched sessions={len(matches)}')
                        for session in matches:
                            self.stdout.write(f'  {session.id} | status={session.status} | payment_status={session.payment_status}')
                        self.stdout.write(f'Workbench search key: plg-billing-{p.request_key}')
                self.stdout.write('Inspection only. No records changed. Zero matches is not proof of rejection.')
            elif opts['retire_rejected'] is not None:
                self.retire(stripe, key, account, inst, opts)
        except CommandError:
            raise
        except Exception as exc:
            # Do not print raw request bodies, API keys, customer addresses or payment URLs.
            raise CommandError(_checkout_diagnostic(exc)) from None

    def probe(self, stripe, key, base):
        session = stripe.checkout.Session.create(
            api_key=key, stripe_version=stripe_service.CHECKOUT_API_VERSION,
            idempotency_key=f'plg-probe-{uuid.uuid4()}', mode='payment',
            allowed_payment_method_types=['card'],
            line_items=[{'price_data': {'currency': 'usd', 'unit_amount': 100,
                        'product_data': {'name': 'Pro Legacy sandbox connectivity probe'}}, 'quantity': 1}],
            success_url=f'{base}/billing/checkout-result/success/?session_id={{CHECKOUT_SESSION_ID}}',
            cancel_url=f'{base}/billing/checkout-result/cancelled/',
        )
        # No customer is sent to this URL. Expire even if validation below fails.
        try:
            stripe.checkout.Session.expire(session.id, api_key=key, stripe_version=stripe_service.CHECKOUT_API_VERSION)
        except Exception:
            self.stderr.write(f'Probe session {session.id} was created but could not be expired. Expire it in Stripe Test Dashboard.')
            raise
        parsed = urlsplit(getattr(session, 'url', '') or '')
        if session.livemode or parsed.scheme != 'https' or parsed.hostname != 'checkout.stripe.com':
            raise CommandError('Unexpected sandbox Checkout response; probe session expired.')
        self.stdout.write(self.style.SUCCESS(f'PROBE OK | session={session.id} | expired | no Billing record or charge'))

    @staticmethod
    def remote_matches(stripe, key, payment):
        # Metadata isn't a filter on Checkout list. Paginate the entire relevant time window.
        result = stripe.checkout.Session.list(api_key=key, stripe_version=stripe_service.CHECKOUT_API_VERSION,
            created={'gte': int((payment.created_at - timedelta(minutes=5)).timestamp())}, limit=100)
        matches = []
        for session in result.auto_paging_iter():
            metadata = getattr(session, 'metadata', None)
            if metadata is None:
                metadata = {}
            elif not isinstance(metadata, dict):
                # Stripe SDK >=15 resources (including metadata) are not dicts.
                # Do not silently treat a conversion failure as zero matches.
                metadata = metadata.to_dict()
            if not isinstance(metadata, dict):
                raise CommandError('Unexpected Stripe session metadata; remote inspection incomplete. Do not retire.')
            if str(metadata.get('billing_payment_id')) == str(payment.pk):
                matches.append(session)
        return matches

    def retire(self, stripe, key, account, inst, opts):
        request_id = opts.get('verified_request') or ''
        if not opts['confirm_no_session'] or not re.fullmatch(r'req_[A-Za-z0-9]+', request_id):
            raise CommandError('Review all requests for the key in Stripe Workbench first. Supply --verified-request req_... and --confirm-no-session only after confirming rejection and no in-flight request.')
        # Operator must pause other checkout requests/workers during this repair.
        with transaction.atomic():
            BillingAccount.objects.select_for_update().get(pk=account.pk)
            payment = BillingPayment.objects.select_for_update().get(pk=opts['retire_rejected'], account=account,
                installment=inst, method='stripe', status='pending')
            if payment.stripe_session_id or payment.stripe_checkout_url or payment.stripe_payment_intent_id or payment.confirmed_at:
                raise CommandError('This attempt has provider identifiers or confirmation; do not retire it.')
            if self.remote_matches(stripe, key, payment):
                raise CommandError('Stripe has a matching session. Reconcile it instead of retiring this attempt.')
            payment.status = 'failed'
            payment.save(update_fields=['status'])
            record('billing.stripe_rejected_attempt_retired', target=payment,
                   metadata={'verified_request_id': request_id, 'test_mode': True},
                   summary='Operator verified rejected sandbox request; no matching session found.')
        self.stdout.write(self.style.SUCCESS(f'Rejected attempt {payment.pk} retained as Failed. Retry separately to create a new key.'))
