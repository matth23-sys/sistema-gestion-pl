"""Atomic contract receivables and allocations. Do not build receivables from Invoices."""
from datetime import timedelta, datetime, time
from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record
from apps.contracts.models import Contract
from .numbering import allocate_billing_number
from .models import (
    BillingAccount, BillingInstallment, BillingPayment, BillingRefund,
    BillingAdjustment, BillingOverdueAlert, ZERO,
)


def money(value):
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def create_billing(contract_id, *, user=None):
    """Only executed Contracts; invariant preserved by row locking + unique FK."""
    with transaction.atomic():
        contract = Contract.objects.select_for_update().select_related('client').get(pk=contract_id)
        accepted = contract.versions.filter(accepted_at__isnull=False).order_by('-number').first()
        if contract.status != 'signed' or accepted is None:
            raise ValidationError('Billing requires a signed Contract with an accepted PDF version.')
        from apps.contracts.pricing import has_test_card_surcharge, test_card_surcharge_enabled
        if has_test_card_surcharge(contract) and not test_card_surcharge_enabled():
            raise ValidationError('Sandbox surcharge contracts are not payable outside Stripe Test.')
        if hasattr(contract, 'billing_account'):
            return contract.billing_account, False
        amount = money(contract.total)
        if amount <= ZERO:
            raise ValidationError('Contract must have a positive agreed total.')
        deposit = money(contract.deposit_amount)
        if deposit <= ZERO or deposit > amount:
            raise ValidationError('Every Billing requires a positive initial deposit no greater than the signed Contract total.')
        final_date = contract.completion_date
        if not final_date:
            raise ValidationError('Set the estimated project completion date to schedule the final payment.')
        initial_date = timezone.localdate(accepted.accepted_at)
        if final_date < initial_date:
            raise ValidationError('Final payment due date cannot precede the initial payment date.')
        link_expiry = max(final_date + timedelta(days=90), contract.expires_on or final_date)
        account = BillingAccount.objects.create(contract=contract, number=allocate_billing_number(),
            agreed_total=amount, link_expires_on=link_expiry, created_by=user)
        BillingInstallment.objects.bulk_create([
            BillingInstallment(account=account, kind='initial', amount=deposit, due_date=initial_date),
            BillingInstallment(account=account, kind='final', amount=amount-deposit, due_date=final_date),
        ])
        record('billing.created', actor=user, target=account, summary=contract.number,
               metadata={'contract_id': contract.pk, 'total': str(amount)})
        return account, True


def _surcharge_share(account, amount):
    """Breakdown of amount ALREADY present in the signed contract; never add a new fee."""
    contract = account.contract
    if contract.payment_method != 'card' or account.agreed_total <= 0:
        return money(amount), ZERO
    raw_base = money(contract.total_override) if contract.total_override is not None else max(
        ZERO, money(contract.subtotal - contract.discount_amount + contract.tax_amount))
    existing_fee = max(ZERO, money(contract.total - raw_base))
    existing_fee = min(account.agreed_total, existing_fee)
    share = min(money(amount), money(money(amount) * existing_fee / account.agreed_total))
    return money(amount-share), share


def record_manual_payment(account_id, installment_id, amount, method, *, user=None, reference='', notes='', received_on=None, proof=None):
    if method not in ('cash', 'check', 'zelle', 'financing'):
        raise ValidationError('Manual payments must be Cash, Check, Zelle, or a documented lender disbursement.')
    amount = money(amount)
    with transaction.atomic():
        account = BillingAccount.objects.select_for_update().select_related('contract').get(pk=account_id)
        inst = BillingInstallment.objects.select_for_update().get(pk=installment_id, account=account)
        if account.contract.status != 'signed':
            raise ValidationError('Payments cannot be applied to a voided or unsigned Contract.')
        if amount <= ZERO or amount > inst.balance:
            raise ValidationError('Payment must be positive and cannot exceed the unpaid installment balance.')
        if method != 'cash' and not reference.strip():
            raise ValidationError('Check, Zelle and financing payments need a traceable reference.')
        if method != 'cash' and BillingPayment.objects.filter(account=account,method=method,
            reference__iexact=reference.strip(),status='confirmed').exists():
            raise ValidationError('This payment method/reference has already been recorded for the Contract.')
        # Do not leave a hosted card checkout collecting the old balance after a manual payment.
        from .stripe_service import expire_pending_checkout_for_account
        expire_pending_checkout_for_account(account, installment_id=inst.pk)
        base, fee = _surcharge_share(account, amount)
        payment = BillingPayment.objects.create(
            account=account, installment=inst, method=method, amount=amount,
            base_amount=base, surcharge_amount=fee,
            status='confirmed', reference=reference.strip(), notes=notes,
            confirmed_at=timezone.make_aware(datetime.combine(received_on,time(12,0))) if received_on else timezone.now(),
            created_by=user, original_proof_name=proof.name[:255] if proof else '',
        )
        if proof:
            payment.proof.save(proof.name, proof, save=True)
        if inst.balance <= ZERO:
            BillingOverdueAlert.objects.filter(installment=inst,resolved_at__isnull=True).update(resolved_at=timezone.now())
        record('billing.payment_confirmed', actor=user, target=payment,
               metadata={'contract': account.contract.number, 'amount': str(amount), 'method': method})
        return payment


def change_final_due(account_id, new_date, *, user=None, reason='', link_expires_on=None):
    if not reason.strip():
        raise ValidationError('A reason for changing the final payment due date is required.')
    with transaction.atomic():
        account = BillingAccount.objects.select_for_update().get(pk=account_id)
        final = BillingInstallment.objects.select_for_update().get(account=account, kind='final')
        initial = BillingInstallment.objects.get(account=account, kind='initial')
        if new_date < initial.due_date:
            raise ValidationError('Final due date cannot precede the initial payment date.')
        previous = final.due_date
        final.due_date = new_date
        final.save(update_fields=['due_date'])
        if link_expires_on is not None and link_expires_on < new_date:
            raise ValidationError('Payment portal expiry cannot precede the final payment due date.')
        if link_expires_on is not None:
            if account.link_expires_on and link_expires_on < account.link_expires_on:
                from .stripe_service import expire_pending_checkout_for_account
                expire_pending_checkout_for_account(account)
            account.link_expires_on = link_expires_on
            account.save(update_fields=['link_expires_on','updated_at'])
        elif account.link_expires_on is None or account.link_expires_on < new_date + timedelta(days=90):
            account.link_expires_on = new_date + timedelta(days=90)
            account.save(update_fields=['link_expires_on', 'updated_at'])
        record('billing.final_due_changed', actor=user, target=account,
               summary=reason, metadata={'from': str(previous), 'to': str(new_date)})
        return final


def adjust_balance(account_id, delta, *, reason, user=None):
    delta = money(delta)
    if not delta or not reason.strip():
        raise ValidationError('Adjustment amount and a reason are required.')
    with transaction.atomic():
        account = BillingAccount.objects.select_for_update().get(pk=account_id)
        final = BillingInstallment.objects.select_for_update().get(account=account, kind='final')
        new_total = money(account.agreed_total + delta)
        if final.amount + delta < final.net_received or new_total < account.net_received:
            raise ValidationError('An adjustment cannot reduce an amount below payments received.')
        if new_total > account.contract.total:
            raise ValidationError('Billing cannot exceed the signed Contract total. A contractual change requires a new approved document.')
        if new_total < account.installments.get(kind='initial').amount:
            raise ValidationError('Billing cannot fall below the scheduled initial payment. Edit the installment amounts first.')
        from .stripe_service import expire_pending_checkout_for_account
        expire_pending_checkout_for_account(account)
        account.agreed_total = new_total
        final.amount += delta
        account.save(update_fields=['agreed_total', 'updated_at'])
        final.save(update_fields=['amount'])
        change = BillingAdjustment.objects.create(account=account, amount_delta=delta, reason=reason, approved_by=user)
        record('billing.adjustment', actor=user, target=change, summary=reason,
               metadata={'amount_delta': str(delta)})
        return change



def change_installment_amounts(account_id, initial_amount, final_amount, *, reason, user=None):
    """Reallocate initial/final obligations within the signed Contract ceiling.

    Existing confirmed payment amounts cannot move to another stage implicitly.
    A still-active Stripe Checkout is explicitly expired with Stripe before its
    old amount can be replaced, so clients cannot pay obsolete requests.
    """
    initial_amount, final_amount = money(initial_amount), money(final_amount)
    if not reason or not reason.strip():
        raise ValidationError('A documented reason is required to edit payment amounts.')
    if initial_amount <= ZERO or final_amount < ZERO:
        raise ValidationError('Initial payment must be positive; final payment cannot be negative.')
    with transaction.atomic():
        account = BillingAccount.objects.select_for_update().select_related('contract').get(pk=account_id)
        if account.contract.status != 'signed':
            raise ValidationError('Payment schedules can only be changed on signed Contracts.')
        installments = {
            inst.kind: inst for inst in
            BillingInstallment.objects.select_for_update().filter(account=account)
        }
        initial, final = installments['initial'], installments['final']
        new_total = money(initial_amount + final_amount)
        if new_total > money(account.contract.total):
            raise ValidationError('Initial and final amounts cannot exceed the signed Contract total.')
        if initial_amount < initial.net_received or final_amount < final.net_received:
            raise ValidationError('A payment stage cannot be reduced below its net confirmed payments.')
        if new_total < account.net_received:
            raise ValidationError('Billing cannot be reduced below the amount already received.')
        if initial_amount == initial.amount and final_amount == final.amount:
            return account
        # Fail closed on any unresolved charge and expire all old Checkout URLs
        # before changing amounts (even if the customer is viewing the old link).
        from .stripe_service import expire_pending_checkout_for_account
        expire_pending_checkout_for_account(account)
        previous = {'initial':str(initial.amount),'final':str(final.amount),'total':str(account.agreed_total)}
        initial.amount,final.amount = initial_amount,final_amount
        account.agreed_total = new_total
        initial.save(update_fields=['amount'])
        final.save(update_fields=['amount'])
        account.save(update_fields=['agreed_total','updated_at'])
        for inst in (initial,final):
            if inst.balance <= ZERO:
                BillingOverdueAlert.objects.filter(installment=inst,resolved_at__isnull=True).update(resolved_at=timezone.now())
        adjustment=BillingAdjustment.objects.create(
            account=account,amount_delta=money(new_total-Decimal(previous['total'])),
            reason=reason.strip(),approved_by=user,
        )
        record('billing.installments_rebalanced',actor=user,target=adjustment,
            summary=reason.strip(),metadata={**previous,'new_initial':str(initial_amount),
              'new_final':str(final_amount),'new_total':str(new_total)})
        return account


def create_refund(payment_id, amount, *, user=None, reason=''):
    """Manual refunds are posted immediately; Stripe refunds remain pending until webhook."""
    amount = money(amount)
    with transaction.atomic():
        payment = BillingPayment.objects.select_related('account').get(pk=payment_id)
        account = BillingAccount.objects.select_for_update().get(pk=payment.account_id)
        payment = BillingPayment.objects.select_for_update().get(pk=payment_id)
        if payment.status != 'confirmed' or amount <= ZERO:
            raise ValidationError('Only positive refunds of confirmed payments are allowed.')
        committed = sum((r.amount for r in payment.refunds.filter(status__in=('succeeded','pending'))), ZERO)
        if amount > payment.amount - committed:
            raise ValidationError('Refund exceeds the refundable amount.')
        if not reason.strip():
            raise ValidationError('A reason is required for every refund.')
        refund = BillingRefund.objects.create(payment=payment, amount=amount, reason=reason, created_by=user,
            status='pending' if payment.method == 'stripe' else 'succeeded',
            processed_at=None if payment.method == 'stripe' else timezone.now())
        record('billing.refund_requested' if payment.method == 'stripe' else 'billing.refunded',
               actor=user, target=refund, summary=reason, metadata={'amount': str(amount)})
        return refund


def confirm_stripe_payment(payment, session):
    """Must run inside a transaction holding account and payment row locks."""
    if payment.method != 'stripe' or payment.stripe_session_id != session.get('id'):
        raise ValidationError('Stripe Checkout Session does not match the pending payment.')
    if session.get('payment_status') != 'paid':
        return False
    if session.get('currency', '').lower() != 'usd' or session.get('amount_total') != int(payment.amount * 100):
        raise ValidationError('Stripe amount or currency does not match the internal payment request.')
    if str(session.get('metadata', {}).get('billing_payment_id')) != str(payment.pk) or str(session.get('metadata', {}).get('contract_id')) != str(payment.account.contract_id):
        raise ValidationError('Stripe metadata does not match Billing and Contract.')
    pi = session.get('payment_intent')
    if not isinstance(pi, str) or not pi:
        raise ValidationError('Successful Stripe session must include a PaymentIntent.')
    if payment.status == 'confirmed':
        if payment.stripe_payment_intent_id != pi:
            raise ValidationError('Conflicting Stripe payment intent.')
        return False
    if payment.status != 'pending':
        # A real settled payment must not be silently ignored, even after expiry.
        if payment.status != 'expired':
            raise ValidationError('Stripe payment is not an eligible request.')
    base, surcharge = _surcharge_share(payment.account, payment.amount)
    payment.status = 'confirmed'
    payment.base_amount = base
    payment.surcharge_amount = surcharge
    payment.stripe_payment_intent_id = pi
    payment.confirmed_at = timezone.now()
    payment.save(update_fields=['status', 'base_amount', 'surcharge_amount', 'stripe_payment_intent_id', 'confirmed_at'])
    if payment.installment.balance <= ZERO:
        BillingOverdueAlert.objects.filter(installment=payment.installment,resolved_at__isnull=True).update(resolved_at=timezone.now())
    record('billing.stripe_confirmed', target=payment, metadata={'stripe_session': session['id']})
    return True
