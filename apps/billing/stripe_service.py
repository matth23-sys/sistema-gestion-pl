"""Stripe Checkout and verified/idempotent webhooks. Invoice is NEVER a Billing source."""
import os
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from urllib.parse import urlsplit
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from apps.settings_app.models import PaymentConfiguration
from apps.settings_app.secrets import decrypt_secret
from apps.audit.services import record
from .models import BillingAccount, BillingInstallment, BillingPayment, BillingRefund, StripeWebhookEvent, ZERO
from .services import money, confirm_stripe_payment

# Pin the API for Checkout creation; SDK defaults may change after a rebuild.
CHECKOUT_API_VERSION = "2026-09-30.endive"


def stripe_credentials(*, webhook=False):
    config = PaymentConfiguration.objects.order_by('pk').first()
    if not config or not config.stripe_enabled:
        raise ValidationError('Enable Stripe in Settings before creating or confirming Stripe payments.')
    key = decrypt_secret(config.encrypted_api_key)
    if not key:
        raise ValidationError('Stripe secret API key is missing.')
    prefix = ('sk_test_', 'rk_test_') if config.stripe_mode == 'test' else ('sk_live_', 'rk_live_')
    if not key.startswith(prefix):
        raise ValidationError('Stripe mode does not match the configured secret key.')
    if webhook:
        sign = decrypt_secret(config.encrypted_webhook_secret)
        if not sign or not sign.startswith('whsec_'):
            raise ValidationError('Stripe webhook signing secret is missing.')
        return key, sign
    return key


def public_base(request=None, origin=None):
    # HTTPS environment configuration takes priority. Explicit origin is only
    # passed by our authenticated Billing views (including into Celery).
    url = os.environ.get('PLG_PUBLIC_BASE_URL', '').strip().rstrip('/')
    if not url and origin:
        url = origin.strip().rstrip('/')
    if not url and request is not None:
        url = request.build_absolute_uri('/').rstrip('/')
    parsed = urlsplit(url)
    config = PaymentConfiguration.objects.order_by('pk').first()
    local_test = bool(config and config.stripe_mode == 'test' and parsed.hostname in ('localhost','127.0.0.1'))
    if parsed.scheme != 'https' and not (parsed.scheme == 'http' and local_test):
        raise ValidationError('Set PLG_PUBLIC_BASE_URL to a public HTTPS origin (localhost allowed only for Stripe test).')
    if not parsed.netloc or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        raise ValidationError('PLG_PUBLIC_BASE_URL must be a bare HTTPS origin.')
    return url


def _existing_surcharge_policy(account, *, key=None):
    """Do NOT add any card fee via Checkout; flag noncompliant historic contract fee."""
    c = account.contract
    if c.payment_method != 'card':
        return
    from .services import _surcharge_share
    _base, fee = _surcharge_share(account, account.agreed_total)
    if fee <= ZERO:
        return
    from apps.contracts.pricing import has_test_card_surcharge, test_card_surcharge_enabled, TEST_CARD_NOTICE
    accepted = c.versions.filter(accepted_at__isnull=False).order_by('-number').first()
    snapshot = accepted.snapshot if accepted else {}
    if (has_test_card_surcharge(c) and test_card_surcharge_enabled() and
            key and key.startswith(('sk_test_', 'rk_test_')) and
            snapshot.get('test_card_surcharge') is True and snapshot.get('card_fee_notice') == TEST_CARD_NOTICE and
            snapshot.get('total') == str(account.agreed_total) and snapshot.get('card_fee_amount') == str(fee)):
        return
    cfg = PaymentConfiguration.objects.order_by('pk').first()
    if (c.property.state == 'CT' or not cfg or not cfg.surcharge_enabled or
            not cfg.surcharge_policy.strip() or
            fee * 100 > account.agreed_total * cfg.surcharge_percent):
        raise ValidationError('Existing contractual card fee needs compliance review before Checkout. No additional fee was created.')
    # The card type is unknown before Checkout. A fee cannot be assumed legal for debit/prepaid cards.
    raise ValidationError('Contract contains a card surcharge. Use a legally reviewed credit-only payment flow or amend the contract before Checkout.')


def _queue_payment_confirmation(payment_id):
    from .tasks import notify_payment_confirmation
    def notify():
        import logging
        try:
            notify_payment_confirmation.delay(payment_id)
        except Exception:
            logging.getLogger(__name__).exception('Receipt email queue unavailable; money is already recorded.')
    transaction.on_commit(notify)


def reconcile_stripe_session(payment_id):
    """Retrieve the existing session using server credentials; never create a charge.

    Both this path and verified webhooks use the same locked ledger confirmation.
    A failure to verify must never be treated as proof that a session expired.
    """
    import stripe
    payment = BillingPayment.objects.select_related('account').get(pk=payment_id, method='stripe')
    if payment.status == 'confirmed':
        return 'paid'
    if payment.status not in ('pending', 'expired') or not payment.stripe_session_id:
        raise ValidationError('No verifiable Stripe Checkout session for this attempt.')
    key = stripe_credentials()
    remote = stripe.checkout.Session.retrieve(payment.stripe_session_id, api_key=key,
        stripe_version=CHECKOUT_API_VERSION)
    session = remote if isinstance(remote, dict) else remote.to_dict()
    meta = session.get('metadata') or {}
    if (session.get('id') != payment.stripe_session_id or session.get('mode') != 'payment' or
        session.get('livemode') != key.startswith(('sk_live_', 'rk_live_')) or
        session.get('currency') != 'usd' or session.get('amount_total') != int(payment.amount * 100) or
        str(meta.get('billing_payment_id')) != str(payment.pk) or
        str(meta.get('contract_id')) != str(payment.account.contract_id) or
        str(meta.get('billing_account_id')) != str(payment.account_id) or
        str(meta.get('installment_id')) != str(payment.installment_id)):
        raise ValidationError('Stripe session identity, mode, amount or metadata mismatch.')
    with transaction.atomic():
        BillingAccount.objects.select_for_update().get(pk=payment.account_id)
        payment = BillingPayment.objects.select_for_update().select_related('account').get(pk=payment_id)
        if payment.stripe_session_id != session['id']:
            raise ValidationError('Stripe session changed during reconciliation.')
        if payment.status == 'confirmed':
            return 'paid'
        if session.get('payment_status') == 'paid':
            if session.get('status') != 'complete':
                raise ValidationError('Paid Stripe session is not complete.')
            if confirm_stripe_payment(payment, session):
                _queue_payment_confirmation(payment.pk)
            return 'paid'
        if session.get('payment_status') != 'unpaid':
            raise ValidationError('Unexpected Stripe payment status.')
        if session.get('status') == 'expired':
            if payment.status == 'pending':
                payment.status = 'expired'
                payment.save(update_fields=['status'])
                record('billing.stripe_expiry_verified', target=payment)
            return 'expired'
        if payment.status != 'pending':
            raise ValidationError('Stripe session remains active despite local terminal state.')
        if session.get('status') == 'open':
            return 'open'
        if session.get('status') == 'complete':
            return 'processing'
        raise ValidationError('Unexpected Stripe Checkout session status.')


def reconcile_pending_sessions(account_id, installment_id=None):
    """Verify known sessions before exposing a link or issuing another charge request."""
    qs = BillingPayment.objects.filter(account_id=account_id, method='stripe', status='pending',
        stripe_session_id__isnull=False).exclude(stripe_session_id='')
    if installment_id is not None:
        qs = qs.filter(installment_id=installment_id)
    for pk in list(qs.values_list('pk', flat=True)):
        if reconcile_stripe_session(pk) == 'processing':
            raise ValidationError('Stripe payment is processing. Please wait for confirmation before retrying.')


def checkout(account_id, installment_id, *, request=None, actor=None, origin=None):
    """Create/reuse a Checkout Session for remaining installment balance."""
    import stripe
    key = stripe_credentials()
    preflight_account = BillingAccount.objects.select_related('contract', 'contract__property').get(pk=account_id)
    if preflight_account.contract.status != 'signed':
        raise ValidationError('Checkout is unavailable for a voided or unsigned Contract.')
    _existing_surcharge_policy(preflight_account, key=key)
    reconcile_pending_sessions(account_id, installment_id)
    with transaction.atomic():
        account = BillingAccount.objects.select_for_update().select_related('contract', 'contract__property', 'contract__client').get(pk=account_id)
        installment = BillingInstallment.objects.select_for_update().get(account=account, pk=installment_id)
        if account.contract.status != 'signed':
            raise ValidationError('Checkout is unavailable for a voided or unsigned Contract.')
        if link_deadline(account) < timezone.localdate():
            raise ValidationError('Contract payment link expired. Ask the office to extend payment validity.')
        if account.contract.payment_method != 'card':
            raise ValidationError('Stripe Checkout is available only for Contracts selecting Card / Stripe.')
        _existing_surcharge_policy(account, key=key)
        if installment.balance <= ZERO:
            raise ValidationError('This installment is already fully paid.')
        active = (BillingPayment.objects.select_for_update().filter(
            account=account, installment=installment, method='stripe', status='pending'
        ).order_by('-pk').first())
        if active and active.stripe_checkout_url and active.checkout_expires_at and active.checkout_expires_at > timezone.now():
            if active.amount == installment.balance:
                # An active Checkout can be resent unlimited times; do not create
                # another charge request for the same stage and amount.
                return active, False
            base = public_base(request, origin=origin)
            # A separate manual payment/refund changed the installment balance.
            # Do not leave an old Checkout requesting the obsolete amount.
            try:
                stripe.checkout.Session.expire(active.stripe_session_id, api_key=key)
            except Exception as exc:
                raise ValidationError('Outstanding Stripe session amount changed. Reconcile or expire the prior Checkout before creating a new payment request.') from exc
            active.status = 'expired'
            active.save(update_fields=['status'])
            active = None
        base = public_base(request, origin=origin)
        if active and not active.stripe_checkout_url:
            if active.created_at <= timezone.now() - timedelta(hours=24):
                raise ValidationError('Unresolved Stripe request is older than 24 hours. Reconcile it in Stripe before retrying.')
            # Retry the SAME request key after an ambiguous Stripe network failure.
            # Stripe's idempotency key then returns the SAME Checkout Session.
            if active.amount != installment.balance:
                raise ValidationError('Unresolved Stripe payment attempt. Reconcile it before creating a different amount.')
            payment = active
        else:
            if active:
                raise ValidationError('Prior Stripe session is not verified expired. Retry after reconciliation.')
            payment = BillingPayment.objects.create(
                account=account, installment=installment, amount=installment.balance,
                method='stripe', status='pending', created_by=actor,
            )
    # Stripe external call OUTSIDE the DB transaction; idempotent using immutable request_key.
    try:
        parameters = dict(
            api_key=key, stripe_version=CHECKOUT_API_VERSION,
            idempotency_key=f'plg-billing-{payment.request_key}',
            mode='payment', allowed_payment_method_types=['card'],
            line_items=[{'price_data': {'currency': 'usd', 'unit_amount': int(payment.amount * 100),
                         'product_data': {'name': f'{account.contract.number} — {installment.get_kind_display()}'}}, 'quantity': 1}],
            client_reference_id=account.contract.number,
            metadata={'billing_payment_id': str(payment.pk), 'contract_id': str(account.contract_id),
                      'billing_account_id': str(account.pk), 'installment_id': str(installment.pk)},
            payment_intent_data={'metadata': {'billing_payment_id': str(payment.pk), 'contract_id': str(account.contract_id)}},
            success_url=f'{base}/billing/checkout-result/success/?session_id={{CHECKOUT_SESSION_ID}}',
            cancel_url=f'{base}/billing/checkout-result/cancelled/',
        )
        if account.contract.client.email:
            parameters['customer_email'] = account.contract.client.email
        result = stripe.checkout.Session.create(**parameters)
        if not getattr(result, 'url', None) or not str(result.url).startswith('https://checkout.stripe.com/'):
            raise ValidationError('Stripe did not return a valid hosted Checkout URL. No email was sent.')
    except Exception:
        # Network failure may have happened AFTER Stripe created the session.
        # Keep the pending request_key. Never rotate it on an unknown outcome.
        raise
    with transaction.atomic():
        payment = BillingPayment.objects.select_for_update().get(pk=payment.pk)
        payment.stripe_session_id = result.id
        payment.stripe_checkout_url = result.url
        expires = getattr(result, 'expires_at', None)
        payment.checkout_expires_at = datetime.fromtimestamp(expires, tz=dt_timezone.utc) if expires else timezone.now() + timedelta(hours=23)
        payment.save(update_fields=['stripe_session_id', 'stripe_checkout_url', 'checkout_expires_at'])
        record('billing.stripe_checkout_created', actor=actor, target=payment,
               metadata={'contract_id': account.contract_id, 'stripe_session': result.id})
    return payment, True



def expire_pending_checkout_for_account(account, *, installment_id=None):
    """Expire active attempts before staff changes any contractual payment amounts.

    Must be invoked within an account row lock / database atomic transaction.
    A Stripe API failure aborts the entire schedule update rather than leaving an
    obsolete live Checkout charging a different amount.
    """
    active = BillingPayment.objects.select_for_update().filter(
        account=account,method='stripe',status='pending'
    )
    if installment_id is not None:
        active = active.filter(installment_id=installment_id)
    for payment in active:
        if not payment.stripe_session_id:
            raise ValidationError('Unresolved Stripe payment attempt; reconcile it before updating the payment schedule.')
        if payment.checkout_expires_at and payment.checkout_expires_at <= timezone.now():
            raise ValidationError('Prior Stripe session requires verified reconciliation before changing the payment schedule.')
        import stripe
        key = stripe_credentials()
        try:
            stripe.checkout.Session.expire(payment.stripe_session_id,api_key=key)
        except Exception as exc:
            raise ValidationError(
                'Active Stripe Checkout could not be expired; no payment amounts were changed. Retry after reconciliation.'
            ) from exc
        payment.status = 'expired'
        payment.save(update_fields=['status'])


def link_deadline(account):
    from datetime import timedelta as td
    final=account.installments.filter(kind='final').first()
    default = final.due_date + td(days=90) if final else timezone.localdate()
    return account.link_expires_on or max(default,account.contract.expires_on or default)


def stable_payment_url(account, *, request=None, origin=None):
    """Same signed URL for the entire Contract, regardless of Checkout expiry."""
    from django.core import signing
    from django.urls import reverse
    key = stripe_credentials()  # never promise a usable card link while Stripe is disabled
    if account.contract.status != 'signed' or account.contract.payment_method != 'card':
        raise ValidationError('A signed Card Contract is required for the payment link.')
    if link_deadline(account) < timezone.localdate():
        raise ValidationError('The Contract payment portal link has expired. Review its validity date.')
    _existing_surcharge_policy(account, key=key)
    base = public_base(request, origin)
    token = signing.Signer(salt='plg-contract-payment').sign(str(account.pk))
    return base + reverse('billing-public-pay',args=[token])


def handle_verified_event(event):
    """Call ONLY after stripe.Webhook.construct_event; DB transaction also deduplicates events."""
    event_id = event.get('id')
    etype = event.get('type')
    obj = (event.get('data') or {}).get('object') or {}
    if not event_id or not etype or not isinstance(obj, dict):
        raise ValidationError('Malformed Stripe event.')
    with transaction.atomic():
        saved, created = StripeWebhookEvent.objects.get_or_create(event_id=event_id, defaults={'event_type': etype})
        if not created:
            return False
        if etype in ('checkout.session.completed', 'checkout.session.async_payment_succeeded'):
            if obj.get('payment_status') != 'paid':
                return True  # asynchronous pending method, do not record money
            session_id = obj.get('id')
            pending = BillingPayment.objects.select_related('account', 'account__contract').filter(stripe_session_id=session_id).first()
            if pending is None:
                # Unrelated Stripe Checkout sessions may share the same Stripe account.
                if (obj.get('metadata') or {}).get('billing_payment_id'):
                    raise ValidationError('Our Billing Stripe Session is missing; request retry.')
                return True
            BillingAccount.objects.select_for_update().get(pk=pending.account_id)
            payment = BillingPayment.objects.select_for_update().select_related('account','account__contract').get(pk=pending.pk)
            changed = confirm_stripe_payment(payment, obj)
            if changed:
                _queue_payment_confirmation(payment.pk)
        elif etype in ('checkout.session.expired', 'checkout.session.async_payment_failed'):
            BillingPayment.objects.filter(stripe_session_id=obj.get('id'), status='pending').update(
                status='expired' if etype.endswith('expired') else 'failed')
        elif etype in ('refund.created','refund.updated','charge.refund.updated'):
            _process_stripe_refund(obj)
        elif etype == 'charge.refunded':
            for r in (obj.get('refunds') or {}).get('data') or []:
                _process_stripe_refund(r)
        # Event exists regardless of whether a particular event is relevant.
        return True


def _process_stripe_refund(obj):
    stripe_id = obj.get('id')
    payment_intent = obj.get('payment_intent')
    amount = obj.get('amount')
    if not stripe_id or not payment_intent or not isinstance(amount, int):
        return  # unsupported refund payload; never invent a refund
    pending = BillingRefund.objects.filter(stripe_refund_id=stripe_id).first()
    metadata = obj.get('metadata') or {}
    if pending is None and str(metadata.get('billing_refund_id', '')).isdigit():
        pending = BillingRefund.objects.filter(pk=int(metadata['billing_refund_id']),
            stripe_refund_id__isnull=True).first()
    payment = BillingPayment.objects.filter(stripe_payment_intent_id=payment_intent, method='stripe', status='confirmed').first()
    if payment is None:
        if (obj.get('metadata') or {}).get('billing_payment_id'):
            raise ValidationError('Our Billing refund cannot be matched; request retry.')
        return  # unrelated payment on the same Stripe account
    BillingAccount.objects.select_for_update().get(pk=payment.account_id)
    if pending:
        refund = BillingRefund.objects.select_for_update().get(pk=pending.pk)
        if refund.payment_id != payment.pk or refund.amount != money(Decimal(amount)/100):
            raise ValidationError('Stripe refund amount or ownership mismatch.')
    else:
        refund = BillingRefund.objects.create(payment=payment, stripe_refund_id=stripe_id,
            amount=money(Decimal(amount)/100), reason='Refund received from Stripe', status='pending')
    if refund.stripe_refund_id is None:
        refund.stripe_refund_id = stripe_id
        refund.save(update_fields=['stripe_refund_id'])
    status = obj.get('status')
    if status == 'succeeded' and refund.status != 'succeeded':
        other = sum((r.amount for r in payment.refunds.filter(status='succeeded').exclude(pk=refund.pk)), ZERO)
        if refund.amount + other > payment.amount:
            raise ValidationError('Stripe refunded more than the original payment.')
        refund.status='succeeded'
        refund.processed_at=timezone.now()
        refund.save(update_fields=['status','processed_at'])
        record('billing.stripe_refunded', target=refund, metadata={'stripe_refund': stripe_id})
    elif status in ('failed','canceled') and refund.status == 'pending':
        refund.status='failed'
        refund.save(update_fields=['status'])


def request_stripe_refund(refund):
    """Stripe refunds are not financial credits until an authenticated webhook confirms success."""
    import stripe
    key = stripe_credentials()
    payment = refund.payment
    if payment.method != 'stripe' or not payment.stripe_payment_intent_id or refund.status != 'pending':
        raise ValidationError('Not a pending Stripe refund.')
    result = stripe.Refund.create(api_key=key, idempotency_key=f'plg-refund-{refund.request_key}',
        payment_intent=payment.stripe_payment_intent_id, amount=int(refund.amount * 100),
        metadata={'billing_refund_id': str(refund.pk), 'billing_payment_id': str(payment.pk)})
    refund.stripe_refund_id = result.id
    refund.save(update_fields=['stripe_refund_id'])
    return refund


def reconcile_processing_cost(payment):
    """Best effort: Stripe balance_transaction fees are NOT added to the customer's debt."""
    import stripe
    key = stripe_credentials()
    if payment.method != 'stripe' or payment.status != 'confirmed' or not payment.stripe_payment_intent_id:
        return False
    pi = stripe.PaymentIntent.retrieve(payment.stripe_payment_intent_id, api_key=key, expand=['latest_charge.balance_transaction'])
    charge = getattr(pi, 'latest_charge', None)
    balance_tx = getattr(charge, 'balance_transaction', None) if charge is not None else None
    if not balance_tx:
        return False
    if isinstance(balance_tx, str):
        balance_tx = stripe.BalanceTransaction.retrieve(balance_tx, api_key=key)
    fee = money(Decimal(balance_tx.fee)/100)
    BillingPayment.objects.filter(pk=payment.pk, status='confirmed').update(processor_fee=fee,processor_fee_reconciled=True)
    return True
