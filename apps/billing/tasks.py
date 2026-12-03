"""Celery reminders and email notifications; safe to retry without duplicate reminders."""
import logging
from datetime import timedelta
from celery import shared_task
from django.db import transaction
from django.utils import timezone
from django.template.loader import render_to_string
from apps.settings_app.models import CompanyProfile
from apps.settings_app.email_service import send_company_email
from .models import BillingAccount, BillingInstallment, BillingPayment, BillingReminder, BillingOverdueAlert, FinancingInstallment, FinancingReminder

logger = logging.getLogger(__name__)


def _recipients(contract):
    candidates = [contract.client.email]
    company = CompanyProfile.objects.order_by('pk').first()
    if company:
        candidates.append(company.email)
    if contract.created_by:
        candidates.append(contract.created_by.email)
    return list(dict.fromkeys(e.strip().lower() for e in candidates if e and e.strip()))


def _send_once(model, scope, event_key, recipient, subject, message, *, html_message=None, logo_cid=None, attachments=()):
    """DB reservation prevents duplicated sends by concurrent Celery Beat workers."""
    with transaction.atomic():
        lookup = {**scope, 'destination': recipient, 'event_key': event_key}
        row, _ = model.objects.get_or_create(**lookup)
        row = model.objects.select_for_update().get(pk=row.pk)
        if row.status == 'sent' or (row.status == 'sending' and row.reserved_at and
            row.reserved_at >= timezone.now()-timedelta(minutes=10)):
            return False
        row.status='sending'
        row.error=''
        row.reserved_at=timezone.now()
        row.save(update_fields=['status', 'error', 'reserved_at'])
    try:
        kwargs = {'html_body': html_message, 'inline_logo_cid': logo_cid} if html_message is not None else {}
        if attachments:
            kwargs['attachments'] = attachments
        count = send_company_email(subject, message, [recipient], **kwargs)
        if count != 1:
            raise RuntimeError('SMTP did not confirm email delivery.')
    except Exception as exc:
        model.objects.filter(pk=row.pk).update(status='failed', error=str(exc)[:300])
        logger.warning('Billing reminder delivery failed: %s', type(exc).__name__)
        return False
    model.objects.filter(pk=row.pk).update(status='sent', sent_at=timezone.now())
    return True


def _stripe_link(installment, *, origin=None):
    """Return the stable, signed Contract payment portal; it renews Stripe Checkout."""
    if installment.account.contract.payment_method != 'card' or installment.balance <= 0:
        return ''
    from .stripe_service import stable_payment_url
    return stable_payment_url(installment.account, origin=origin)


def _valid_payment_url(url, account):
    from urllib.parse import urlsplit
    from django.core import signing
    parsed = urlsplit(url or '')
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return False
    if parsed.scheme == 'https' and parsed.hostname == 'checkout.stripe.com':
        return True  # backwards-compatible direct hosted Checkout URL
    if parsed.scheme not in ('http','https') or not parsed.netloc:
        return False
    if parsed.scheme == 'http':
        from apps.settings_app.models import PaymentConfiguration
        conf = PaymentConfiguration.objects.order_by('pk').first()
        if not (conf and conf.stripe_mode == 'test' and parsed.hostname in ('localhost','127.0.0.1')):
            return False
    if not parsed.path.startswith('/billing/pay/') or not parsed.path.endswith('/'):
        return False
    token = parsed.path.removeprefix('/billing/pay/').removesuffix('/')
    try:
        return signing.Signer(salt='plg-contract-payment').unsign(token) == str(account.pk)
    except signing.BadSignature:
        return False


def _payment_notice(account, installment, *, payment_url='', phase='due'):
    """Prepare exact financial snapshot for the user's HTML template."""
    from django.core.exceptions import ValidationError
    contract = account.contract
    if contract.payment_method == 'card' and not _valid_payment_url(payment_url,account):
        raise ValidationError('Stripe Checkout link unavailable; no payment request email was sent.')
    company = CompanyProfile.objects.order_by('pk').first()
    logo_cid = 'plg-billing-logo@prolegacycorp.local' if company and company.logo else ''
    if installment.kind == 'initial':
        label = 'Initial Payment Request'
    elif phase == 'initial':
        label = 'Final Payment Request'
    else:
        label = 'Final Payment Reminder'
    payment_data = {
        'label': label, 'stage': installment.get_kind_display(),
        'amount': installment.balance, 'due_date': installment.due_date,
    }
    # Contract.balance is NOT a model column: use the actual BillingAccount balance.
    contract_data = {
        'number': contract.number, 'client': contract.client,
        'total': account.agreed_total, 'balance': account.balance,
    }
    data = {'contract': contract_data, 'billing_number':account.number,
            'payment': payment_data, 'company': company,
            'logo_cid': logo_cid, 'payment_url': payment_url}
    text = render_to_string('billing/emails/payment_reminder.txt', data)
    html = render_to_string('billing/emails/payment_reminder.html', data)
    return text, html, logo_cid


def send_payment_request(account, installment, *, payment_url='', phase='due',
                         recipients=None, event_key=None, subject=None):
    """Send the SAME real Stripe link shown in Billing, or no email for Card contracts."""
    text, html, logo_cid = _payment_notice(account, installment, payment_url=payment_url, phase=phase)
    recipients = _recipients(account.contract) if recipients is None else recipients
    event_key = event_key or f'payment-request-{installment.pk}-{installment.due_date}'
    subject = subject or f'Payment request — {account.contract.number}'
    sent = 0
    for recipient in recipients:
        sent += _send_once(BillingReminder, {'account': account, 'installment': installment},
            event_key, recipient, subject, text, html_message=html, logo_cid=logo_cid)
    return sent


@shared_task
def send_initial_payment_request(account_id, origin=None):
    account = BillingAccount.objects.select_related('contract','contract__client','contract__created_by').get(pk=account_id)
    inst = account.installments.get(kind='initial')
    if inst.balance <= 0 or account.contract.status != 'signed':
        return 0
    link = _stripe_link(inst, origin=origin)
    return send_payment_request(account, inst, payment_url=link, phase='initial',
        event_key=f'initial-created-{inst.pk}-{inst.due_date}',
        subject=f'Initial payment request — {account.contract.number}')


@shared_task
def notify_payment_confirmation(payment_id):
    payment = BillingPayment.objects.select_related('account__contract__client','account__contract__created_by','installment').get(pk=payment_id)
    if payment.status != 'confirmed':
        return 0
    contract=payment.account.contract
    from .receipts import receipt_pdf
    company = CompanyProfile.objects.order_by('pk').first()
    logo_cid = 'plg-receipt-logo@prolegacycorp.local' if company and company.logo else ''
    context = {'payment':payment,'contract':contract,'account':payment.account,'company':company,'logo_cid':logo_cid}
    message = render_to_string('billing/emails/payment_received.txt', context)
    html = render_to_string('billing/emails/payment_received.html', context)
    attachments = [(f'PLG-RECEIPT-{payment.pk}.pdf', receipt_pdf(payment), 'application/pdf')]
    sent=0
    for destination in _recipients(contract):
        sent+=_send_once(BillingReminder, {'account':payment.account,'installment':payment.installment},
            f'payment-confirmed-{payment.pk}', destination, f'Payment received — {contract.number}', message,
            html_message=html, logo_cid=logo_cid, attachments=attachments)
    return sent


@shared_task
def send_due_reminders():
    """Daily due reminders; Card never receives a provisional URL-less notice."""
    today=timezone.localdate()
    sent=0
    for inst in BillingInstallment.objects.select_related('account__contract__client','account__contract__created_by').all().iterator():
        days = (inst.due_date-today).days
        if inst.balance <= 0 or inst.account.contract.status != 'signed':
            if hasattr(inst, 'overdue_alert'):
                BillingOverdueAlert.objects.filter(installment=inst,resolved_at__isnull=True).update(resolved_at=timezone.now())
            continue
        if days < 0:
            alert,_=BillingOverdueAlert.objects.get_or_create(installment=inst)
            if alert.resolved_at:
                alert.resolved_at=None
            alert.save(update_fields=['last_seen_at','resolved_at'])
        if days not in (3,0) and days >= 0:
            continue  # Every calendar day after due date; before due only days 3 and 0.
        contract=inst.account.contract
        subject=(f'OVERDUE PAYMENT — {contract.number} — {abs(days)} day(s) late'
                 if days < 0 else f'Payment reminder — {contract.number}')
        try:
            link = _stripe_link(inst)
            delivered = send_payment_request(inst.account,inst,payment_url=link,phase='due',
                event_key=f'{inst.pk}-{inst.due_date}-{today}',subject=subject)
            sent += delivered
        except Exception as exc:
            # Keep internal alert visible even without a real Stripe URL; never send
            # the customer a misleading link or a request without a payable URL.
            logger.warning('Payment reminder skipped; no valid checkout link: %s', type(exc).__name__)
            delivered = 0
        regular_delivery_already_sent = BillingReminder.objects.filter(
            account=inst.account, installment=inst,
            event_key=f'{inst.pk}-{inst.due_date}-{today}', status='sent').exists()
        if days < 0 and delivered == 0 and not regular_delivery_already_sent:
            company=CompanyProfile.objects.order_by('pk').first()
            contacts=[company.email if company else '',contract.created_by.email if contract.created_by else '']
            alert_message=(f'Overdue Contract payment needs staff attention: {contract.number}\n'
                f'Billing: {inst.account.number}\nStage: {inst.get_kind_display()}\n'
                f'Outstanding balance: ${inst.balance}\nDue date: {inst.due_date}\n'
                'Customer-facing payment request was not delivered. Verify the payment URL and contact the customer.')
            for recipient in dict.fromkeys(x.strip().lower() for x in contacts if x and x.strip()):
                sent += _send_once(BillingReminder, {'account':inst.account,'installment':inst},
                    f'overdue-admin-{inst.pk}-{today}', recipient,
                    f'ACTION REQUIRED: overdue payment — {contract.number}', alert_message)
    return sent


@shared_task
def send_financing_reminders():
    """Information only; lender controls legal credit servicing and collections."""
    today=timezone.localdate()
    sent=0
    for inst in FinancingInstallment.objects.select_related('plan__contract__client','plan__contract__created_by').filter(
        paid_to_lender=False,plan__status='active').iterator():
        remaining=(inst.due_date-today).days
        if remaining not in (inst.plan.reminder_days_before,0):
            continue
        contract=inst.plan.contract
        text=(f'External financing reminder — {contract.number}\n'
              f'Lender: {inst.plan.lender_name}\nAmount scheduled by lender: ${inst.amount}\n'
              f'Due date: {inst.due_date}\nPlease contact your financing company directly. '
              'This message is not a payment demand by Pro Legacy Corp.')
        for recipient in _recipients(contract):
            sent+=_send_once(FinancingReminder,{'installment':inst},
                f'{inst.pk}-{inst.due_date}-{today}',recipient,
                f'External financing schedule — {contract.number}',text)
    return sent


@shared_task
def reconcile_stripe_costs():
    from .stripe_service import reconcile_processing_cost
    n=0
    for payment in BillingPayment.objects.filter(method='stripe',status='confirmed',processor_fee_reconciled=False).order_by('-pk')[:30]:
        try:
            n+=bool(reconcile_processing_cost(payment))
        except Exception as exc:
            logger.warning('Stripe cost reconciliation pending: %s', type(exc).__name__)
    return n


@shared_task
def reconcile_pending_stripe_payments(account_id=None):
    """Recover missed webhooks using existing session IDs; no new payment requests."""
    from .stripe_service import reconcile_stripe_session, reconcile_processing_cost
    qs = BillingPayment.objects.filter(method='stripe', status='pending',
        stripe_session_id__isnull=False).exclude(stripe_session_id='')
    if account_id is not None:
        qs = qs.filter(account_id=account_id)
    results = {'paid': 0, 'open': 0, 'expired': 0, 'processing': 0, 'errors': 0}
    for pk in list(qs.order_by('pk').values_list('pk', flat=True)):
        try:
            status = reconcile_stripe_session(pk)
            results[status] += 1
        except Exception as exc:
            results['errors'] += 1
            logger.warning('Stripe payment %s reconciliation failed: %s', pk, type(exc).__name__)
            continue
        if status == 'paid':
            try:
                reconcile_processing_cost(BillingPayment.objects.get(pk=pk))
            except Exception as exc:
                logger.warning('Stripe payment %s confirmed; fee pending: %s', pk, type(exc).__name__)
    return results
