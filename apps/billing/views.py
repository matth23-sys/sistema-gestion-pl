"""Billing administration UI. CSRF is required for all staff mutations."""
import logging
import re
import uuid
from django.core import signing
from decimal import Decimal
from io import BytesIO
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Value
from django.db.models.functions import Concat
from django.http import FileResponse, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_http_methods
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.template.loader import render_to_string
from django.core.paginator import Paginator
from apps.accounts.access import requires_permission, allowed
from apps.audit.services import record
from apps.contracts.models import Contract
from .models import BillingAccount, BillingInstallment, BillingPayment, BillingRefund, BillingOverdueAlert, FinancingPlan, FinancingInstallment
from .services import create_billing, record_manual_payment, create_refund, adjust_balance, change_final_due, change_installment_amounts
from .forms import CreateBillingForm, ManualPaymentForm, RefundForm, AdjustForm, FinalDueForm, FinancingPlanForm, FinancingInstallmentForm, InstallmentAmountsForm
from . import stripe_service

logger=logging.getLogger(__name__)


def _checkout_diagnostic(exc):
    if isinstance(exc, ValidationError):
        return '; '.join(exc.messages)
    # Stripe API errors expose safe structured identifiers; never log keys,
    # raw provider bodies, payment links, or customer details.
    parts = [type(exc).__name__]
    for name in ('code', 'param', 'request_id', 'http_status'):
        value = str(getattr(exc, name, '') or '')
        if re.fullmatch(r'[A-Za-z0-9_.\[\]-]{1,120}', value):
            parts.append(f'{name}={value}')
    return ' '.join(parts)


def _error_message(exc):
    if isinstance(exc, ValidationError):
        return '; '.join(exc.messages)
    return 'Provider operation failed. Review settings and restricted application logs.'


@requires_permission('billing.view')
def billing_list(request):
    entries=BillingAccount.objects.select_related('contract','contract__client','contract__property').order_by('contract__number','pk')
    q=request.GET.get('q','').strip()
    if q:
        entries=entries.annotate(client_full_name=Concat('contract__client__first_name',Value(' '),'contract__client__last_name')).filter(
            Q(number__icontains=q)|Q(contract__number__icontains=q)|Q(client_full_name__icontains=q)|
            Q(contract__client__first_name__icontains=q)|Q(contract__client__last_name__icontains=q)|
            Q(contract__client__company_name__icontains=q))
    return render(request,'billing/list.html',{'page':Paginator(entries,25).get_page(request.GET.get('page')),
        'q':q,'can_create':allowed(request.user,'billing.register_payment'),
        'overdue_alert_count':BillingOverdueAlert.objects.filter(resolved_at__isnull=True).count()})


@requires_permission('billing.view')
@requires_permission('billing.register_payment')
def billing_create(request):
    contract_id=request.GET.get('contract','')
    form=CreateBillingForm(request.POST or None, initial={'contract':contract_id} if contract_id.isdigit() else None)
    if request.method=='POST' and form.is_valid():
        try:
            account,created=create_billing(form.cleaned_data['contract'].pk, user=request.user)
        except ValidationError as exc:
            form.add_error(None, _error_message(exc))
        else:
            if created:
                from .tasks import send_initial_payment_request
                # For Card contracts create Checkout using the actual staff request
                # before queuing any email. Never send a provisional payment request.
                ready = True
                if account.contract.payment_method == 'card' and not allowed(request.user,'payments.create_link'):
                    ready = False
                    messages.warning(request, 'Billing saved. A user with Stripe link permission can send the payment request.')
                elif account.contract.payment_method == 'card':
                    try:
                        initial = account.installments.get(kind='initial')
                        if initial.balance > 0:
                            stripe_service.checkout(account.pk, initial.pk, request=request, actor=request.user)
                    except Exception as exc:
                        ready = False
                        logger.warning('Initial Stripe Checkout could not be created: %s', _checkout_diagnostic(exc))
                        messages.warning(request, 'Billing saved, but Stripe Checkout could not be created. '
                            + _error_message(exc) + ' No payment email was sent.')
                if ready:
                    try:
                        send_initial_payment_request.delay(account.pk, request.build_absolute_uri('/').rstrip('/'))
                    except Exception:
                        logger.exception('Initial billing email could not be queued.')
                        messages.warning(request,'Billing saved; initial payment email could not be queued (worker unavailable).')
            messages.success(request,'Billing created from the signed Contract.' if created else 'Billing already exists for this Contract.')
            return redirect('billing-detail', pk=account.pk)
    return render(request,'billing/form.html',{'form':form,'heading':'Create Billing from signed Contract'})


@requires_permission('billing.view')
def billing_detail(request,pk):
    account=get_object_or_404(BillingAccount.objects.select_related('contract','contract__client','contract__property'),pk=pk)
    installments=list(account.installments.all())
    # Staff can see/copy the stable signed route even if Stripe is temporarily
    # disabled. Sending a customer email still requires valid provider credentials.
    stable_url = ''
    if (account.contract.status == 'signed' and account.contract.payment_method == 'card'
            and stripe_service.link_deadline(account) >= timezone.localdate()):
        stable_url = request.build_absolute_uri(reverse('billing-public-pay',
            args=[signing.Signer(salt='plg-contract-payment').sign(str(account.pk))]))
    return render(request,'billing/detail.html',{
        'account':account,'installments':installments,
        'payments':account.payments.select_related('installment').all()[:100],
        'overdue_alerts':BillingOverdueAlert.objects.filter(installment__account=account,resolved_at__isnull=True).select_related('installment'),
        'adjustments':account.adjustments.all().order_by('-pk'),
        'can_pay':allowed(request.user,'billing.register_payment'),
        'can_stripe':allowed(request.user,'payments.create_link'),
        'can_refund':allowed(request.user,'payments.refund'),
        'can_adjust':allowed(request.user,'billing.edit_payment'),
        'can_finance':allowed(request.user,'billing.manage_financing'),
        'financing':FinancingPlan.objects.filter(contract=account.contract).first(),
        'permanent_payment_url': stable_url,
        'payment_link_valid_until': stripe_service.link_deadline(account),
    })


@requires_permission('billing.register_payment')
def billing_payment(request,pk):
    account=get_object_or_404(BillingAccount,pk=pk)
    form=ManualPaymentForm(request.POST or None,request.FILES or None,account=account)
    if request.method=='POST' and form.is_valid():
        try:
            payment=record_manual_payment(account.pk,int(form.cleaned_data['installment']),form.cleaned_data['amount'],
                form.cleaned_data['method'],user=request.user,reference=form.cleaned_data['reference'],notes=form.cleaned_data['notes'],
                received_on=form.cleaned_data['received_on'],proof=form.cleaned_data.get('proof'))
        except (ValidationError,ValueError) as exc:
            form.add_error(None,_error_message(exc))
        else:
            from .tasks import notify_payment_confirmation
            try:
                notify_payment_confirmation.delay(payment.pk)
            except Exception:
                logger.exception('Could not queue receipt email; payment was committed.')
            messages.success(request,'Payment registered; contract balance recalculated.')
            return redirect('billing-detail',pk=account.pk)
    q = request.GET.get('contract_q','').strip()[:120]
    matches = BillingAccount.objects.none()
    if q:
        matches = (BillingAccount.objects.select_related('contract__client')
            .annotate(client_full_name=Concat('contract__client__first_name',Value(' '),'contract__client__last_name'))
            .filter(Q(number__icontains=q)|Q(contract__number__icontains=q)|Q(client_full_name__icontains=q)|
                    Q(contract__client__first_name__icontains=q)|Q(contract__client__last_name__icontains=q)|
                    Q(contract__client__company_name__icontains=q))
            .order_by('contract__number','pk')[:25])
    return render(request,'billing/payment_form.html',{'form':form,
        'heading':f'Register Payment — {account.contract.number}', 'account':account,
        'contract_query':q, 'matching_accounts':matches})


@require_POST
@requires_permission('payments.create_link')
def billing_stripe_checkout(request,pk,installment_id):
    account=get_object_or_404(BillingAccount,pk=pk)
    try:
        payment,_=stripe_service.checkout(pk,installment_id,request=request,actor=request.user)
    except Exception as exc:
        logger.warning('Stripe Checkout creation failed: %s', _checkout_diagnostic(exc))
        messages.error(request, _error_message(exc) if isinstance(exc, ValidationError) else 'Stripe Checkout failed: ' + _checkout_diagnostic(exc))
    else:
        messages.success(request,'Secure Stripe Checkout link ready; payment remains pending until webhook confirmation.')
        if request.POST.get('send_to_customer'):
            from .tasks import send_payment_request
            from django.core.validators import validate_email
            recipient = (account.contract.client.email or '').strip().lower()
            try:
                validate_email(recipient)
            except ValidationError:
                messages.warning(request,'Checkout created, but no payment email was sent. Add a valid customer email in Clients and retry.')
            else:
                try:
                    installment = account.installments.get(pk=installment_id)
                    url = stripe_service.stable_payment_url(account, request=request)
                    sent = send_payment_request(account, installment, payment_url=url,
                        phase='initial' if installment.kind == 'initial' else 'due',
                        recipients=[recipient],
                        event_key=f'checkout-link-{payment.pk}-{uuid.uuid4().hex[:12]}',
                        subject=f'Secure payment link — {account.contract.number}')
                    if sent:
                        messages.success(request, f'Payment email accepted by SMTP for {recipient}.')
                    else:
                        messages.warning(request, 'Checkout exists, but the payment email was not sent. Review restricted application logs and SMTP status.')
                except Exception as exc:
                    logger.exception('Stripe Checkout created but customer email delivery failed.')
                    messages.warning(request,'Checkout created, but no payment email was sent. ' + _error_message(exc))
    return redirect('billing-detail',pk=pk)


@require_POST
@requires_permission('billing.register_payment')
def billing_send_initial(request,pk):
    account=get_object_or_404(BillingAccount,pk=pk)
    from .tasks import send_initial_payment_request
    try:
        sent=send_initial_payment_request(account.pk, origin=request.build_absolute_uri('/').rstrip('/'))
        if sent:
            messages.success(request,f'Initial payment notification completed; recipients sent: {sent}.')
        else:
            messages.warning(request, 'No new reminder was sent; check existing deliveries and SMTP status.')
    except Exception as exc:
        logger.exception('Initial payment reminder failed.')
        messages.error(request, 'No payment email was sent. ' + _error_message(exc))
    return redirect('billing-detail',pk=pk)


@require_POST
@requires_permission('billing.register_payment')
def billing_remind(request, pk, installment_id):
    account = get_object_or_404(BillingAccount.objects.select_related('contract__client', 'contract__created_by'), pk=pk)
    inst = get_object_or_404(BillingInstallment, pk=installment_id, account=account)
    if account.contract.status != 'signed' or inst.balance <= 0:
        messages.warning(request, 'No pending payment remains for this stage.')
        return redirect('billing-detail', pk=pk)
    from .tasks import _stripe_link, send_payment_request
    try:
        link = _stripe_link(inst, origin=request.build_absolute_uri('/').rstrip('/'))
        # Unlike scheduled reminders, every explicit request has a new event key.
        sent = send_payment_request(account, inst, payment_url=link, phase='due',
            event_key=f'manual-reminder-{inst.pk}-{uuid.uuid4().hex[:12]}',
            subject=f'Payment reminder — {account.contract.number}')
    except Exception as exc:
        logger.exception('Manual Billing reminder failed.')
        messages.error(request, 'No reminder sent. ' + _error_message(exc))
    else:
        if sent:
            messages.success(request, f'Payment reminder sent to {sent} recipient(s).')
        else:
            messages.warning(request, 'No reminder delivered. Check the recipient email addresses and SMTP status.')
    return redirect('billing-detail', pk=pk)


def _public_contract_payment(request, token):
    from django.core.signing import BadSignature
    from django.http import Http404
    try:
        account_id = signing.Signer(salt='plg-contract-payment').unsign(token)
        if not account_id.isdecimal():
            raise BadSignature('Invalid token')
    except BadSignature:
        raise Http404()
    account = get_object_or_404(BillingAccount.objects.select_related('contract__client'), pk=int(account_id))
    if account.contract.status != 'signed' or account.contract.payment_method != 'card':
        raise Http404()
    initial = account.installments.filter(kind='initial').first()
    final = account.installments.filter(kind='final').first()
    current = initial if initial and initial.balance > 0 else final
    return account, current if current and current.balance > 0 else None


@ensure_csrf_cookie
@require_http_methods(['GET', 'POST'])
def billing_public_pay(request, token):
    """Stable contract link; visitor starts a fresh hosted Checkout when required."""
    account, installment = _public_contract_payment(request, token)
    if stripe_service.link_deadline(account) < timezone.localdate():
        return HttpResponse('This payment link has expired. Contact Pro Legacy Corp.',status=410)
    previous_stage = installment.pk if installment else None
    try:
        stripe_service.reconcile_pending_sessions(account.pk)
    except Exception as exc:
        logger.warning('Public Stripe reconciliation unavailable: %s', _checkout_diagnostic(exc))
        return _payment_form_headers(render(request, 'billing/public_payment.html', {
            'account': account, 'installment': installment,
            'error': 'Payment verification is temporarily unavailable. Please retry shortly.'}, status=503))
    account, installment = _public_contract_payment(request, token)
    if request.method == 'POST' and previous_stage != (installment.pk if installment else None):
        return _payment_form_headers(redirect('billing-public-pay', token=token))
    if request.method == 'GET' and installment is not None:
        # Reuse an already created Checkout WITHOUT a new mutation or CSRF-requiring
        # POST. A customer clicking an emailed permanent link reaches Stripe directly.
        # Expired/missing sessions render a same-origin, CSRF-protected renewal form.
        from urllib.parse import urlsplit
        pending=(BillingPayment.objects.filter(account=account,installment=installment,
            method='stripe',status='pending',checkout_expires_at__gt=timezone.now(),
            amount=installment.balance).exclude(stripe_checkout_url='').order_by('-pk').first())
        if pending and pending.stripe_session_id:
            from .services import _surcharge_share
            if _surcharge_share(account, account.agreed_total)[1] > 0:
                try:
                    stripe_service._existing_surcharge_policy(account, key=stripe_service.stripe_credentials())
                except Exception as exc:
                    logger.warning('Public Stripe Checkout unavailable: %s', _checkout_diagnostic(exc))
                    return _payment_form_headers(render(request,'billing/public_payment.html', {
                        'account':account, 'installment':installment,
                        'error':'Checkout is temporarily unavailable. Please contact our office.'},status=503))
            parsed=urlsplit(pending.stripe_checkout_url)
            if parsed.scheme=='https' and parsed.hostname=='checkout.stripe.com' and not parsed.username and not parsed.password:
                response=redirect(pending.stripe_checkout_url)
                response['Cache-Control']='private, no-store'
                response['Referrer-Policy']='no-referrer'
                return response
    if request.method == 'POST' and installment is not None:
        try:
            payment, _ = stripe_service.checkout(account.pk, installment.pk, request=request)
        except Exception as exc:
            logger.warning('Public Stripe Checkout unavailable: %s', _checkout_diagnostic(exc))
            response = render(request,'billing/public_payment.html',{
                'account':account, 'installment':installment,
                'error':'Checkout is temporarily unavailable. Please contact our office.'},status=503)
            return _payment_form_headers(response)
        response = redirect(payment.stripe_checkout_url)
        response['Referrer-Policy'] = 'no-referrer'
        response['Cache-Control'] = 'no-store'
        return response
    response = render(request, 'billing/public_payment.html', {
        'account':account, 'installment':installment})
    return _payment_form_headers(response)


def _payment_form_headers(response):
    # Same-origin form POSTs must keep their origin/referrer for Django CSRF.
    # Do not disclose the signed portal token to any cross-origin destination.
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'same-origin'
    return response


@requires_permission('payments.refund')
def billing_refund(request,pk,payment_id):
    account=get_object_or_404(BillingAccount,pk=pk)
    payment=get_object_or_404(BillingPayment,pk=payment_id,account=account,status='confirmed')
    form=RefundForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        try:
            refund=create_refund(payment.pk,form.cleaned_data['amount'],user=request.user,reason=form.cleaned_data['reason'])
            if payment.method=='stripe':
                stripe_service.request_stripe_refund(refund)
        except ValidationError as exc:
            form.add_error(None,_error_message(exc))
        except Exception as exc:
            logger.exception('Stripe refund request failed.')
            # A pending refund should not block future corrections if Stripe refused it.
            if 'refund' in locals() and refund.status=='pending' and not refund.stripe_refund_id:
                BillingRefund.objects.filter(pk=refund.pk).update(status='failed')
            form.add_error(None,_error_message(exc))
        else:
            messages.success(request,'Refund submitted. Stripe refunds update the balance after verified confirmation.'
                if payment.method=='stripe' else 'Manual payment refund recorded.')
            return redirect('billing-detail',pk=account.pk)
    return render(request,'billing/form.html',{'form':form,'heading':f'Refund Payment {payment.pk}', 'account':account})


@requires_permission('billing.edit_payment')
def billing_amounts_edit(request,pk):
    account=get_object_or_404(BillingAccount.objects.select_related('contract'),pk=pk)
    stages={i.kind:i for i in account.installments.all()}
    form=InstallmentAmountsForm(request.POST or None,account=account,initial={
        'initial_amount':stages['initial'].amount,'final_amount':stages['final'].amount})
    if request.method=='POST' and form.is_valid():
        try:
            change_installment_amounts(pk, form.cleaned_data['initial_amount'],
                form.cleaned_data['final_amount'],reason=form.cleaned_data['reason'],user=request.user)
        except ValidationError as exc:
            form.add_error(None,_error_message(exc))
        else:
            messages.success(request,'Payment amounts updated and audited; contract ceiling preserved.')
            return redirect('billing-detail',pk=pk)
    return render(request,'billing/form.html',{'form':form,'account':account,
        'heading':'Edit Initial & Final Payment Amounts'})


@requires_permission('billing.edit_payment')
def billing_adjust(request,pk):
    account=get_object_or_404(BillingAccount,pk=pk)
    form=AdjustForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        try:
            adjust_balance(pk,form.cleaned_data['amount_delta'],reason=form.cleaned_data['reason'],user=request.user)
        except ValidationError as exc:
            form.add_error(None,_error_message(exc))
        else:
            messages.success(request,'Audited Billing adjustment saved.')
            return redirect('billing-detail',pk=pk)
    return render(request,'billing/form.html',{'form':form,'heading':'Audited Balance Adjustment','account':account})


@requires_permission('billing.edit_payment')
def billing_due_edit(request,pk):
    account=get_object_or_404(BillingAccount,pk=pk)
    final=account.installments.get(kind='final')
    form=FinalDueForm(request.POST or None, initial={'final_due':final.due_date,
        'link_expires_on':account.link_expires_on})
    if request.method=='POST' and form.is_valid():
        try:
            change_final_due(pk,form.cleaned_data['final_due'],user=request.user,reason=form.cleaned_data['reason'],
                link_expires_on=form.cleaned_data.get('link_expires_on'))
        except ValidationError as exc:
            form.add_error(None,_error_message(exc))
        else:
            messages.success(request,'Final payment due date updated; future reminders use this date.')
            return redirect('billing-detail',pk=pk)
    return render(request,'billing/form.html',{'form':form,'heading':'Update Final Payment Date','account':account})


@requires_permission('billing.manage_financing')
def billing_financing(request,pk):
    account=get_object_or_404(BillingAccount,pk=pk)
    existing=FinancingPlan.objects.filter(contract=account.contract).first()
    form=FinancingPlanForm(request.POST or None,instance=existing)
    if request.method=='POST' and form.is_valid():
        plan=form.save(commit=False)
        plan.contract=account.contract
        plan.save()
        record('billing.financing_updated',request=request,target=plan,summary=plan.lender_name)
        messages.success(request,'External financing plan recorded (not a separate company receivable).')
        return redirect('billing-detail',pk=pk)
    return render(request,'billing/form.html',{'form':form,'heading':'External Financing Plan','account':account,
        'financing':existing,'finance_installments':existing.installments.all() if existing else []})


@requires_permission('billing.manage_financing')
def billing_financing_installment(request,pk):
    account=get_object_or_404(BillingAccount,pk=pk)
    plan=get_object_or_404(FinancingPlan,contract=account.contract)
    form=FinancingInstallmentForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        obj=form.save(commit=False)
        obj.plan=plan
        obj.save()
        record('billing.financing_installment_added',request=request,target=obj,summary=plan.lender_name)
        return redirect('billing-financing',pk=pk)
    return render(request,'billing/form.html',{'form':form,'heading':'Lender Installment (Tracking Only)', 'account':account})


@requires_permission('billing.view')
def billing_receipt(request,pk,payment_id):
    from .receipts import receipt_pdf
    payment=get_object_or_404(BillingPayment.objects.select_related('account__contract__client'),
        pk=payment_id,account_id=pk,status='confirmed')
    response=FileResponse(BytesIO(receipt_pdf(payment)), as_attachment=True,
        filename=f'PLG-RECEIPT-{payment.pk}.pdf',content_type='application/pdf')
    response['Cache-Control']='private, no-store'
    return response


@csrf_exempt
@require_POST
def stripe_webhook(request):
    """Only authentic Stripe signed events may affect the ledger."""
    try:
        import stripe
        _key, signing_secret=stripe_service.stripe_credentials(webhook=True)
        event=stripe.Webhook.construct_event(request.body,request.headers.get('Stripe-Signature',''),signing_secret)
        # SDK >=15 removed to_dict_recursive and dict(event) is no longer safe.
        # Convert only AFTER verifying the original signed request body.
        if hasattr(event, 'to_dict'):
            obj = event.to_dict()
        elif hasattr(event, 'to_dict_recursive'):
            obj = event.to_dict_recursive()
        else:
            obj = event if isinstance(event, dict) else dict(event)
    except (ValueError, ValidationError) as exc:
        return HttpResponseBadRequest('Invalid Stripe webhook signature or configuration.')
    except Exception:
        logger.warning('Stripe signature verification failed.')
        return HttpResponseBadRequest('Invalid Stripe webhook signature.')
    try:
        stripe_service.handle_verified_event(obj)
    except Exception:
        logger.exception('Verified Stripe event could not be processed; Stripe must retry.')
        return HttpResponse('Retryable webhook processing error',status=500)
    return HttpResponse('ok',content_type='text/plain')


@require_POST
@requires_permission('billing.manage_financing')
def billing_financing_mark_paid(request,pk,installment_id):
    account=get_object_or_404(BillingAccount,pk=pk)
    inst=get_object_or_404(FinancingInstallment,pk=installment_id,plan__contract=account.contract)
    if not inst.paid_to_lender:
        inst.paid_to_lender=True
        inst.save(update_fields=['paid_to_lender'])
        record('billing.financing_lender_payment_reported',request=request,target=inst,
               summary='Informational only: not applied to Pro Legacy Corp receivables.')
    return redirect('billing-financing',pk=pk)


@requires_permission('billing.view')
def billing_payment_proof(request,pk,payment_id):
    payment=get_object_or_404(BillingPayment,pk=payment_id,account_id=pk)
    if not payment.proof:
        from django.http import Http404
        raise Http404()
    return FileResponse(payment.proof.open('rb'),as_attachment=True,
        filename=payment.original_proof_name or 'payment-evidence.pdf')


def checkout_result(request,result):
    """Public informational redirect only: NEVER marks a payment as confirmed."""
    if result not in ('success','cancelled'):
        from django.http import Http404
        raise Http404()
    response=render(request,'billing/checkout_result.html',{'result':result})
    response['Cache-Control']='no-store'
    response['Referrer-Policy']='no-referrer'
    return response
