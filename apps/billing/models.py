"""Contract-only receivables. A commercial Invoice NEVER creates a receivable."""
from decimal import Decimal
import uuid
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Sum, Q
from django.utils import timezone
from apps.documents.storage import DocumentStorage

ZERO = Decimal('0.00')


def payment_private_path(instance, filename):
    suffix = filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'bin'
    if suffix not in ('pdf', 'png', 'jpg', 'jpeg'):
        suffix = 'bin'
    return f'billing/{instance.account_id}/payments/{uuid.uuid4().hex}.{suffix}'


def total(queryset, field='amount'):
    return queryset.aggregate(value=Sum(field))['value'] or ZERO


class BillingAccount(models.Model):
    """Exactly one account per executed contract; never connected to an Invoice FK."""
    contract = models.OneToOneField('contracts.Contract', on_delete=models.PROTECT, related_name='billing_account')
    number = models.CharField(max_length=22, unique=True, editable=False)
    link_expires_on = models.DateField(null=True, blank=True,
        help_text='Portal link lifetime; remains separate from the Contract signature offer expiration.')
    agreed_total = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(ZERO)])
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def confirmed_amount(self):
        return total(self.payments.filter(status='confirmed'))

    @property
    def refunded_amount(self):
        return total(BillingRefund.objects.filter(payment__account=self, status='succeeded'))

    @property
    def net_received(self):
        return self.confirmed_amount - self.refunded_amount

    @property
    def balance(self):
        return max(ZERO, self.agreed_total - self.net_received)

    @property
    def overpaid_amount(self):
        return max(ZERO, self.net_received - self.agreed_total)

    @property
    def is_paid(self):
        return self.balance == ZERO and self.agreed_total > ZERO

    def __str__(self):
        return f'{self.number} — {self.contract.number}'


class BillingYearSequence(models.Model):
    year = models.PositiveSmallIntegerField(primary_key=True)
    last_value = models.PositiveIntegerField(default=0)


class BillingOverdueAlert(models.Model):
    """Persistent internal overdue alert, one per installment, with daily notification history."""
    installment = models.OneToOneField('BillingInstallment', on_delete=models.PROTECT, related_name='overdue_alert')
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)


class BillingInstallment(models.Model):
    KINDS = [('initial', 'Initial payment'), ('final', 'Final payment')]
    account = models.ForeignKey(BillingAccount, on_delete=models.PROTECT, related_name='installments')
    kind = models.CharField(max_length=12, choices=KINDS)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(ZERO)])
    due_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['account', 'kind'], name='billing_unique_installment_kind')]
        ordering = ['due_date', 'pk']

    @property
    def net_received(self):
        paid = total(self.payments.filter(status='confirmed'))
        refunded = total(BillingRefund.objects.filter(payment__installment=self, status='succeeded'))
        return paid - refunded

    @property
    def balance(self):
        return max(ZERO, self.amount - self.net_received)

    @property
    def is_overdue(self):
        return self.balance > ZERO and self.due_date < timezone.localdate()


class BillingPayment(models.Model):
    METHODS = [('cash','Cash'), ('check','Check'), ('zelle','Zelle'), ('financing','Financing company disbursement'), ('stripe','Card / Stripe')]
    STATUSES = [('pending','Pending'), ('confirmed','Confirmed'), ('failed','Failed'), ('expired','Expired')]
    account = models.ForeignKey(BillingAccount, on_delete=models.PROTECT, related_name='payments')
    installment = models.ForeignKey(BillingInstallment, on_delete=models.PROTECT, related_name='payments')
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    # Breakdown of the contract price, NOT an additional Stripe surcharge.
    base_amount = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    surcharge_amount = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    processor_fee = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    processor_fee_reconciled = models.BooleanField(default=False)
    method = models.CharField(max_length=16, choices=METHODS)
    status = models.CharField(max_length=12, choices=STATUSES, default='pending')
    reference = models.CharField(max_length=140, blank=True)
    notes = models.TextField(blank=True)
    proof = models.FileField(storage=DocumentStorage(), upload_to=payment_private_path, blank=True)
    original_proof_name = models.CharField(max_length=255, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    # Stripe identifiers are unique for financial idempotency.
    request_key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    stripe_session_id = models.CharField(max_length=255, blank=True, null=True, unique=True)
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True, null=True, unique=True)
    stripe_checkout_url = models.URLField(max_length=2048, blank=True)
    checkout_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['account','method','reference'],
            condition=Q(method__in=['check','zelle','financing']) & ~Q(reference=''),
            name='billing_manual_payment_ref_unique')]

    @property
    def net_amount(self):
        return self.amount - total(self.refunds.filter(status='succeeded')) if self.status == 'confirmed' else ZERO


class BillingRefund(models.Model):
    STATUSES = [('pending','Pending'), ('succeeded','Succeeded'), ('failed','Failed')]
    payment = models.ForeignKey(BillingPayment, on_delete=models.PROTECT, related_name='refunds')
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    status = models.CharField(max_length=12, choices=STATUSES, default='pending')
    reason = models.TextField()
    stripe_refund_id = models.CharField(max_length=255, null=True, blank=True, unique=True)
    request_key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    processed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)


class BillingAdjustment(models.Model):
    account = models.ForeignKey(BillingAccount, on_delete=models.PROTECT, related_name='adjustments')
    amount_delta = models.DecimalField(max_digits=14, decimal_places=2)
    reason = models.TextField()
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)


class StripeWebhookEvent(models.Model):
    event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=100)
    processed_at = models.DateTimeField(auto_now_add=True)


class BillingReminder(models.Model):
    account = models.ForeignKey(BillingAccount, on_delete=models.PROTECT, related_name='reminders')
    installment = models.ForeignKey(BillingInstallment, on_delete=models.PROTECT, null=True, blank=True)
    destination = models.EmailField()
    event_key = models.CharField(max_length=100)
    status = models.CharField(max_length=12, choices=[('pending','Pending'),('sending','Sending'),('sent','Sent'),('failed','Failed')], default='pending')
    error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    reserved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['account','destination','event_key'], name='billing_reminder_unique_destination_event')]


class FinancingPlan(models.Model):
    """External lender agreement tracking, NOT a second billing debt."""
    contract = models.OneToOneField('contracts.Contract', on_delete=models.PROTECT, related_name='financing_plan')
    lender_name = models.CharField(max_length=180)
    lender_reference = models.CharField(max_length=150, blank=True)
    financed_amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    term_months = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    start_date = models.DateField()
    reminder_days_before = models.PositiveSmallIntegerField(default=3)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=[('pending','Pending lender approval'),('active','Active'),('completed','Completed'),('cancelled','Cancelled')], default='pending')
    created_at = models.DateTimeField(auto_now_add=True)


class FinancingInstallment(models.Model):
    plan = models.ForeignKey(FinancingPlan, on_delete=models.CASCADE, related_name='installments')
    due_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    reference = models.CharField(max_length=120, blank=True)
    paid_to_lender = models.BooleanField(default=False)  # informational only, NEVER counted in Billing
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['due_date', 'pk']

class FinancingReminder(models.Model):
    installment = models.ForeignKey(FinancingInstallment, on_delete=models.PROTECT, related_name='reminders')
    destination = models.EmailField()
    event_key = models.CharField(max_length=100)
    status = models.CharField(max_length=12, choices=[('pending','Pending'),('sending','Sending'),('sent','Sent'),('failed','Failed')], default='pending')
    error = models.CharField(max_length=300, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    reserved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['installment','destination','event_key'], name='financing_reminder_unique')]
