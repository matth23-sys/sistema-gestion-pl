from decimal import Decimal
from builtins import property as python_property
from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from apps.clients.models import Client, Property

ZERO = Decimal('0.00')


class Estimate(models.Model):
    STATUSES = [('draft','Draft'),('sent','Sent'),('changes_requested','Changes requested'),('accepted','Accepted'),('declined','Declined'),('expired','Expired')]
    PAYMENT_METHODS = [('unspecified','Not selected'),('cash','Cash'),('check','Check'),('card','Card / Stripe'),('financed','Financed')]
    number = models.CharField(max_length=30, unique=True, editable=False)
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name='estimates')
    property = models.ForeignKey(Property, on_delete=models.PROTECT, related_name='estimates')
    date = models.DateField()
    valid_until = models.DateField()
    status = models.CharField(max_length=30, choices=STATUSES, default='draft')
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS, default='unspecified')
    title = models.CharField(max_length=200)
    scope = models.TextField(blank=True)
    terms = models.TextField(blank=True)
    discount_percent = models.DecimalField(max_digits=6, decimal_places=3, default=ZERO, validators=[MinValueValidator(ZERO), MaxValueValidator(Decimal('100'))])
    card_surcharge_percent = models.DecimalField(max_digits=5, decimal_places=2, default=ZERO, validators=[MinValueValidator(ZERO), MaxValueValidator(Decimal('3.00'))])
    tax_percent = models.DecimalField(max_digits=6, decimal_places=3, default=ZERO, validators=[MinValueValidator(ZERO),MaxValueValidator(Decimal('100'))])
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='created_estimates')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @python_property
    def subtotal(self):
        return sum((x.total for x in self.lines.all()), ZERO)

    @python_property
    def discount_amount(self):
        return (self.subtotal * self.discount_percent / Decimal('100')).quantize(Decimal('0.01'))

    @python_property
    def discounted_subtotal(self):
        return max(self.subtotal - self.discount_amount, ZERO)

    @python_property
    def tax_amount(self):
        return (self.discounted_subtotal * self.tax_percent / Decimal('100')).quantize(Decimal('0.01'))

    @python_property
    def card_fee(self):
        from .pricing import surcharge
        return surcharge(self.discounted_subtotal + self.tax_amount, self.payment_method, self.property.state, self.card_surcharge_percent)

    @python_property
    def total(self):
        return self.discounted_subtotal + self.tax_amount + self.card_fee

    def __str__(self):
        return self.number


class EstimateLine(models.Model):
    KINDS = [('item','Item / Labor'),('material','Material')]
    estimate = models.ForeignKey(Estimate, on_delete=models.CASCADE, related_name='lines')
    kind = models.CharField(max_length=10, choices=KINDS, default='item')
    description = models.CharField(max_length=300)
    notes = models.TextField(blank=True, help_text="Scope details, tasks or exclusions for this line")
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('1'), validators=[MinValueValidator(Decimal('0.01'))])
    unit = models.CharField(max_length=30, default='each')
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(ZERO)])
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['kind','sort_order','id']

    @python_property
    def total(self):
        return (self.quantity * self.unit_price).quantize(Decimal('0.01'))


class EstimateDelivery(models.Model):
    estimate = models.ForeignKey(Estimate, on_delete=models.PROTECT, related_name='deliveries')
    recipient = models.EmailField()
    subject = models.CharField(max_length=255)
    status = models.CharField(max_length=10, choices=[('sent','Sent'),('failed','Failed')])
    error = models.TextField(blank=True)
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class EstimateReviewLink(models.Model):
    """Single-use customer response access to the exact PDF version emailed."""
    id = models.BigAutoField(primary_key=True)
    estimate = models.ForeignKey(Estimate, on_delete=models.PROTECT, related_name='review_links')
    pdf_document = models.ForeignKey('documents.EstimateDocument', on_delete=models.PROTECT, related_name='review_links')
    token_digest = models.CharField(max_length=64, unique=True, db_index=True)
    recipient_email = models.EmailField()
    expires_at = models.DateTimeField()
    is_active = models.BooleanField(default=False)
    decision = models.CharField(max_length=20, choices=[('approved', 'Approved'), ('changes', 'Changes requested')], blank=True)
    change_request = models.TextField(blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    notification_sent_at = models.DateTimeField(null=True, blank=True)
    notification_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.estimate.number} - {self.recipient_email}'

class EstimateSequence(models.Model):
    id = models.BigAutoField(primary_key=True)
    year = models.PositiveSmallIntegerField(unique=True)
    last_number = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f'ETM-{self.year}: {self.last_number}'